"""Exercise the recovery-port checks against changes to the actual R10 layout."""
import math
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from check_pcie import lands, xy
from check_service_port import BOARD, check, has_centerline_path


class RotatedLand(unittest.TestCase):
    def test_native_landing_on_discharge_resistor(self):
        board = ET.parse(BOARD.with_name("Tomori-A7-R11.brd")).find(".//board")
        signal = board.find("signals/signal[@name='FAST18_SINK']")
        pads = lands(board)
        self.assertTrue(has_centerline_path(signal, pads, "R85.2", "Q47.3"))
        wire = signal.find("wire")
        suffix = min(("1", "2"), key=lambda side: math.dist(xy(wire, side), pads["R85.2"].center))
        wire.set("x" + suffix, str(float(wire.get("x" + suffix)) + 0.001))
        self.assertFalse(has_centerline_path(signal, pads, "R85.2", "Q47.3"))


class RecoveryCopper(unittest.TestCase):
    def setUp(self):
        self.cad = ET.parse(BOARD)
        self.pcb = self.cad.find(".//board")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def reject(self, diagnostic):
        candidate = Path(self.temp.name) / "candidate.brd"
        self.cad.write(candidate, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, diagnostic):
            check(candidate)

    def test_unmodified_copper(self):
        check(BOARD)

    def test_broken_updi_layer_transition(self):
        signal = self.pcb.find("signals/signal[@name='SERVICE_UPDI']")
        signal.remove(signal.findall("via")[1])
        self.reject("SERVICE_UPDI: disconnected")

    def test_extra_io_on_updi(self):
        signal = self.pcb.find("signals/signal[@name='SERVICE_UPDI']")
        ET.SubElement(signal, "contactref", element="U40", pad="18")
        self.reject("SERVICE_UPDI: .*assignment changed")

    def test_sense_resistor_shorted(self):
        self.pcb.find("elements/element[@name='R79']").set("value", "0R")
        self.reject("VTREF needs")

    def test_sense_rail_input_disconnected(self):
        signal = self.pcb.find("signals/signal[@name='V3V3']")
        signal.remove(signal.find("wire[@x1='16.46'][@y1='76.46']"))
        self.reject("no continuous copper between R79.1 and U40.4")

    def test_missing_ground_copper(self):
        signal = self.pcb.find("signals/signal[@name='GND']")
        signal.remove(signal.find("wire[@x1='3.8'][@y1='78.6']"))
        self.reject("no continuous copper between JDBG.2 and J2.S00")

    def test_misplaced_pad_identification(self):
        label = next(text for text in self.pcb.findall("plain/text") if text.text == "UPDI")
        label.set("x", "0.34")
        self.reject("UPDI pad identification")


if __name__ == "__main__":
    unittest.main()
