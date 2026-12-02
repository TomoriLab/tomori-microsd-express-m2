"""Service an isolated A7 ATtiny1616 over UPDI using AVRDUDE 8.1."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import field_service


IMAGE = Path(__file__).resolve().parents[2] / "work/A7-routing/rust/dist/tomori-a7-attiny1616.hex"
FLASH_SIZE = 16384
PREFLIGHT_TIMEOUT = 60
PROGRAM_TIMEOUT = 120
IMAGE_SHA256 = "6f4d6b50790d507ec82b0e661ac2b208cdde5946e2f377361e8729713772fdb2"
SIZES = {"signature": 3, "sernum": 10, "fuses": 10, "lock": 1, "eeprom": 256, "usersig": 32, "flash": FLASH_SIZE}
# Factory-profile defined bits only, per DS40002204 and Microchip silicon errata.
# This bench profile leaves BOD off. It does not establish a brownout trip voltage.
FUSES = {
    "WDTCFG": (0, 0xFF, 0), "BODCFG": (1, 0xFF, 0), "OSCCFG": (2, 0x83, 2),
    "TCD0CFG": (4, 0xFF, 0), "SYSCFG0": (5, 0xCD, 0xC4),
    "SYSCFG1": (6, 0x07, 7), "APPEND": (7, 0xFF, 0), "BOOTEND": (8, 0xFF, 0),
}
FIELD_FUSES = {**FUSES, "BODCFG": (1, 0xFF, 0x44), "BOOTEND": (8, 0xFF, 0x1E)}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pinned_flash(path=IMAGE):
    flash = bytearray(b"\xff" * FLASH_SIZE)
    end = 0
    records = path.read_text(encoding="ascii").splitlines()
    if not records or records[-1] != ":00000001FF":
        raise ValueError("missing Intel HEX end record")
    for line in records[:-1]:
        if not line.startswith(":") or not re.fullmatch(r"[0-9a-fA-F]+", line[1:]):
            raise ValueError("invalid Intel HEX record")
        r = bytes.fromhex(line[1:])
        if len(r) < 5 or len(r) != r[0] + 5 or sum(r) % 256 or r[3] != 0:
            raise ValueError("invalid checksum, length or non-flash record")
        addr = int.from_bytes(r[1:3], "big")
        if addr != end or not r[0] or addr + r[0] > FLASH_SIZE:
            raise ValueError("expected contiguous ATtiny1616 flash starting at zero")
        end = addr + r[0]
        flash[addr:end] = r[4:-1]
    if digest(flash) != IMAGE_SHA256:
        raise ValueError("image does not match the pinned R9 flash SHA-256")
    return bytes(flash)


def full_hex(flash):
    # Explicit FF data through the last page clears stale bytes after a shorter image.
    # ASCII HEX on stdin also avoids binary-mode EOF (0x1A) on Windows.
    records = []
    for offset in range(0, FLASH_SIZE, 32):
        body = bytes([32, offset >> 8, offset & 255, 0]) + flash[offset:offset + 32]
        records.append(":" + (body + bytes([-sum(body) % 256])).hex().upper())
    return ("\n".join(records) + "\n:00000001FF\n").encode("ascii")


def validate_device(snapshot, serial=None, *, field=False):
    for mem, size in SIZES.items():
        if len(snapshot[mem]) != size:
            raise ValueError(f"short {mem} read")
    if snapshot["signature"].hex() != "1e9421" or snapshot["lock"] != b"\xc5":
        raise ValueError("wrong device signature or locked ATtiny1616")
    actual = snapshot["sernum"].hex()
    if actual in ("00" * 10, "ff" * 10) or (serial is not None and actual != serial):
        raise ValueError("invalid or mismatched silicon serial")
    profile = FIELD_FUSES if field else FUSES
    for name, (index, mask, expected) in profile.items():
        if snapshot["fuses"][index] & mask != expected:
            raise ValueError(f"{name} is outside the {'field-boot' if field else 'R9 bench'} fuse profile")


def read_snapshot(directory, prefix):
    return {mem: (directory / f"{prefix}-{mem}.bin").read_bytes() for mem in SIZES}


def operations(prefix):
    args = []
    for mem in SIZES:
        args.extend(["-U", f"{mem}:r:{prefix}-{mem}.bin:r"])
    return args


def readback(before, after, flash):
    for mem in SIZES:
        expected = flash if mem == "flash" else before[mem]
        if after[mem] != expected:
            raise ValueError(f"post-program {mem} readback mismatch")


def persist(path, data):
    with path.open("xb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def guard_update(args, snapshot):
    validate_device(snapshot, args.serial)
    backup = args.backup
    if args.action == "program":
        if digest(snapshot["flash"]) != args.from_sha256:
            raise ValueError("current flash digest differs from the approved starting image")
        backup.mkdir(mode=0o700)
        for mem, data in snapshot.items():
            persist(backup / f"before-{mem}.bin", data)
        record = {"target_sha256": IMAGE_SHA256, "before": {k: digest(v) for k, v in snapshot.items()}}
        persist(backup / "recovery.json", json.dumps(record, indent=2).encode("ascii"))
    else:
        original = read_snapshot(backup, "before")
        record = json.loads((backup / "recovery.json").read_text(encoding="ascii"))
        if record != {"target_sha256": IMAGE_SHA256, "before": {k: digest(v) for k, v in original.items()}}:
            raise ValueError("invalid recovery bundle or different pinned image")
        for mem in SIZES:
            if mem != "flash" and snapshot[mem] != original[mem]:
                raise ValueError(f"recovery target {mem} differs from original snapshot")


def fixture_session(base_command, args, flash):
    field = args.action in ("field-backup", "field-restore")
    writing = args.action in ("program", "recover", "field-restore")
    if writing:
        expected = args.sha256 if field else IMAGE_SHA256
        if len(flash) != FLASH_SIZE or digest(flash) != expected:
            raise ValueError("image differs from the pinned full flash digest")
    cmd = base_command + ["-N", "-p", "t1616", "-A"] + operations("before")
    if writing:
        # AVRDUDE 8.1 main.c selects page erase for PM_UPDI + serialupdi's
        # page_erase callback. -e would erase the chip and -D would skip page erase.
        # Only release image bytes after the Python checks in THIS live device session.
        cmd += ["-U", "flash:w:-:i"] + operations("after")
    with tempfile.TemporaryDirectory(prefix="tomori-updi-") as temp:
        directory = Path(temp)
        log_path = directory / "programmer.log"
        with log_path.open("wb") as log:
            with subprocess.Popen(cmd, cwd=directory, stdin=subprocess.PIPE, stdout=log, stderr=log) as proc:
                try:
                    if writing:
                        deadline = time.monotonic() + PREFLIGHT_TIMEOUT
                        last = directory / "before-flash.bin"
                        # AVRDUDE can create all output files during argument checks.
                        # Only the complete final raw read ends this preflight.
                        while not last.exists() or last.stat().st_size != FLASH_SIZE:
                            if proc.poll() is not None:
                                raise RuntimeError("programmer exited during preflight")
                            if time.monotonic() >= deadline:
                                raise TimeoutError("UPDI preflight timeout")
                            time.sleep(0.03)
                        before = read_snapshot(directory, "before")
                        if field:
                            validate_device(before, args.serial, field=True)
                            field_service.verify_accepted_app(before, flash)
                        else:
                            guard_update(args, before)
                        # On older Windows Python versions communicate() writes stdin
                        # synchronously. A wedged process must not trap a full pipe.
                        timer = threading.Timer(PROGRAM_TIMEOUT, proc.kill)
                        timer.start()
                        try:
                            proc.communicate(full_hex(flash), timeout=PROGRAM_TIMEOUT)
                        finally:
                            timer.cancel()
                            timer.join()
                    else:
                        proc.communicate(timeout=PREFLIGHT_TIMEOUT)
                    if proc.returncode != 0:
                        raise RuntimeError(f"AVRDUDE exited with code {proc.returncode}")
                except BaseException as exc:
                    proc.kill()
                    proc.wait()
                    if isinstance(exc, (RuntimeError, TimeoutError, subprocess.TimeoutExpired)):
                        tail = log_path.read_text(encoding="utf-8", errors="replace")[-900:]
                        raise RuntimeError(f"{exc}\n{tail}") from exc
                    raise
        before = read_snapshot(directory, "before")
        # Inspection must also identify a field unit whose entire flash is corrupt.
        # A write command always uses its explicitly selected fuse profile.
        inspect_field = (args.action == "inspect" and len(before["fuses"]) == SIZES["fuses"]
                         and before["fuses"][8] == FIELD_FUSES["BOOTEND"][2])
        validate_device(before, getattr(args, "serial", None), field=field or inspect_field)
        if writing:
            readback(before, read_snapshot(directory, "after"), flash)
        result = {"serial": before["sernum"].hex(), "before_sha256": digest(before["flash"]),
                  "verified_flash_sha256": digest(flash) if writing else None}
        if args.action == "inspect":
            result["profile"] = "field-boot" if inspect_field else "development"
        if field:
            image = flash if writing else before["flash"]
            result["accepted_release"] = field_service.verify_accepted_app(before, image)
            if not writing:
                if digest(image[:field_service.APP_BASE]) != args.boot_sha256:
                    raise ValueError("resident boot section differs from the trusted factory boot digest")
                persist(args.out, image)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--avrdude", default="avrdude", help="path to AVRDUDE 8.1")
    commands = parser.add_subparsers(dest="action")
    commands.add_parser("check", help="offline check of the pinned fixture image (default)")
    for action in ("inspect", "program", "recover", "field-backup", "field-restore"):
        command = commands.add_parser(action)
        command.add_argument("--port", required=True, help="physical serial UPDI fixture port")
        if action != "inspect":
            command.add_argument("--serial", required=True, help="expected 10-byte silicon serial in hex")
        if action in ("program", "recover"):
            command.add_argument("--backup", required=True, type=Path, help="per-chip recovery directory")
        if action == "program":
            command.add_argument("--from-sha256", required=True, help="expected full flash hash from inspect")
        if action == "field-backup":
            command.add_argument("--boot-sha256", required=True, help="factory digest of the 7680-byte resident boot section")
            command.add_argument("--out", required=True, type=Path, help="new 16 KiB service backup file")
        if action == "field-restore":
            command.add_argument("--image", required=True, type=Path, help="exact known-good per-unit flash backup")
            command.add_argument("--sha256", required=True, help="trusted full flash digest from backup inventory")
    args = parser.parse_args()
    if args.action == "field-restore":
        flash = args.image.read_bytes()
    elif args.action in ("field-backup", "inspect"):
        flash = None
    else:
        flash = pinned_flash()
    if args.action in (None, "check"):
        print(f"R9 development image, full {len(flash)} byte flash SHA-256 {digest(flash)}")
        return
    if not re.fullmatch(r"COM[1-9][0-9]*|/dev/(?:tty[^/]*|cu\.[^/]+|serial/by-(?:id|path)/[^/]+)", args.port):
        raise ValueError("select a local serial fixture port (COMn or /dev/...)")
    if args.action != "inspect":
        args.serial = args.serial.lower()
        if not re.fullmatch(r"[0-9a-f]{20}", args.serial):
            raise ValueError("expected 20 hex digits for the silicon serial")
        if args.action == "program" and not re.fullmatch(r"[0-9a-f]{64}", args.from_sha256):
            raise ValueError("expected a full lowercase SHA-256 from inspect")
        if args.action in ("field-backup", "field-restore"):
            expected = args.boot_sha256 if args.action == "field-backup" else args.sha256
            if not re.fullmatch(r"[0-9a-f]{64}", expected):
                raise ValueError("expected a trusted full lowercase SHA-256")
    exe = shutil.which(args.avrdude)
    if not exe:
        raise FileNotFoundError("AVRDUDE 8.1 executable not found")
    exe = str(Path(exe).resolve())
    version = subprocess.run([exe, "--version"], capture_output=True, check=True, timeout=5)
    if not re.search(rb"(?im)^Avrdude version 8\.1\s*$", version.stdout + version.stderr):
        raise ValueError("this fixture utility was simulator-tested with AVRDUDE 8.1")
    result = fixture_session([exe, "-c", "serialupdi", "-P", args.port], args, flash)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"UPDI operation failed: {error}")
