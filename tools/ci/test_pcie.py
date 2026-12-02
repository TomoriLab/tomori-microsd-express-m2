"""Inject faults into disposable R9 boards using the same checker as CI."""
import copy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from check_pcie import BOARD, PAIRS, check


class PcieRouting(unittest.TestCase):
    def setUp(self):
        self.design = ET.parse(BOARD)
        self.board = self.design.find(".//board")

    def signal(self, name):
        return self.board.find(f"signals/signal[@name='{name}']")

    def rejected(self, reason):
        with tempfile.TemporaryDirectory() as folder:
            board = Path(folder) / "modified.brd"
            self.design.write(board, encoding="utf-8")
            result = subprocess.run([sys.executable, Path(__file__).with_name("check_pcie.py"), board],
                                    text=True, capture_output=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)

    def test_real_r9_routes(self):
        measured = check(BOARD)
        self.assertEqual(len(measured), len(PAIRS))
        for name in ("CARD_TX", "P0_TX", "SW_TX0"):
            p, n = measured[name]
            self.assertLess(abs(p[0] - n[0]), .001)

    def test_open_inside_trace_with_unchanged_contactrefs(self):
        signal = self.signal("UP_HOST_TX_P")
        signal.remove(signal.findall("wire")[2])
        self.rejected("UP_HOST_TX_P: disconnected")

    def test_missing_through_via(self):
        signal = self.signal("P0_TX_P")
        signal.remove(signal.find("via"))
        self.rejected("P0_TX_P: disconnected")

    def test_asymmetric_layer_change_without_open_or_length_change(self):
        for w in self.signal("P0_TX_P").findall("wire[@layer='2']"):
            w.set("layer", "3")
        self.rejected("P0_TX: asymmetric layer sequence")

    def test_planar_skew(self):
        signal = self.signal("UP_HOST_TX_P")
        a = signal.findall("wire")[2]
        b = copy.deepcopy(a)
        for coord, midpoint in (("x", "8.70"), ("y", "3.65")):
            a.set(coord+"2", midpoint)
            b.set(coord+"1", midpoint)
        signal.append(b)
        self.rejected("mm planar skew exceeds")

    def test_socket_polarity_assignment(self):
        self.signal("CARD_TX_P").find("contactref[@element='J2']").set("pad","14")
        self.rejected("CARD_TX_P: connector, switch, capacitor or ESD pad assignment")

    def test_displaced_esd_land(self):
        self.board.find("elements/element[@name='D1']").set("x","20")
        self.rejected("CARD_TX_P: disconnected")

    def test_shunt_ground_removed(self):
        ground = self.signal("GND")
        ground.remove(ground.find("contactref[@element='D1']"))
        self.rejected("D1.1: differential ESD shunt lost its ground contact")

    def test_ac_coupling_value(self):
        self.board.find("elements/element[@name='C32']").set("value","220p")
        self.rejected("C32: R9 series AC coupling")


if __name__ == "__main__":
    unittest.main()
