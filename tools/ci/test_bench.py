"""Synthetic physical-bench snapshots, with no host hardware access."""
import os
from pathlib import Path
import tempfile
import unittest

import bench


SERIAL = "0102030405060708"
MODEL = "Example SD Express"
CAP = 0x68


def put(data, pos, size, value):
    data[pos:pos + size] = value.to_bytes(size, "little")


def config(number):
    data = bytearray(512)
    for at, size, value in [(0, 4, bench.SWITCH), (6, 2, 0x10), (10, 2, 0x0604),
                            (14, 1, 1), (0x34, 1, CAP), (CAP, 1, 0x10)]:
        put(data, at, size, value)
    flags = 0x52 if number == 0 else (0x162 if number == 1 else 0x62)
    put(data, CAP + 2, 2, flags)
    put(data, CAP + 12, 4, 0x00040013 if number == 0 else (number << 24) | 0x00380013)
    if number == 0:
        put(data, CAP + 0x12, 2, 0x13)
        put(data, 0x1a0, 2, 3)
        put(data, 0x1a4, 8, int(SERIAL, 16))
    elif number == 1:
        put(data, CAP + 0x14, 4, bench.MANAGED)
        put(data, CAP + 0x18, 2, 0x400)
    return data


class PhysicalSnapshot(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        if os.name == "nt":
            # NTFS cannot represent Linux BDF directory names containing ':'.
            self.skipTest("physical Linux sysfs fixtures require colon-capable file names")
        self.up = self.root / "devices/pci0000:00" / "0000:20:00.0"
        self.up.mkdir(parents=True)
        (self.up / "config").write_bytes(config(0))
        bus = self.root / "bus/pci/devices"
        bus.mkdir(parents=True)
        (bus / self.up.name).symlink_to(self.up, target_is_directory=True)
        self.down = {}
        for number in (1, 4, 5, 6, 7):
            path = self.up / f"0000:21:{number:02x}.0"
            path.mkdir()
            (path / "config").write_bytes(config(number))
            self.down[number] = path
        self.row = {"location": str(self.up), "name": "Tomori microSD Express M.2",
                    "identification": "layout", "models": []}

    def sample(self, card=None):
        return bench.snapshot([self.row], SERIAL, card, self.root)

    def test_empty_card_and_wrong_unit(self):
        self.assertIsNone(self.sample()["card_gen"])
        with self.assertRaisesRegex(ValueError, "configured unit DSN"):
            bench.snapshot([self.row], "1102030405060708", None, self.root)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            bench.snapshot([self.row, self.row], SERIAL, None, self.root)
        self.row["models"] = [None]
        with self.assertRaisesRegex(ValueError, "CLI identity or card"):
            self.sample()

    def test_card_and_inconsistent_live_state(self):
        self.row["models"] = [MODEL]
        slot = self.down[1]
        config_path = slot / "config"
        data = bytearray(config_path.read_bytes())
        put(data, CAP + 0x12, 2, 0x2013)
        put(data, CAP + 0x18, 2, 0)
        put(data, CAP + 0x1a, 2, 0x40)
        config_path.write_bytes(data)
        endpoint = slot / "0000:22:00.0"
        controller = endpoint / "nvme/nvme5"
        controller.mkdir(parents=True)
        (endpoint / "class").write_text("0x010802")
        (controller / "model").write_text(MODEL)
        self.assertEqual(self.sample(MODEL)["card_gen"], 3)
        (controller / "model").write_text("Different")
        with self.assertRaisesRegex(ValueError, "model reported"):
            self.sample(MODEL)
        put(data, CAP + 0x18, 2, 0x400)
        config_path.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "slot power"):
            self.sample(MODEL)

    def test_slot_or_port_mismatch(self):
        data = config(1)
        put(data, CAP + 0x14, 4, bench.MANAGED | 0x20)
        (self.down[1] / "config").write_bytes(data)
        with self.assertRaisesRegex(ValueError, "managed hotplug"):
            self.sample()
        (self.down[1] / "config").write_bytes(config(1))
        (self.down[7] / "config").write_bytes(config(4))
        with self.assertRaisesRegex(ValueError, "downstream port"):
            self.sample()


class Expectations(unittest.TestCase):
    def test_config_and_no_placeholders(self):
        self.assertEqual(bench.expectations({"dsn": SERIAL, "card_model": None}), (SERIAL, None))
        self.assertEqual(bench.expectations({"dsn": SERIAL, "card_model": MODEL}), (SERIAL, MODEL))
        for item in [{"dsn": SERIAL}, {"dsn": "08164896000012d8", "card_model": None},
                     {"dsn": SERIAL, "card_model": " "}, {"dsn": SERIAL, "card_model": "A\nB"}]:
            with self.subTest(item=item), self.assertRaises(ValueError):
                bench.expectations(item)
