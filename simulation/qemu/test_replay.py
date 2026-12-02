"""Check which guest observations authorize a replacement on the virtual PCIe slot."""

from pathlib import Path
import unittest

from replay import host_off_evidence


class HostRemoval(unittest.TestCase):
    def setUp(self):
        lines = Path(__file__).with_name("linux-hotplug.txt").read_text(encoding="utf-8").splitlines()
        start, end = lines.index("A7-REMOVE B"), lines.index("A7-INSERT A")
        self.phases = [line for line in lines[start:end] if line.startswith("SLOT phase=")]

    def test_slot_off_after_namespace_disappears(self):
        self.assertEqual(host_off_evidence(self.phases)["sysfs_power"], 0)

    def test_namespace_disappearance_alone_cannot_complete_removal(self):
        for lines in (self.phases[:1], self.phases[::-1]):
            with self.assertRaisesRegex(RuntimeError, "ordered"):
                host_off_evidence(lines)

    def test_both_observations_must_refer_to_the_same_powered_off_slot(self):
        for change in ("ctl=0x0000", "sysfs_power=1", "bridge=other"):
            field = change.split("=")[0] + "="
            altered = " ".join(change if item.startswith(field) else item for item in self.phases[1].split())
            with self.assertRaisesRegex(RuntimeError, "confirmed power-off"):
                host_off_evidence([self.phases[0], altered])
