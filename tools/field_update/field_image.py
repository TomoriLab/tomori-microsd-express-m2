"""Build per-unit A7 update packages and the matching factory flash/EEPROM pair."""

import argparse
import binascii
from hashlib import blake2s, sha256
import hmac
import io
import json
import os
from pathlib import Path
import secrets
import struct
import sys
import zipfile


APP_BASE = 0x1E00
FLASH_END = 0x4000
APP_SIZE = FLASH_END - APP_BASE
HEADER = struct.Struct("<8sHHIII8x")
MAGIC = b"TOMORI7U"
FORMAT = 1
TARGET = 0x0709
JOURNAL_MARKER = 0xA5
VECTOR_BYTES = 31 * 4
MAPPING_MARKER = b"TMR7-308-P0-LE1!"


def check_key(key):
    if len(key) != 32 or key in (bytes(32), b"\xff" * 32):
        raise ValueError("provide the 32-byte key provisioned for this unit")


def read_region(path, start, end):
    """Decode one AVR Intel HEX address range and fill erased locations with 0xff."""
    region = bytearray(b"\xff" * (end - start))
    present = bytearray(len(region))
    base = 0
    lines = path.read_text(encoding="ascii").splitlines()
    if not lines or lines[-1].upper() != ":00000001FF":
        raise ValueError(f"{path}: missing final EOF record")
    for number, line in enumerate(lines[:-1], 1):
        if not line.startswith(":"):
            raise ValueError(f"{path}:{number}: missing Intel HEX record")
        record = bytes.fromhex(line[1:])
        if len(record) < 5 or len(record) != record[0] + 5 or sum(record) & 255:
            raise ValueError(f"{path}:{number}: invalid record length or checksum")
        address = int.from_bytes(record[1:3], "big")
        kind, data = record[3], record[4:-1]
        if kind in (2, 4) and address == 0 and len(data) == 2:
            base = int.from_bytes(data, "big") << (4 if kind == 2 else 16)
            continue
        # GNU objcopy may emit the ELF entry point as an Intel start-address record.
        if kind in (3, 5) and address == 0 and len(data) == 4:
            continue
        if kind != 0 or not data:
            raise ValueError(f"{path}:{number}: unexpected record type")
        offset = base + address - start
        last = offset + len(data)
        if offset < 0 or last > len(region) or any(present[offset:last]):
            raise ValueError(f"{path}:{number}: record outside image or overlapping data")
        region[offset:last] = data
        present[offset:last] = b"\x01" * len(data)
    if not all(present[:VECTOR_BYTES]):
        raise ValueError(f"{path}: incomplete vector table at 0x{start:04x}")
    for offset in range(0, VECTOR_BYTES, 4):
        opcode, word_address = struct.unpack_from("<HH", region, offset)
        target = 2 * word_address - start
        if (opcode != 0x940C or target < VECTOR_BYTES or target + 2 > len(region)
                or not all(present[target:target + 2])):
            raise ValueError(f"{path}: vector {offset // 4} does not jump to a defined instruction")
    return bytes(region)


def package(key, release, payload):
    check_key(key)
    if not 0 < release <= 0xFFFFFFFF or len(payload) != APP_SIZE:
        raise ValueError("invalid release counter or padded application length")
    prefix = HEADER.pack(MAGIC, FORMAT, TARGET, release, APP_SIZE, APP_BASE)
    tag = blake2s(prefix + payload, key=key).digest()
    return prefix + tag + payload


def verify(key, blob):
    if len(blob) != 64 + APP_SIZE:
        raise ValueError("invalid package length")
    release = int.from_bytes(blob[12:16], "little")
    expected = package(key, release, blob[64:])
    if not hmac.compare_digest(expected[:64], blob[:64]):
        raise ValueError("package header or per-unit authentication tag mismatch")
    return release


