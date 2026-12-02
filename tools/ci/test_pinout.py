from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from check_pinout import check_clkreq_isolation, check_straps


BOARD = Path(__file__).resolve().parents[2] / "hardware/A7/Tomori-A7-R9.brd"


class SwitchPins(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.board = ET.parse(BOARD)
        self.signals = self.board.find(".//board/signals")
        self.elements = self.board.find(".//board/elements")
        self.path = Path(temp.name) / "board.brd"

    def save(self):
        self.board.write(self.path)
        return self.path

    def test_reset_and_test_pins(self):
        with self.assertRaisesRegex(ValueError, r"E1.*E2.*H10.*J9"):
            check_straps(BOARD)
        parts = []
        for ball in ("E1", "E2", "H10", "J9"):
            ref = "R_" + ball
            parts.append(ET.SubElement(self.elements, "element", name=ref, value="330R"))
            net = ET.SubElement(self.signals, "signal", name="STRAP_" + ball)
            ET.SubElement(net, "contactref", element="SWITCH_IF", pad=ball)
            ET.SubElement(net, "contactref", element=ref, pad="1")
            ET.SubElement(self.signals.find("signal[@name='GND']"), "contactref", element=ref, pad="2")
        check_straps(self.save())
        parts[-1].set("value", "330k")
        with self.assertRaisesRegex(ValueError, "J9"):
            check_straps(self.save())
        parts[-1].set("value", "330R")
        parts[-1].set("populate", "no")
        with self.assertRaisesRegex(ValueError, "J9"):
            check_straps(self.save())

    def test_connector_to_switch_domain(self):
        with self.assertRaisesRegex(ValueError, "directly"):
            check_clkreq_isolation(BOARD)
        host_net = self.signals.find("signal[@name='UP_CLKREQ_L']")
        pin = host_net.find("contactref[@element='SWITCH_IF']")
        host_net.remove(pin)
        switch_net = ET.SubElement(self.signals, "signal", name="CLKREQ_1V8")
        switch_net.append(pin)
        with self.assertRaisesRegex(ValueError, "dangling"):
            check_clkreq_isolation(self.save())
        ET.SubElement(switch_net, "contactref", element="U_XLAT", pad="3")
        ET.SubElement(host_net, "contactref", element="U_XLAT", pad="6")
        with self.assertRaisesRegex(ValueError, "Q46"):
            check_clkreq_isolation(self.save())

    def test_r11_bidirectional_translator_and_pullup(self):
        board = BOARD.with_name("Tomori-A7-R11.brd")
        check_clkreq_isolation(board)
        for name, pad, destination, message in (
            ("Q46", "1", "V3V3", "Q46"), ("Q46", "3", "SW_1V8_AON", "dangling|Q46"),
            ("R84", "2", "V3V3", "R84"),
        ):
            with self.subTest(pin=name + "." + pad):
                self.board = ET.parse(board)
                signals = self.board.findall(".//board/signals/signal")
                pin = f"contactref[@element='{name}'][@pad='{pad}']"
                source = next(s for s in signals if s.find(pin) is not None)
                contact = source.find(pin)
                source.remove(contact)
                next(s for s in signals if s.get("name") == destination).append(contact)
                with self.assertRaisesRegex(ValueError, message):
                    check_clkreq_isolation(self.save())
