"""Exercise R9 mechanical regressions on disposable copies of its actual CAD XML."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from check_mechanical import check, check_outline


BOARD = Path(__file__).resolve().parents[2] / "hardware/A7/Tomori-A7-R9.brd"


class MechanicalChecks(unittest.TestCase):
    def reject_change(self, expression, changes, diagnostic):
        document = ET.parse(BOARD)
        feature = document.find(expression)
        self.assertIsNotNone(feature)
        feature.attrib.update(changes)
        with tempfile.TemporaryDirectory() as folder:
            changed = Path(folder) / BOARD.name
            document.write(changed)
            with self.assertRaisesRegex(ValueError, diagnostic):
                check(changed)

    def test_current_r9_geometry(self):
        report = io.StringIO()
        with redirect_stdout(report):
            check(BOARD)
        self.assertIn("67 contacts and front interfaces verified", report.getvalue())

    def test_native_mount_mask_and_matched_two_sided_edits(self):
        native = BOARD.with_name("Tomori-A7-R10.brd")
        for source in (BOARD, native):
            board = ET.parse(source).find(".//board")
            check_outline(board)
            for layer in ("29", "30"):
                polygon = board.find(f"plain/polygon[@layer='{layer}']")
                vertex = polygon.findall("vertex")[7]
                vertex.set("x", str(float(vertex.get("x")) + .001))
            with self.subTest(source=source.name), self.assertRaisesRegex(ValueError, "mask contour differs"):
                check_outline(board)

    def test_mask_stroke_fill_and_curvature(self):
        for tag, attr in (("polygon", {"width": "0.11"}), ("polygon", {"pour": "hatch"}),
                          ("vertex", {"curve": "1"})):
            feature = ".//board/plain/polygon[@layer='29']" + ("/vertex" if tag == "vertex" else "")
            with self.subTest(attr=attr):
                self.reject_change(feature, attr, "mask stroke, fill or curve")

    def test_rejects_inverted_m_key_and_displaced_mount(self):
        for x in ("4.275", "12.75"):
            with self.subTest(x=x):
                self.reject_change(f".//board/plain/wire[@x1='{x}'][@curve='-180']",
                                   {"curve": "180"}, "outline, M-key cut or mounting notch")

    def test_rejects_finger_pitch_face_and_paste_changes(self):
        for changes in ({"x": "19.9"}, {"layer": "1"}, {"cream": "yes"}, {"stop": "no"}):
            with self.subTest(changes=changes):
                self.reject_change(".//package[@name='MKEY']/smd[@name='2']",
                                   changes, "J1 finger 2")
        self.reject_change(".//board/elements/element[@name='J1']", {"y": ".25"}, "board datum")

    def test_mount_keepout_and_matching_mask_apertures(self):
        self.reject_change(".//board/plain/rectangle[@layer='39']", {"x1": "10"},
                           "mounting-screw placement keepout")
        self.reject_change(".//board/elements/element[@name='D11']", {"x": "11"},
                           "placement origin enters")
        self.reject_change(".//board/plain/polygon[@layer='30']/vertex[@x='10.77078']",
                           {"x": "10.6"}, "mask apertures do not align")

    def test_mirrored_front_interfaces_and_rotated_socket(self):
        for ref in ("J2", "SW1", "D11"):
            with self.subTest(part=ref):
                self.reject_change(f".//board/elements/element[@name='{ref}']", {"rot": "MR0"},
                                   "must be populated on the front")
        self.reject_change(".//board/elements/element[@name='J2']", {"rot": "R90"},
                           "side-entry position")

    def test_socket_keepout_checks_via_perimeter_even_when_drill_centre_is_outside(self):
        self.reject_change(".//board/signals/signal/via", {"x": "2.45", "y": "62.90"},
                           "touches the J2 socket via keepout")
        self.reject_change(".//package[@name='SDX']/rectangle[@layer='43']", {"x2": "1"},
                           "via restrictions changed")


if __name__ == "__main__":
    unittest.main()
