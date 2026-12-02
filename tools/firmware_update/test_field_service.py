import binascii
import os
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from field_service import accepted_manifest, field_image
import updi


def record(key, release, payload):
    manifest = field_image.package(key, release, payload)[:64]
    return manifest + binascii.crc32(manifest).to_bytes(4, "little") + bytes([field_image.JOURNAL_MARKER])


class Journal(unittest.TestCase):
    def test_newer_record_conflict_and_torn_record(self):
        payload = bytes(field_image.APP_SIZE)
        key = bytes(range(32))
        first = record(key, 5, payload)
        next_record = record(key, 6, payload)
        journal = bytearray([255]) * 256
        journal[:69], journal[96:165] = first, next_record
        self.assertEqual(accepted_manifest(journal), next_record[:64])
        journal[164] = 0
        self.assertEqual(accepted_manifest(journal), first[:64])
        journal[96:165] = record(key, 5, bytes([1]) * field_image.APP_SIZE)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            accepted_manifest(journal)
        journal[68] = 0
        journal[160] ^= 1
        with self.assertRaisesRegex(ValueError, "damaged"):
            accepted_manifest(journal)


AVRDUDE = os.environ.get("A7_AVRDUDE") or shutil.which("avrdude")


@unittest.skipUnless(AVRDUDE, "set A7_AVRDUDE to AVRDUDE 8.1 for the physical service dry-run")
class FieldServiceDryrun(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        dist = Path(__file__).resolve().parents[2] / "work/A7-routing/rust/field-boot/dist"
        self.boot = field_image.read_region(dist / "boot.hex", 0, field_image.APP_BASE)
        self.app = field_image.read_region(dist / "app.hex", field_image.APP_BASE, field_image.FLASH_END)
        self.flash = self.boot + self.app
        self.key = bytes(range(1, 33))
        self.journal = bytearray([255]) * 256
        self.journal[:69] = record(self.key, 7, self.app)
        self.journal[0xe0:0xf0] = field_image.MAPPING_MARKER
        self.seed = self.directory / "flash.hex"
        self.keyfile = self.directory / "userrow.bin"
        self.journal_file = self.directory / "eeprom.bin"
        self.seed.write_bytes(updi.full_hex(self.flash))
        self.keyfile.write_bytes(self.key)
        self.journal_file.write_bytes(self.journal)
        # Setup writes below exist only in the isolated AVRDUDE dry-run instance.
        self.command = [str(Path(AVRDUDE).resolve()), "-c", "dryrun", "-U", f"flash:w:{self.seed}:i",
                        "-U", f"eeprom:w:{self.journal_file}:r", "-U", f"usersig:w:{self.keyfile}:r",
                        "-U", "fuse1:w:0x44:m", "-U", "fuse8:w:0x1e:m"]
        serial = updi.fixture_session([self.command[0], "-c", "dryrun"], SimpleNamespace(action="inspect"),
                                      updi.pinned_flash())["serial"]
        self.archive = self.directory / "backup.bin"
        self.backup_args = SimpleNamespace(action="field-backup", serial=serial, out=self.archive,
                                           boot_sha256=updi.digest(self.boot))
        self.restore_args = SimpleNamespace(action="field-restore", serial=serial, sha256=updi.digest(self.flash))

    def test_capture_and_restore_both_corrupted_regions(self):
        captured = updi.fixture_session(self.command, self.backup_args, None)
        self.assertEqual(captured["accepted_release"], 7)
        self.assertEqual(self.archive.read_bytes(), self.flash)
        self.seed.write_bytes(updi.full_hex(bytes(updi.FLASH_SIZE)))
        restored = updi.fixture_session(self.command, self.restore_args, self.archive.read_bytes())
        self.assertEqual(restored["before_sha256"], updi.digest(bytes(updi.FLASH_SIZE)))
        self.assertEqual(restored["verified_flash_sha256"], captured["before_sha256"])
        self.assertEqual(restored["accepted_release"], 7)

    def test_read_only_inspection_identifies_a_bricked_field_unit(self):
        self.seed.write_bytes(updi.full_hex(bytes(updi.FLASH_SIZE)))
        with patch.object(updi, "full_hex", side_effect=AssertionError("unexpected write")):
            found = updi.fixture_session(self.command, SimpleNamespace(action="inspect"), None)
        self.assertEqual(found["profile"], "field-boot")
        self.assertEqual(found["serial"], self.backup_args.serial)
        self.assertEqual(found["before_sha256"], updi.digest(bytes(updi.FLASH_SIZE)))
        self.assertIsNone(found["verified_flash_sha256"])

    def test_stale_backup_wrong_serial_wrong_key_and_wrong_pin_withhold_programming(self):
        old = self.boot + bytes(field_image.APP_SIZE)
        with patch.object(updi, "full_hex") as encode:
            self.restore_args.sha256 = updi.digest(old)
            with self.assertRaisesRegex(ValueError, "currently accepted"):
                updi.fixture_session(self.command, self.restore_args, old)
            self.restore_args.sha256 = "c" * 64
            with self.assertRaisesRegex(ValueError, "digest"):
                updi.fixture_session(self.command, self.restore_args, self.flash)
            self.restore_args.sha256 = updi.digest(self.flash)
            with patch.object(self.restore_args, "serial", "ab" * 10):
                with self.assertRaisesRegex(ValueError, "serial"):
                    updi.fixture_session(self.command, self.restore_args, self.flash)
            self.keyfile.write_bytes(b"x" * 32)
            with self.assertRaisesRegex(ValueError, "authenticate"):
                updi.fixture_session(self.command, self.restore_args, self.flash)
            encode.assert_not_called()


if __name__ == "__main__":
    unittest.main()
