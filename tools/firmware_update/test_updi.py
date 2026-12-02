"""Run via unittest discover. Set A7_AVRDUDE to exercise the official dryrun backend."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import updi


def device():
    return {
        "signature": bytes.fromhex("1e9421"), "sernum": bytes(range(10)),
        "fuses": bytes.fromhex("00007eff00f6ff0000ff"), "lock": b"\xc5",
        "eeprom": b"a" * 256, "usersig": b"b" * 32, "flash": b"\xff" * updi.FLASH_SIZE,
    }


class Guards(unittest.TestCase):
    def test_pinned_image_and_encoding(self):
        image = updi.pinned_flash()
        exported = updi.full_hex(image)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.hex"
            path.write_bytes(exported.replace(b"\n", b"\r\n"))
            self.assertEqual(updi.pinned_flash(path), image)
            for invalid in (exported[:-30], exported[76:], b":020000040001F9\n" + exported,
                            exported.replace(b":20000000", b":20000100", 1),
                            updi.full_hex(b"\xff" * updi.FLASH_SIZE)):
                path.write_bytes(invalid)
                with self.assertRaises(ValueError):
                    updi.pinned_flash(path)

    def test_signature_serial_and_unlocked_part(self):
        for key, value in (("signature", bytes.fromhex("1e9422")), ("lock", b"\xff"),
                           ("sernum", b"\xff" * 10), ("sernum", bytes(10)), ("flash", b"")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                updi.validate_device(dict(device(), **{key: value}))

    def test_fuses_use_defined_bits(self):
        snapshot = device()
        updi.validate_device(snapshot)
        # Reserved bits can read differently between a part and a simulator.
        updi.validate_device(dict(snapshot, fuses=bytes.fromhex("0000020000c407000000")))
        for name, (index, mask, _) in updi.FUSES.items():
            fuses = bytearray(snapshot["fuses"])
            fuses[index] ^= mask & -mask
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                updi.validate_device(dict(snapshot, fuses=bytes(fuses)))

    def test_readback_compares_every_full_region(self):
        before = device()
        image = updi.pinned_flash()
        for mem in updi.SIZES:
            after = dict(before, flash=image)
            broken = bytearray(after[mem])
            broken[-1] ^= 1
            after[mem] = bytes(broken)
            with self.subTest(mem=mem), self.assertRaisesRegex(ValueError, mem):
                updi.readback(before, after, image)

    def test_unapproved_image_never_opens_programmer(self):
        with patch.object(updi.subprocess, "Popen") as launch, self.assertRaisesRegex(ValueError, "pinned"):
            updi.fixture_session([], SimpleNamespace(action="program"), bytes(updi.FLASH_SIZE))
        launch.assert_not_called()

    def test_short_final_preflight_read_times_out_before_sending_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            args = SimpleNamespace(action="program", backup=Path(temp) / "backup")
            child = ("import pathlib,time; pathlib.Path('before-flash.bin')"
                     ".write_bytes(bytes(16383)); print('short snapshot', flush=True); time.sleep(10)")
            with patch.object(updi, "PREFLIGHT_TIMEOUT", 1), patch.object(updi, "full_hex") as payload:
                with self.assertRaisesRegex(RuntimeError, r"(?s)preflight timeout.*short snapshot"):
                    updi.fixture_session([sys.executable, "-c", child], args, updi.pinned_flash())
                payload.assert_not_called()
                self.assertFalse(args.backup.exists())

    def test_nonreading_programmer_is_killed_after_preflight(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            snapshot = device()
            for mem, data in snapshot.items():
                (directory / f"before-{mem}.bin").write_bytes(data)
            args = SimpleNamespace(action="program", backup=directory / "backup",
                                   serial=snapshot["sernum"].hex(), from_sha256=updi.digest(snapshot["flash"]))
            child = ("import pathlib,shutil,sys,time; "
                     "s=pathlib.Path(sys.argv[1]); "
                     "[shutil.copyfile(p,p.name) for p in s.glob('before-*.bin') if p.name!='before-flash.bin']; "
                     "shutil.copyfile(s/'before-flash.bin','before-flash.bin'); "
                     "print('stalled receiver', flush=True); time.sleep(10)")
            with patch.object(updi, "PROGRAM_TIMEOUT", 0.25):
                with self.assertRaisesRegex(RuntimeError, "stalled receiver"):
                    updi.fixture_session([sys.executable, "-c", child, str(directory)], args, updi.pinned_flash())
            self.assertTrue((args.backup / "recovery.json").is_file())


AVRDUDE = os.environ.get("A7_AVRDUDE") or shutil.which("avrdude")


@unittest.skipUnless(AVRDUDE, "provide official AVRDUDE 8.1 with A7_AVRDUDE for process tests")
class AvrdudeDryrun(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.image = updi.pinned_flash()
        self.command = [str(Path(AVRDUDE).resolve()), "-c", "dryrun"]
        # The test backend seeds a stale final flash page as well as user-owned bytes.
        # The CLI only permits serialupdi and never takes these setup operations.
        self.old = b"\xff" * (updi.FLASH_SIZE - 64) + bytes(64)
        self.seed = self.directory / "seed.hex"
        self.seed.write_bytes(updi.full_hex(self.old))
        self.command += ["-U", f"flash:w:{self.seed}:i", "-U", "eeprom:w:0x45:m",
                         "-U", "usersig:w:0x70:m"]
        inventory = updi.fixture_session(self.command, SimpleNamespace(action="inspect"), self.image)
        self.assertEqual(inventory["before_sha256"], updi.digest(self.old))
        self.args = SimpleNamespace(action="program", serial=inventory["serial"],
                                    from_sha256=inventory["before_sha256"], backup=self.directory / "original")

    def test_full_update_and_interrupted_image_recovery(self):
        result = updi.fixture_session(self.command, self.args, self.image)
        self.assertEqual(result["verified_flash_sha256"], updi.IMAGE_SHA256)
        self.assertEqual((self.args.backup / "before-flash.bin").read_bytes(), self.old)
        self.assertEqual((self.args.backup / "before-eeprom.bin").read_bytes()[0], 0x45)
        self.assertEqual((self.args.backup / "before-usersig.bin").read_bytes()[0], 0x70)
        # A fresh simulated target has the same serial/non-flash memory with a torn update.
        torn = self.image[:2496] + bytes([0x55] * 32) + self.old[2528:]
        self.seed.write_bytes(updi.full_hex(torn))
        self.args.action = "recover"
        recovered = updi.fixture_session(self.command, self.args, self.image)
        self.assertEqual(recovered["before_sha256"], updi.digest(torn))
        self.assertEqual(recovered["verified_flash_sha256"], updi.IMAGE_SHA256)

    def test_page_erase_needed_for_zero_to_one_transition(self):
        # A real AVRDUDE process emulates NOR flash: omitting -D allows
        # erase-before-write, while an attempt at 0x00 -> 0xff with -D must fail.
        exe = self.command[0]
        base = [exe, "-N", "-c", "dryrun", "-p", "t1616", "-A", "-vvv"]
        ops = ["-U", "flash:w:0:m", "-U", "flash:w:0xff:m"]
        result = subprocess.run(base + ops, capture_output=True, check=True)
        self.assertIn(b"NOT erasing chip as page erase", result.stderr)
        self.assertIn(b"auto_erase = 1", result.stderr)
        disabled = subprocess.run(base + ["-D"] + ops, capture_output=True)
        self.assertNotEqual(disabled.returncode, 0)
        self.assertIn(b"auto_erase = 0", disabled.stderr)
        self.assertIn(b"flash verification mismatch", disabled.stderr)

    def test_wrong_serial_and_starting_flash_withhold_program_bytes(self):
        for name, value in (("serial", "12" * 10), ("from_sha256", "03" * 32)):
            with self.subTest(name=name), patch.object(self.args, name, value), patch.object(updi, "full_hex") as payload:
                with self.assertRaises(ValueError):
                    updi.fixture_session(self.command, self.args, self.image)
                payload.assert_not_called()
                self.assertFalse(self.args.backup.exists())

    def test_existing_backup_and_wrong_recovery_memory_withhold_program_bytes(self):
        updi.fixture_session(self.command, self.args, self.image)
        with patch.object(updi, "full_hex") as payload:
            with self.assertRaises(FileExistsError):
                updi.fixture_session(self.command, self.args, self.image)
            self.args.action = "recover"
            with self.assertRaisesRegex(ValueError, "eeprom"):
                updi.fixture_session(self.command + ["-U", "eeprom:w:0xAA:m"], self.args, self.image)
            (self.args.backup / "before-usersig.bin").write_bytes(bytes(32))
            with self.assertRaisesRegex(ValueError, "bundle"):
                updi.fixture_session(self.command, self.args, self.image)
            payload.assert_not_called()


if __name__ == "__main__":
    unittest.main()
