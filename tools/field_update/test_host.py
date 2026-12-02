import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("tomori_field_host", Path(__file__).with_name("host.py"))
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)


def make_fixture():
    image = bytearray(b"\xff" * h.SIZE)
    image[:4] = struct.pack("<HH", 0x1516, 60)
    image[h.WITNESS_AT:h.WITNESS_AT + 16] = h.WITNESS
    image[h.INVERSE_AT:h.INVERSE_AT + 16] = h.INVERSE
    header = struct.pack("<8sHHIII8s", h.MAGIC, 1, 0x0709, 2, h.APP_SIZE, h.APP_BASE, bytes(8))
    # Host accepts opaque tags. Only the confidential MCU key can authenticate this record.
    return image, header + bytes(range(32)) + bytes(range(256)) * (h.APP_SIZE // 256)


class Staging(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "eeprom.bin"
        self.image, self.package = make_fixture()
        self.path.write_bytes(self.image)

    def test_staging_preserves_unowned_regions_and_commits(self):
        package_file = self.path.with_suffix(".pkg")
        package_file.write_bytes(self.package)
        result = h.main(["stage-image", str(self.path), str(package_file)])
        self.assertEqual(result["payload_sha256"], hashlib.sha256(self.package[64:]).hexdigest())
        expected = self.image.copy()
        expected[h.MANIFEST:h.MANIFEST + 64] = self.package[:64]
        expected[h.PAYLOAD:h.PAYLOAD + h.APP_SIZE] = self.package[64:]
        self.assertEqual(self.path.read_bytes(), expected)

    def test_interrupted_before_marker_remains_invalid_and_can_be_retried(self):
        self.image[h.MANIFEST:h.MANIFEST + 64] = self.package[:64]
        self.path.write_bytes(self.image)
        with h.locked_fixture(self.path) as e:
            write = e.write
            def interrupted(at, data):
                if at == h.MANIFEST and data == h.MAGIC[:2]:
                    raise OSError("simulated power loss")
                write(at, data)
            with patch.object(e, "write", side_effect=interrupted), self.assertRaises(OSError):
                h.stage(e, self.package)
            self.assertEqual(e.read(h.MANIFEST, 2), bytes(2))
            self.assertEqual(e.read(0, h.MANIFEST), self.image[:h.MANIFEST])
            h.stage(e, self.package)
            self.assertEqual(e.read(h.MANIFEST, 64), self.package[:64])

    def test_timeout_and_block_protection(self):
        with h.locked_fixture(self.path) as e:
            e.regs.status |= 4
            with self.assertRaisesRegex(RuntimeError, "block protection"):
                h.stage(e, self.package)
            e.timeout = .001
            e.regs.status = 1
            with self.assertRaises(TimeoutError):
                h.stage(e, self.package)
        self.assertEqual(self.path.read_bytes(), self.image)

    def test_wrong_address_encoding_cannot_invalidate(self):
        with h.locked_fixture(self.path) as e:
            read = e.read
            with patch.object(e, "read", side_effect=lambda at, n: read(at & 0x1ff, n)):
                with self.assertRaisesRegex(RuntimeError, "witness mismatch"):
                    h.stage(e, self.package)
        # A single folded high word-address line aliases two locations even with both anchors present.
        self.image[h.WITNESS_AT ^ 0x1000:(h.WITNESS_AT ^ 0x1000) + 16] = h.WITNESS
        self.path.write_bytes(self.image)
        with h.locked_fixture(self.path) as e:
            with self.assertRaisesRegex(RuntimeError, "word address bit"):
                h.stage(e, self.package)
        self.assertEqual(self.path.read_bytes(), self.image)

    def test_word_readback_and_factory_hash_failure(self):
        with h.locked_fixture(self.path) as e:
            e.autoload_sha256 = "00" * 32
            with self.assertRaisesRegex(RuntimeError, "signed enrollment"):
                h.stage(e, self.package)
            e.autoload_sha256 = None
            regs = e.regs
            write = regs.write32
            def discard(reg, value):
                if reg == h.CONTROL and value >> 16 == h.WRITE:
                    return
                write(reg, value)
            with patch.object(regs, "write32", side_effect=discard), self.assertRaisesRegex(RuntimeError, "verification"):
                h.stage(e, self.package)
        self.assertEqual(self.path.read_bytes(), self.image)

    def test_malformed_packages_and_shapes(self):
        for i in (0, 8, 10, 16, 20, 24):
            bad = bytearray(self.package)
            bad[i] ^= 1
            with self.subTest(offset=i), self.assertRaises(ValueError):
                h.parse_package(bad)
        with self.assertRaises(ValueError):
            h.parse_package(self.package[:-1])
        with h.locked_fixture(self.path) as e:
            for at in (0, 0x101, 0x3000, 0x4000):
                with self.subTest(at=at), self.assertRaises(ValueError):
                    e.write(at, b"hi")

    def test_default_factory_identity_rejected_before_any_files_or_pci_mutation(self):
        with self.assertRaisesRegex(RuntimeError, "unprovisioned"):
            h.load_qualification("08164896000012d8")

    def test_missing_gpgv_fails_clearly_before_approval(self):
        with patch.object(h, "GPGV", str(self.path.parent / "absent-gpgv")):
            with self.assertRaisesRegex(RuntimeError, "install.*gpgv"):
                h.verify_qualification(self.path, self.path, b"{}")


@unittest.skipUnless(hasattr(os, "pread"), "Linux PCI sysfs access requires positional IO")
class SysfsGuards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.up = self.root / "rootport" / "0000:02:00.0"
        self.up.mkdir(parents=True)
        self.devices = self.root / "devices"
        self.devices.mkdir()
        self.blocks = self.root / "blocks"
        self.blocks.mkdir()
        self.ports = {}
        self.add_config(self.up, 0)
        for idx, port in enumerate((1, 4, 5, 6, 7)):
            node = self.up / f"0000:03:0{idx}.0"
            node.mkdir()
            self.add_config(node, port)
            self.ports[port] = node

    def add_config(self, node, port):
        raw = bytearray(4096)
        struct.pack_into("<I", raw, 0, 0xc00812d8)
        raw[0x34], raw[0x70], raw[0x0e] = 0x70, 0x10, 1
        struct.pack_into("<H", raw, 0x72, 0x160 if port else 0x50)
        struct.pack_into("<I", raw, 0x7c, (port << 24) | (1 << 20))
        struct.pack_into("<I", raw, 0x84, 0x42)
        struct.pack_into("<H", raw, 0x88, 0x400)
        raw[0xa4], raw[0x1a0] = 0x0d, 3
        raw[0xa8:0xac] = bytes.fromhex("d81208c0")
        raw[0x1a4:0x1ac] = bytes.fromhex("d812000096481608")
        (node / "config").write_bytes(raw)
        (self.devices / node.name).symlink_to(node, target_is_directory=True)

    def check(self):
        h.check_empty(self.up, self.devices, self.blocks)

    def test_empty_and_identifier_and_link_or_presence(self):
        self.check()
        with (self.up / "config").open("rb") as f:
            self.assertEqual(h.identity(f.fileno())["dsn"], "08164896000012d8")
        cfg = self.ports[1] / "config"
        original = cfg.read_bytes()
        for offset, value in ((0x8a, 0x40), (0x83, 0x20), (0x89, 0)):
            raw = bytearray(original)
            raw[offset] = value
            cfg.write_bytes(raw)
            with self.subTest(offset=offset), self.assertRaises(RuntimeError):
                self.check()

    def test_upstream_symlink_matches_its_resolved_children(self):
        h.check_empty(self.devices / self.up.name, self.devices, self.blocks)

    def test_gone_slot_or_unbound_endpoint(self):
        child = self.ports[1] / "0000:04:00.0"
        child.mkdir()
        (self.devices / child.name).symlink_to(child, target_is_directory=True)
        with self.assertRaisesRegex(RuntimeError, "present"):
            self.check()
        (self.devices / child.name).unlink()
        (self.devices / self.ports[7].name).unlink()
        with self.assertRaisesRegex(RuntimeError, "topology"):
            self.check()

    @unittest.skipUnless(shutil.which("gpg") and shutil.which("gpgv"), "GnuPG test signing tools unavailable")
    def test_profile_signature_and_external_evidence(self):
        root = self.root / "factory"
        (root / "units").mkdir(parents=True)
        (root / "evidence").mkdir()
        keys = self.root / "test-gnupg"
        keys.mkdir(mode=0o700)
        gpg = [shutil.which("gpg"), "--no-options", "--homedir", str(keys), "--batch", "--yes",
               "--pinentry-mode", "loopback", "--passphrase", ""]
        agent = shutil.which("gpg-agent")
        if agent:
            gpg += ["--agent-program", agent]
        def new_key(uid):
            subprocess.run([*gpg, "--quick-generate-key", uid, "ed25519", "sign", "1d"],
                           check=True, capture_output=True)
        def sign(uid, *options):
            subprocess.run([*gpg, "--local-user", uid, *options, "--output", str(profile.with_suffix(".sig")),
                            "--detach-sign", str(profile)], check=True, capture_output=True)
        factory, outsider = "temporary-factory@example.invalid", "temporary-other@example.invalid"
        dsn = "0102030405060708"
        evidence = b"unit-test capture fixture"
        digest = hashlib.sha256(evidence).hexdigest()
        capture = root / "evidence" / digest
        capture.write_bytes(evidence)
        record = {"mapping": h.PROFILE_ID, "identity": {"dsn": dsn, "revision": 1, "subsystem": "abcd4321"},
                  "lot": "test", "autoload_sha256": "ab" * 32, "bootloader_sha256": "cd" * 32,
                  "evidence_sha256": digest}
        profile = root / "units" / f"{dsn}.json"
        profile.write_text(json.dumps(record))
        new_key(factory)
        new_key(outsider)
        keyring = root / "field-qualification.gpg"
        keyring.write_bytes(subprocess.check_output([*gpg, "--export", factory]))
        (keys / "trustedkeys.gpg").write_bytes(subprocess.check_output([*gpg, "--export", outsider]))
        sign(factory)
        # A user-owned fixture cannot be the real root-owned enrollment directory.
        with self.assertRaises(RuntimeError):
            h.protected_file(profile)
        with (patch.object(h, "protected_file", side_effect=lambda path: path),
              patch.object(h, "GPGV", shutil.which("gpgv")),
              patch.dict(os.environ, GNUPGHOME=str(keys))):
            self.assertEqual(h.load_qualification(dsn, root=root), record)
            record["identity"]["subsystem"] = "c00812d8"
            profile.write_text(json.dumps(record))
            sign(factory)
            with self.assertRaisesRegex(RuntimeError, "identity"):
                h.load_qualification(dsn, root=root)
            record["identity_scheme"] = "unit-dsn-v1"
            profile.write_text(json.dumps(record))
            # Attaching the scheme without a new signature must also fail.
            with self.assertRaisesRegex(RuntimeError, "OpenPGP signature"):
                h.load_qualification(dsn, root=root)
            sign(factory)
            self.assertEqual(h.load_qualification(dsn, root=root), record)
            capture.write_bytes(evidence + b"x")
            with self.assertRaisesRegex(RuntimeError, "capture digest"):
                h.load_qualification(dsn, root=root)
            profile.write_bytes(profile.read_bytes() + b" ")
            with self.assertRaisesRegex(RuntimeError, "OpenPGP signature"):
                h.load_qualification(dsn, root=root)
            capture.write_bytes(evidence)
            sign(outsider)
            with self.assertRaisesRegex(RuntimeError, "OpenPGP signature"):
                h.load_qualification(dsn, root=root)
            sign(factory, "--textmode")
            with self.assertRaisesRegex(RuntimeError, "OpenPGP signature"):
                h.load_qualification(dsn, root=root)


if __name__ == "__main__":
    unittest.main()
