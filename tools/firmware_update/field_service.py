"""Validate a per-unit field-boot snapshot for offline UPDI service."""

import binascii
from pathlib import Path
import sys

# Both service entry points use the same package format as factory provisioning.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "field_update"))
import field_image

APP_BASE = field_image.APP_BASE


def accepted_manifest(eeprom):
    records = []
    for offset in (0, 96):
        if eeprom[offset + 68] != field_image.JOURNAL_MARKER:
            continue
        record = eeprom[offset:offset + 64]
        stored_crc = int.from_bytes(eeprom[offset + 64:offset + 68], "little")
        release = int.from_bytes(record[12:16], "little")
        prefix = field_image.HEADER.pack(field_image.MAGIC, field_image.FORMAT, field_image.TARGET,
                                         release, field_image.APP_SIZE, field_image.APP_BASE)
        if not release or record[:32] != prefix or binascii.crc32(record) != stored_crc:
            raise ValueError("damaged committed update journal; cannot establish accepted release")
        records.append((release, record))
    if not records or (len(records) == 2 and records[0][0] == records[1][0] and records[0] != records[1]):
        raise ValueError("absent or conflicting update journal; cannot establish accepted release")
    return max(records)[1]


def verify_accepted_app(snapshot, flash):
    manifest = accepted_manifest(snapshot["eeprom"])
    try:
        return field_image.verify(snapshot["usersig"], manifest + flash[field_image.APP_BASE:])
    except ValueError as error:
        raise ValueError("image does not authenticate as this unit's currently accepted application") from error
