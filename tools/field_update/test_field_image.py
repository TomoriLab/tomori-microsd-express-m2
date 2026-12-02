import binascii
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

import field_image as image


def hex_record(address, data, kind=0):
    header = bytes((len(data),)) + address.to_bytes(2, "big") + bytes((kind,))
    record = header + data
    return ":" + (record + bytes((-sum(record) & 255,))).hex().upper()


class FieldPackage(unittest.TestCase):
    def setUp(self):
        self.key = bytes(range(32))
        self.app = b"a" * image.APP_SIZE

    def test_exact_per_unit_authentication(self):
        blob = image.package(self.key, 9, self.app)
        self.assertEqual(len(blob), 64 + image.APP_SIZE)
        self.assertEqual(image.verify(self.key, blob), 9)
        for position in (0, 8, 11, 12, 16, 20, 31, 32, 63, 64, len(blob) - 1):
            changed = bytearray(blob)
            changed[position] ^= 1
            with self.subTest(position=position), self.assertRaises(ValueError):
                image.verify(self.key, changed)
        for wrong in (bytes(32), b"\xff" * 32, b"K" * 32, b"short"):
            with self.assertRaises(ValueError):
                image.verify(wrong, blob)

    def test_memory_regions_and_journal_match_chip_layout(self):
        boot = bytes(image.APP_BASE)
        blob = image.package(self.key, 9, self.app)
        built = image.factory_archive(self.key, 9, boot, self.app)
        with zipfile.ZipFile(io.BytesIO(built)) as archive:
            self.assertEqual(set(archive.namelist()), {"flash.bin", "internal-eeprom.bin", "inventory.json"})
            self.assertEqual(archive.read("flash.bin"), boot + self.app)
            journal = archive.read("internal-eeprom.bin")
            self.assertEqual(journal[:64], blob[:64])
            self.assertEqual(int.from_bytes(journal[64:68], "little"), binascii.crc32(blob[:64]))
            self.assertEqual(journal[68], 0xa5)
            self.assertEqual(journal[69:], b"\xff" * (256 - 69))

    def test_factory_witnesses_preserve_autoload_and_reserved_data(self):
        template = bytearray(b"\xff" * 16384)
        template[:4] = bytes.fromhex("16150400")
        template[-1] = 0x37
        prepared = image.reserved_switch_image(template)
        differences = {i for i in range(len(template)) if template[i] != prepared[i]}
        self.assertEqual(differences, set(range(0x3000, 0x3010)) | set(range(0x3080, 0x3090)))
        self.assertEqual(image.reserved_switch_image(prepared), prepared)
        for at in (0x120, 0x201, 0x3001, 0x308f):
            dirty = bytearray(template)
            dirty[at] = 1
            with self.assertRaises(ValueError):
                image.reserved_switch_image(dirty)
        with self.assertRaises(ValueError):
            image.reserved_switch_image(template[:-1])

    def test_qualified_factory_image_contains_the_accepted_recovery_package(self):
        import host
        template = bytearray(b"\xff" * host.SIZE)
        template[:4] = bytes.fromhex("16150400")
        template[-1] = 0x37
        baseline = image.reserved_switch_image(template)
        built = image.factory_archive(self.key, 9, bytes(image.APP_BASE), self.app, baseline)
        with zipfile.ZipFile(io.BytesIO(built)) as archive:
            spi = archive.read("switch-eeprom.bin")
            journal = archive.read("internal-eeprom.bin")
        expected = bytearray(baseline)
        expected[host.MANIFEST:host.MANIFEST + 64] = journal[:64]
        expected[host.PAYLOAD:host.PAYLOAD + image.APP_SIZE] = self.app
        self.assertEqual(journal[0xe0:0xf0], image.MAPPING_MARKER)
        self.assertEqual(spi[host.MANIFEST:host.MANIFEST + 64], journal[:64])
        self.assertEqual(spi, expected)
        blob = spi[host.MANIFEST:host.MANIFEST + 64] + spi[host.PAYLOAD:host.PAYLOAD + image.APP_SIZE]
        self.assertEqual(image.verify(self.key, blob), 9)

    def test_vectors_and_relocation_are_checked_before_packaging(self):
        base = image.APP_BASE
        body = b"\x0c\x94" + ((base + 124) // 2).to_bytes(2, "little")
        data = body * 31 + b"\xff\xcf"
        good = hex_record(base, data)
        eof = ":00000001FF"
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "app.hex"
            path.write_text(good + "\n" + eof)
            self.assertEqual(image.read_region(path, base, image.FLASH_END)[:126], data)
            for rows in ((good, good), (hex_record(0, data),), (hex_record(base, body * 31),),
                         (good[:-2] + "00",), (hex_record(base, bytes(126)),)):
                path.write_text("\n".join((*rows, eof)))
                with self.assertRaises(ValueError):
                    image.read_region(path, base, image.FLASH_END)

    def test_existing_factory_key_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "key.bin"
            image.save_new(path, self.key)
            with self.assertRaises(FileExistsError):
                image.save_new(path, bytes(32))
            self.assertEqual(path.read_bytes(), self.key)


if __name__ == "__main__":
    unittest.main()
