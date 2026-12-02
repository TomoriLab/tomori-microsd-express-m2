"""Stage a Tomori update; live probing is read-only pending bridge qualification."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import tempfile
import time


SIZE, MANIFEST, PAYLOAD = 16384, 0x100, 0x200
HEADER_SIZE, APP_SIZE, APP_BASE = 64, 0x2200, 0x1e00
MAGIC = b"TOMORI7U"
CONTROL, ADDRESS_DATA = 0x308, 0x30C
READ, WRITE, WREN, WRDI, RDSR = 3, 2, 6, 4, 5
BDF = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7]")
BLOCKED = ("Physical EEPROM writes are disabled: DS43484 sections 5.3 and 9.3 "
           "disagree on register offsets and address width. No qualified R9 mapping is installed.")
WITNESS = bytes.fromhex("544f4d4f5249375551a61378c24d90ef")
INVERSE = bytes(b ^ 255 for b in WITNESS)
WITNESS_AT, INVERSE_AT = 0x3000, 0x3080
FACTORY_ROOT = Path("/etc/tomori-a7")
GPGV = "/usr/bin/gpgv"
PROFILE_ID = "r9-m95128-308-30c-word-le-v1"


def parse_package(package):
    if len(package) != HEADER_SIZE + APP_SIZE:
        raise ValueError("incomplete or oversized package")
    header = package[:HEADER_SIZE]
    magic, fmt, board, release, length, base, reserved = struct.unpack("<8sHHIII8s", header[:32])
    if (magic, fmt, board, length, base, reserved) != (MAGIC, 1, 0x0709, APP_SIZE, APP_BASE, bytes(8)):
        raise ValueError("invalid package or target")
    if release == 0 or header[32:] in (bytes(32), bytes([255]) * 32):
        raise ValueError("missing release or authentication tag")
    # Authenticity and rollback are checked by the bootloader, which holds the key.
    return header, package[HEADER_SIZE:]


class FileRegisters:
    """Model of the proposed word-indexed, little-endian SPI bridge transaction."""
    def __init__(self, file):
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode) or os.fstat(file.fileno()).st_size != SIZE:
            raise ValueError("expected an existing regular 16 KiB fixture file")
        self.file = file
        self.address_data = 0
        self.control = 0x30  # autoload completed and interactive mode
        self.status = 0
        self.busy_reads = 0

    def read32(self, reg):
        if reg not in (CONTROL, ADDRESS_DATA):
            raise ValueError("unsupported model register")
        return self.control if reg == CONTROL else self.address_data

    def write32(self, reg, value):
        if reg == ADDRESS_DATA:
            self.address_data = value
            return
        if reg != CONTROL or not value & 1:
            raise ValueError("unsupported model register write")
        command = (value >> 16) & 255
        offset = (self.address_data & 0xffff) * 2
        if command == RDSR:
            self.control = (value & 0xc0) | 0x30 | (self.status << 8)
            if self.busy_reads:
                self.busy_reads -= 1
                if not self.busy_reads:
                    self.status &= ~1
            return
        if self.status & 1:
            raise RuntimeError("SPI operation while WIP is set")
        if command == READ and offset + 2 <= SIZE:
            self.file.seek(offset)
            self.address_data = (int.from_bytes(self.file.read(2), "little") << 16) | (offset // 2)
        elif command == WREN:
            self.status |= 2
        elif command == WRDI:
            self.status &= ~2
        elif command == WRITE:
            if not self.status & 2 or self.status & 0x0c or not MANIFEST <= offset < PAYLOAD + APP_SIZE:
                raise RuntimeError("protected model write")
            self.file.seek(offset)
            self.file.write((self.address_data >> 16).to_bytes(2, "little"))
            self.file.flush()
            self.status = (self.status & ~2) | 1
            self.busy_reads = 1
        else:
            raise RuntimeError("unknown or out-of-range SPI request")
        self.control = (value & 0x800000c0) | 0x30

    def barrier(self):
        self.file.flush()
        os.fsync(self.file.fileno())


class EEPROM:
    """SPI command flow shared by file staging and qualification fixtures."""
    def __init__(self, regs, timeout=.1, sleep=time.sleep, autoload_sha256=None):
        self.regs, self.timeout, self.sleep = regs, timeout, sleep
        self.autoload_sha256 = autoload_sha256

    def wait(self, read, ready):
        deadline = time.monotonic() + self.timeout
        while True:
            value = read()
            if ready(value):
                return value
            if time.monotonic() >= deadline:
                raise TimeoutError("EEPROM or bridge remained busy")
            self.sleep(.0005)

    def command(self, opcode):
        idle = lambda: self.wait(lambda: self.regs.read32(CONTROL), lambda ctl: not ctl & 1)
        ctl = idle()
        if ctl & 0x30 != 0x30 or ctl & (1 << 31):
            raise RuntimeError("autoload, programming mode, or small EEPROM size mismatch")
        self.regs.write32(CONTROL, (ctl & 0xc0) | (opcode << 16) | 1)
        return idle()

    def status(self):
        return (self.command(RDSR) >> 8) & 255

    def ready(self):
        return self.wait(self.status, lambda sr: not sr & 1)

    def read(self, at, size):
        if at < 0 or size < 0 or (at | size) & 1 or at + size > SIZE:
            raise ValueError("invalid word read")
        out = bytearray()
        for offset in range(at, at + size, 2):
            self.regs.write32(ADDRESS_DATA, offset // 2)
            self.command(READ)
            out.extend((self.regs.read32(ADDRESS_DATA) >> 16).to_bytes(2, "little"))
        return bytes(out)

    def write(self, at, data):
        if at < MANIFEST or (at | len(data)) & 1 or at + len(data) > PAYLOAD + APP_SIZE:
            raise ValueError("invalid or protected word write")
        if self.ready() & 0x0c:
            raise RuntimeError("EEPROM block protection is set")
        for i in range(0, len(data), 2):
            word = data[i:i + 2]
            if self.read(at + i, 2) == word:
                continue
            self.command(WREN)
            try:
                if self.status() & 3 != 2:
                    raise RuntimeError("EEPROM did not accept write enable")
                self.regs.write32(ADDRESS_DATA, int.from_bytes(word, "little") << 16 | ((at + i) // 2))
                self.command(WRITE)
                self.ready()
            finally:
                self.command(WRDI)
            if self.read(at + i, 2) != word:
                raise RuntimeError(f"EEPROM verification failed at byte {at + i:#x}")
        self.regs.barrier()


def stage(eeprom, package):
    header, payload = parse_package(package)
    eeprom.ready()
    verify_witnesses(eeprom)
    prefix = eeprom.read(0, MANIFEST)
    if eeprom.autoload_sha256 and hashlib.sha256(prefix).hexdigest() != eeprom.autoload_sha256:
        raise RuntimeError("autoload region differs from signed enrollment")
    signature, used = struct.unpack_from("<HH", prefix)
    if signature != 0x1516 or not 4 <= used <= MANIFEST or (used - 4) % 8:
        raise ValueError("unexpected switch autoload configuration")
    eeprom.write(MANIFEST, bytes(2))
    if eeprom.read(MANIFEST, 2) != bytes(2):
        raise RuntimeError("failed to invalidate previous manifest")
    eeprom.write(PAYLOAD, payload)
    eeprom.write(MANIFEST + 2, header[2:])
    if eeprom.read(PAYLOAD, APP_SIZE) != payload or eeprom.read(MANIFEST + 2, 62) != header[2:]:
        raise RuntimeError("pre-commit staged content mismatch")
    if eeprom.read(0, MANIFEST) != prefix:
        raise RuntimeError("switch configuration changed")
    eeprom.write(MANIFEST, header[:2])
    if eeprom.read(MANIFEST, HEADER_SIZE) != header:
        raise RuntimeError("manifest commit verification failed")
    return {"release": int.from_bytes(header[12:16], "little"), "payload_sha256": hashlib.sha256(payload).hexdigest()}


def verify_witnesses(eeprom):
    for offset, pattern in ((WITNESS_AT, WITNESS), (INVERSE_AT, INVERSE)):
        if eeprom.read(offset, len(pattern)) != pattern:
            raise RuntimeError("factory EEPROM address or endian witness mismatch")
        if eeprom.read(offset & 0x1ff, len(pattern)) == pattern:
            raise RuntimeError("factory EEPROM address aliases to the boot region")
        for bit in range(13):
            if eeprom.read(offset ^ (2 << bit), len(pattern)) == pattern:
                raise RuntimeError(f"ambiguous EEPROM word address bit {bit}")


def rd(fd, at, count):
    value = os.pread(fd, count, at)
    if len(value) != count:
        raise OSError("short PCI configuration read")
    return int.from_bytes(value, "little")


def find_pcie(fd):
    pos = rd(fd, 0x34, 1)
    seen = set()
    while 0x40 <= pos <= 0xfc and pos % 4 == 0 and pos not in seen:
        seen.add(pos)
        cap = rd(fd, pos, 2)
        if cap & 255 == 0x10:
            return pos
        pos = cap >> 8
    raise ValueError("missing PCIe capability")


def identity(fd):
    cap = find_pcie(fd)
    if (rd(fd, 0, 4), rd(fd, 0x0e, 1) & 0x7f, (rd(fd, cap + 2, 2) >> 4) & 15) != (0xc00812d8, 1, 5):
        raise ValueError("not the expected Diodes upstream bridge")
    if rd(fd, 0xa4, 1) != 0x0d or rd(fd, 0x1a0, 2) != 3:
        raise ValueError("unexpected bridge subsystem or serial capability")
    return {"revision": rd(fd, 8, 1), "subsystem": f"{rd(fd, 0xa8, 4):08x}",
            "dsn": f"{rd(fd, 0x1a4, 8):016x}"}


def check_empty(bridge, devices, blocks):
    bridge = bridge.resolve(strict=True)
    ports = set()
    for item in devices.iterdir():
        path = item.resolve(strict=True)
        if bridge not in path.parents:
            continue
        if path.parent != bridge:
            raise RuntimeError("a downstream PCI device is present")
        with (path / "config").open("rb", buffering=0) as f:
            fd = f.fileno()
            cap = find_pcie(fd)
            flags = rd(fd, cap + 2, 2)
            link_cap = rd(fd, cap + 0x0c, 4)
            port = link_cap >> 24
            if ((flags >> 4) & 15) != 6 or port in ports or rd(fd, 0, 4) != 0xc00812d8:
                raise RuntimeError("unexpected downstream topology")
            ports.add(port)
            if not link_cap & (1 << 20) or rd(fd, cap + 0x12, 2) & 0x2800:
                raise RuntimeError("downstream link active, training, or status unavailable")
            if port == 1:
                if not flags & 0x100 or rd(fd, cap + 0x14, 4) & 0x42 != 0x42:
                    raise RuntimeError("managed card slot unavailable")
                if rd(fd, cap + 0x1a, 2) & 0x40 or not rd(fd, cap + 0x18, 2) & 0x400:
                    raise RuntimeError("card presence detected or slot power on")
    if ports != {1, 4, 5, 6, 7}:
        raise RuntimeError("cannot establish expected empty R9 topology")
    if any(bridge in block.resolve(strict=True).parents for block in blocks.iterdir()):
        raise RuntimeError("storage is still associated with the card slot")


def protected_file(path):
    # The installation directory, signer key, profiles and evidence are administrator-controlled.
    for item in (path, *path.parents):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid or info.st_mode & 0o022:
            raise RuntimeError("factory qualification files must be root-owned and non-writable by others")
    if not path.is_file():
        raise ValueError("expected a regular factory qualification file")
    return path


def verify_qualification(keyring, signature, signed_bytes):
    # gpgv trusts every key in the explicitly named ring. An isolated home
    # also keeps verification independent of an operator's GnuPG environment.
    keyring = keyring.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="tomori-gpgv-") as home:
        try:
            result = subprocess.run(
                [GPGV, "--homedir", home, "--keyring", str(keyring),
                 "--weak-digest", "SHA1", "--status-fd", "1", "--", str(signature), "-"],
                input=signed_bytes, capture_output=True, timeout=15,
            )
        except FileNotFoundError as error:
            raise RuntimeError("install the Linux GnuPG gpgv verifier at /usr/bin/gpgv") from error
    # Only a binary-document signature authenticates these exact bytes. An
    # OpenPGP text-mode signature canonicalizes line endings before verifying.
    valid = [line.split() for line in result.stdout.splitlines() if line.startswith(b"[GNUPG:] VALIDSIG ")]
    if result.returncode or len(valid) != 1 or len(valid[0]) < 11 or valid[0][10] != b"00":
        raise RuntimeError("invalid factory OpenPGP signature for the qualification record")


def load_qualification(dsn, *, root=FACTORY_ROOT):
    """Load a previously enrolled unit from the trusted Linux admin store."""
    if not re.fullmatch("[0-9a-f]{16}", dsn) or dsn in ("0000000000000000", "ffffffffffffffff", "08164896000012d8"):
        raise RuntimeError("unprovisioned factory serial")
    try:
        profile = protected_file(root / "units" / (dsn + ".json"))
        sig = protected_file(profile.with_suffix(".sig"))
        keyring = protected_file(root / "field-qualification.gpg")
    except FileNotFoundError as exc:
        raise RuntimeError(BLOCKED) from exc
    signed_bytes = profile.read_bytes()
    verify_qualification(keyring, sig, signed_bytes)
    record = json.loads(signed_bytes)
    ident = record.get("identity", {})
    # The signed per-unit scheme explicitly binds the chip's default subsystem
    # to a separately provisioned DSN. Never accept a placeholder serial.
    dsn_scheme = record.get("identity_scheme") == "unit-dsn-v1"
    if (record.get("mapping") != PROFILE_ID or ident.get("dsn") != dsn
            or ("identity_scheme" in record and not dsn_scheme)
            or type(ident.get("revision")) is not int or not 0 <= ident["revision"] <= 255
            or not re.fullmatch("[0-9a-f]{8}", ident.get("subsystem", ""))
            or (ident["subsystem"] == "c00812d8" and not dsn_scheme)
            or ident["subsystem"][4:] in ("0000", "ffff")
            or not isinstance(record.get("lot"), str) or not record["lot"].strip()
            or not all(re.fullmatch("[0-9a-f]{64}", record.get(field, ""))
                       for field in ("autoload_sha256", "bootloader_sha256", "evidence_sha256"))):
        raise RuntimeError("invalid factory unit identity or qualification profile")
    digest = record.get("evidence_sha256", "")
    evidence = protected_file(root / "evidence" / digest)
    if not evidence.stat().st_size or hashlib.sha256(evidence.read_bytes()).hexdigest() != digest:
        raise RuntimeError("factory capture digest mismatch")
    return record


def qualification(ident):
    record = load_qualification(ident["dsn"])
    if record["identity"] != ident:
        raise RuntimeError("factory qualification does not match this device")
    return record


class LinuxRegisters:
    def __init__(self, fd, check):
        self.fd, self.check = fd, check

    def read32(self, reg):
        return rd(self.fd, reg, 4)

    def write32(self, reg, value):
        if reg not in (CONTROL, ADDRESS_DATA):
            raise ValueError("unexpected configuration register")
        if reg == CONTROL:
            opcode = (value >> 16) & 255
            if opcode not in (READ, WRITE, WREN, WRDI, RDSR):
                raise ValueError("unexpected EEPROM command")
            if opcode in (WREN, WRITE):
                self.check()
        if os.pwrite(self.fd, value.to_bytes(4, "little"), reg) != 4:
            raise OSError("short PCI configuration write")

    def barrier(self):
        # PCI config writes are synchronous; EEPROM.ready() polls the independent SPI WIP.
        self.check()


@contextmanager
def linux_session(bdf, update):
    if sys.platform != "linux" or not BDF.fullmatch(bdf):
        raise ValueError("expected a Linux machine and a complete lower-case PCI BDF")
    import fcntl
    devices = Path("/sys/bus/pci/devices")
    node = (devices / bdf).resolve(strict=True)
    with (node / "config").open("rb", buffering=0) as probe:
        ident = identity(probe.fileno())
        if not update:
            yield ident
            return
        record = qualification(ident)
        blocks = Path("/sys/class/block")
        check_empty(node, devices, blocks)
        lock = os.open(f"/run/tomori-field-{ident['dsn']}.lock",
                       os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with (node / "config").open("r+b", buffering=0) as live:
                fd = live.fileno()
                def check():
                    if identity(fd) != ident or not os.path.samestat(node.stat(), pinned):
                        raise RuntimeError("enrolled bridge changed during update")
                    check_empty(node, devices, blocks)
                pinned = node.stat()
                check()
                yield EEPROM(LinuxRegisters(fd, check), autoload_sha256=record["autoload_sha256"])
        finally:
            os.close(lock)


@contextmanager
def locked_fixture(path):
    path = path.resolve(strict=True)
    if sys.platform == "linux":
        if any(path.is_relative_to(root) for root in ("/dev", "/sys", "/proc")):
            raise ValueError("fixture path is a kernel interface")
    with path.open("r+b", buffering=0) as file:
        model = FileRegisters(file)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, SIZE)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if sys.platform == "linux":
                # sysfs NVM binary attributes can look like regular 16 KiB files,
                # even when bind-mounted somewhere outside /sys.
                fdinfo = Path(f"/proc/self/fdinfo/{file.fileno()}").read_text()
                mount_id = re.search(r"^mnt_id:\s+(\d+)$", fdinfo, re.MULTILINE)
                mounts = Path("/proc/self/mountinfo").read_text().splitlines()
                kind = next((row.split(" - ")[1].split()[0] for row in mounts
                             if mount_id and row.split()[0] == mount_id.group(1)), "")
                if kind not in {"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "overlay", "9p",
                                "drvfs", "ntfs3", "fuseblk", "vfat", "exfat", "zfs"}:
                    raise ValueError("fixture must be a file on a recognized storage filesystem")
        yield EEPROM(model, sleep=lambda _: None)


def main(argv=None):
    args = argparse.ArgumentParser(description=__doc__)
    sub = args.add_subparsers(dest="action", required=True)
    fixture = sub.add_parser("stage-image", help="stage a package in an existing 16 KiB file fixture")
    fixture.add_argument("image", type=Path)
    fixture.add_argument("package", type=Path)
    probe = sub.add_parser("probe-linux", help="read only the identification of a specified bridge")
    probe.add_argument("bdf")
    live = sub.add_parser("stage-linux", help="stage on an individually factory-qualified Linux board")
    live.add_argument("bdf")
    live.add_argument("package", type=Path)
    options = args.parse_args(argv)
    if options.action == "probe-linux":
        with linux_session(options.bdf, False) as ident:
            return ident
    package = options.package.read_bytes()
    parse_package(package)
    target = locked_fixture(options.image) if options.action == "stage-image" else linux_session(options.bdf, True)
    with target as eeprom:
        return stage(eeprom, package)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), indent=2))
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"staging failed: {error}")