def reserved_switch_image(template):
    from host import APP_SIZE, INVERSE, INVERSE_AT, MANIFEST, PAYLOAD, SIZE, WITNESS, WITNESS_AT

    if len(template) != SIZE:
        raise ValueError("expected a full 16 KiB SPI EEPROM template")
    signature, used = struct.unpack_from("<HH", template)
    if signature != 0x1516 or not 4 <= used <= MANIFEST or (used - 4) % 8:
        raise ValueError("switch autoload configuration exceeds the protected prefix or has an unknown format")
    if any(byte != 0xff for byte in template[MANIFEST:PAYLOAD + APP_SIZE]):
        raise ValueError("factory SPI template already uses the update staging region")
    image = bytearray(template)
    for offset, pattern in ((WITNESS_AT, WITNESS), (INVERSE_AT, INVERSE)):
        if image[offset:offset + len(pattern)] not in (b"\xff" * len(pattern), pattern):
            raise ValueError("factory SPI template uses the witness region")
        image[offset:offset + len(pattern)] = pattern
    return bytes(image)


def factory_archive(key, release, boot, app, qualified_spi=None):
    update = package(key, release, app)
    manifest = update[:64]
    journal = bytearray(b"\xff" * 256)
    journal[:64] = manifest
    struct.pack_into("<I", journal, 64, binascii.crc32(manifest))
    journal[68] = JOURNAL_MARKER
    if len(boot) != APP_BASE:
        raise ValueError("incorrect boot region length")
    if qualified_spi is not None:
        journal[0xe0:0xf0] = MAPPING_MARKER
    files = {"flash.bin": boot + app, "internal-eeprom.bin": bytes(journal)}
    if qualified_spi is not None:
        from host import MANIFEST, PAYLOAD

        # The resident loader can restore this exact accepted release even when the
        # application's reset vector is lost and the upstream PCIe gate is closed.
        spi = bytearray(reserved_switch_image(qualified_spi))
        spi[MANIFEST:MANIFEST + len(manifest)] = manifest
        spi[PAYLOAD:PAYLOAD + APP_SIZE] = app
        files["switch-eeprom.bin"] = bytes(spi)
    inventory = {
        "target": "Tomori microSD Express M.2 A7 R9 / ATtiny1616",
        "release": release,
        "application_address": APP_BASE,
        "sha256": {name: sha256(data).hexdigest() for name, data in files.items()},
    }
    files["inventory.json"] = (json.dumps(inventory, indent=2) + "\n").encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, data in files.items():
            entry = zipfile.ZipInfo(name)
            archive.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED)
    return output.getvalue()


def save_new(path, data):
    # Never replace a previously provisioned key, release, or factory image.
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(descriptor, "wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    keygen = commands.add_parser("new-key", help="generate a factory-side key for one unit")
    keygen.add_argument("--out", required=True, type=Path)
    for name in ("pack", "verify", "factory"):
        command = commands.add_parser(name)
        command.add_argument("--key-file", required=True, type=Path)
        if name == "verify":
            command.add_argument("package", type=Path)
            continue
        command.add_argument("--app", required=True, type=Path, help="relocated field application Intel HEX")
        command.add_argument("--release", required=True, type=int)
        command.add_argument("--out", required=True, type=Path)
        if name == "factory":
            command.add_argument("--boot", required=True, type=Path, help="resident bootloader Intel HEX")
            command.add_argument("--qualified-dsn", help="unit in the trusted Linux qualification store")
            command.add_argument("--switch-template", type=Path, help="qualified unit's 16 KiB factory SPI template")
    args = parser.parse_args()
    if args.action == "new-key":
        save_new(args.out, secrets.token_bytes(32))
        return
    key = args.key_file.read_bytes()
    if args.action == "verify":
        print(f"Authenticated release {verify(key, args.package.read_bytes())}")
        return
    app = read_region(args.app, APP_BASE, FLASH_END)
    if args.action == "factory":
        boot = read_region(args.boot, 0, APP_BASE)
        if bool(args.qualified_dsn) != bool(args.switch_template):
            raise ValueError("supply both the qualified unit DSN and its switch template")
        spi = None
        if args.qualified_dsn:
            from host import MANIFEST, load_qualification

            record = load_qualification(args.qualified_dsn)
            template = args.switch_template.read_bytes()
            if (sha256(boot).hexdigest() != record["bootloader_sha256"]
                    or sha256(template[:MANIFEST]).hexdigest() != record["autoload_sha256"]):
                raise ValueError("factory boot or switch prefix differs from the qualified unit")
            spi = template
        output = factory_archive(key, args.release, boot, app, spi)
    else:
        output = package(key, args.release, app)
    save_new(args.out, output)
    print(f"{args.out.name}  {len(output)} bytes  SHA-256 {sha256(output).hexdigest()}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"Image preparation failed: {error}")
