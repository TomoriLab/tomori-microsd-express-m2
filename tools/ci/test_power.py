"""Exercise power-rule failures on disposable copies of the real R9 board."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from check_power import check, check_led_inhibit, check_phy_reference

BOARD = Path(__file__).resolve().parents[2] / "hardware/A7/Tomori-A7-R9.brd"


class PowerDesign(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tree = ET.parse(BOARD)
        self.signals = self.tree.find(".//board/signals")
        self.parts = self.tree.find(".//board/elements")
        self.path = Path(temp.name) / "R9.brd"

    def save(self):
        self.tree.write(self.path, encoding="utf-8")
        return self.path

    def move(self, ref, pad, destination):
        for net in self.signals:
            pin = net.find(f"contactref[@element='{ref}'][@pad='{pad}']")
            if pin is not None:
                net.remove(pin)
                self.signals.find(f"signal[@name='{destination}']").append(pin)
                return
        self.fail(f"fixture has no {ref}.{pad}")

    def test_committed_power_configuration(self):
        report = check(BOARD)
        self.assertAlmostEqual(report["nominal_core_v"], 0.960)
        self.assertAlmostEqual(report["nominal_efuse_limit_a"], 3.334)
        self.assertEqual(report["core_contacts"], 13)
        self.assertEqual(report["switch_ground_contacts"], 26)

    def test_r11_must_be_able_to_extinguish_the_physical_led(self):
        board = BOARD.with_name("Tomori-A7-R11.brd")
        check_led_inhibit(board)
        self.tree = ET.parse(board)
        self.signals = self.tree.find(".//board/signals")
        self.move("Q45", "1", "GND")
        with self.assertRaisesRegex(ValueError, "Q45.1"):
            check_led_inhibit(self.save())

        self.tree = ET.parse(board)
        anode = self.tree.find(".//signal[@name='SAFE_LED_A']")
        for wire in anode.findall("wire"):
            anode.remove(wire)
        with self.assertRaisesRegex(ValueError, "physical copper"):
            check_led_inhibit(self.save())

    def test_r11_discharge_resistor_requires_the_power_rated_part(self):
        self.tree = ET.parse(BOARD.with_name("Tomori-A7-R11.brd"))
        resistor = self.tree.find(".//elements/element[@name='R85']")
        resistor.set("value", "4.12R 1% 0.1W")
        with self.assertRaisesRegex(ValueError, "2 W PCAN1206"):
            check(self.save())

    def test_unprotected_core_and_wrong_ball_assignments(self):
        for ref, pad, destination, error in [
            ("U46", "2", "M2_3V3", "unexpected connection|U46.2"),
            ("SWITCH_IF", "D4", "GND", "SWITCH_IF.D4"),
            ("SWITCH_IF", "F11", "SW_1V8_AON", "SWITCH_IF.F11"),
            ("HPC_IF", "7", "GND", "HPC_IF.7"),
            ("U40", "10", "V3V3", "U40.10"),
            ("U40", "5", "ADC_CARD33", "U40.5"),
            ("U41", "3", "CTRL_SCL", "U41.3"),
            ("J2", "9", "SW_1V8_AON", "J2.9"),
        ]:
            with self.subTest(pin=f"{ref}.{pad}"):
                self.tree = ET.parse(BOARD)
                self.signals = self.tree.find(".//board/signals")
                self.move(ref, pad, destination)
                with self.assertRaisesRegex(ValueError, error):
                    check(self.save())

    def test_component_and_timing_values(self):
        for ref, value, message in [
            ("R53", "24k", "core set point"), ("R60", "330R", "R60"),
            ("C60", "330p", "C60"), ("R31", "0R", "R31"),
            ("R45", "4.7k", "ADC"), ("R15", "2.4k", "discharge comparator"),
            ("C21", "22n", "guard time constant"),
        ]:
            with self.subTest(part=ref):
                part = self.parts.find(f"element[@name='{ref}']")
                saved = part.attrib["value"]
                part.set("value", value)
                with self.assertRaisesRegex(ValueError, message):
                    check(self.save())
                part.set("value", saved)

    def test_reference_requires_dedicated_precision_resistor(self):
        # Remove any calibration net from the disposable fixture so this
        # regression remains meaningful after the production design is fixed.
        for signal in self.signals:
            pin = signal.find("contactref[@element='SWITCH_IF'][@pad='C6']")
            if pin is not None:
                signal.remove(pin)
        with self.assertRaisesRegex(ValueError, "SWITCH_IF.C6"):
            check_phy_reference(self.save())
        resistor = deepcopy(self.parts.find("element[@name='R31']"))
        resistor.set("name", "R_PHY_TEST")
        self.parts.append(resistor)
        signal = ET.SubElement(self.signals, "signal", name="RESREF_TEST")
        ET.SubElement(signal, "contactref", element="SWITCH_IF", pad="C6")
        ET.SubElement(signal, "contactref", element="R_PHY_TEST", pad="2")
        ET.SubElement(self.signals.find("signal[@name='GND']"), "contactref", element="R_PHY_TEST", pad="1")
        for value, message in [("200k 1% 100ppm/K", "200 ohm"), ("200m 1% 100ppm/K", "200 ohm"),
                               ("200R", "documented tolerance"), ("200R 2% 100ppm/K", "documented tolerance"),
                               ("200R 1% 200ppm/K", "TCR")]:
            with self.subTest(value=value):
                resistor.set("value", value)
                with self.assertRaisesRegex(ValueError, message):
                    check_phy_reference(self.save())
        resistor.set("value", "200R 1% 100ppm/K")
        self.assertEqual(check_phy_reference(self.save())["part"], "R_PHY_TEST")
        resistor.set("populate", "no")
        with self.assertRaisesRegex(ValueError, "populated"):
            check_phy_reference(self.save())


if __name__ == "__main__":
    unittest.main()
