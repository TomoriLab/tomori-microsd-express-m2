"""Verify that coverage cannot improve by dropping requirements or using another board's evidence."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from hardware_coverage import (
    ACCEPTANCE, BENCH, DESIGN, checked_acceptance, check_case_trace, check_phase_sweep, counters, drawing_fingerprint,
    native_verdict, parse_report, reviewed_measurements, sha,
)


class HardwareCoverage(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.board = self.folder / "board.brd"
        self.board.write_bytes(b"<eagle><drawing><board/></drawing></eagle>")
        self.receipt = self.folder / "results.json"

    def write(self, value):
        self.receipt.write_text(json.dumps(value), encoding="utf-8")
        return sha(self.receipt)

    def test_fixed_catalog_includes_every_host_and_unmeasured_item(self):
        self.assertEqual(len(set(DESIGN) | set(ACCEPTANCE) | set(BENCH)), 50)
        self.assertIn("cad.service-port", DESIGN)
        self.assertEqual(len(BENCH), 18)
        for host in ("linux", "macos", "windows"):
            self.assertIn(f"bench.swap.orico-aagm2-u4.{host}", BENCH)
            self.assertIn(f"bench.swap.internal-m2.{host}", BENCH)
        self.assertEqual(counters([{"result": result} for result in ("PASS", "FAIL", "UNVERIFIED")]),
                         dict(declared=3, executed=2, passed=1, failed=1, unverified=1,
                              executed_percent=66.67, passed_percent=33.33))

    def test_stale_acceptance_is_rejected_before_processing(self):
        self.write({"board": self.board.name, "board_sha256": "0" * 64})
        with self.assertRaisesRegex(ValueError, "selected board"):
            checked_acceptance(self.receipt, self.board)

    def test_cosimulation_result_requires_actual_event(self):
        path = self.folder / "trace.csv"
        path.write_text("time_ms,event,detail\n0,start,\n2,host_slot_off,\n3,end,\n", encoding="utf-8")
        case = dict(host_off_ms=2., mcu_off_received_ms=None, safe_led_ms=None,
                    rail_witness_ms=None, unsafe_rises=0)
        check_case_trace(path, case)
        with self.assertRaisesRegex(ValueError, "safe_led_rise disagrees"):
            check_case_trace(path, {**case, "safe_led_ms": 2.5})
        with self.assertRaisesRegex(ValueError, "unsafe rising edges"):
            check_case_trace(path, {**case, "unsafe_rises": 1})

    def test_reparse_native_drc_and_check_its_binding(self):
        raw = b"checked 1\nAIR\tGND\t0\t0\t1\t1"
        verification = dict(board_sha256=sha(self.board), native_xml_sha256=drawing_fingerprint(self.board.read_bytes()),
                            native_report_sha256=hashlib.sha256(raw).hexdigest(), document_id="test",
                            fusion_version="test", **parse_report(raw, 0))
        def save():
            self.receipt.write_bytes(raw + b"\n# verification\t" + json.dumps(verification).encode() + b"\n")
        save()
        self.assertEqual(native_verdict(self.receipt, self.board)[0], "FAIL")
        verification["passed"] = True
        save()
        with self.assertRaisesRegex(ValueError, "differs from the native records"):
            native_verdict(self.receipt, self.board)
        self.board.write_bytes(b"<eagle><drawing><board><plain/></board></drawing></eagle>")
        with self.assertRaisesRegex(ValueError, "selected board"):
            native_verdict(self.receipt, self.board)

    def test_phase_sweep_cannot_invent_a_pass_by_changing_the_count(self):
        case = {"name": "ack_clean", "host_delay_ms": 64.25, "safe_led_ms": None, "unsafe_rises": 0}
        sweep = {"name": "ack_clean", "phases": 17, "offset_step_ms": 0.5, "base_host_delay_ms": 64.25,
                 "qualifying_offsets_ms": [], "qualified": 0, "unsafe_rises": 0}
        summary = {"cases": [case], "phase_sweep": [sweep]}
        check_phase_sweep(summary, ["ack_clean"])
        for offsets in ([], [0.5] * 17, [0.5 * i for i in range(17)]):
            sweep.update(qualified=17, qualifying_offsets_ms=offsets)
            with self.assertRaisesRegex(ValueError, "phase counts or offsets"):
                check_phase_sweep(summary, ["ack_clean"])

    def test_reviewed_physical_observation_needs_bound_raw_capture(self):
        path = self.folder / "scope.csv"
        path.write_bytes(b"time_s,voltage_v\n0,3.30\n")
        row = {"id": "bench.refclk", "result": "FAIL", "procedure": "Observe REFCLK injection",
               "conditions": "Unpowered slot", "observation": "Measured current exceeded limit",
               "acceptance_criteria": "Per the named test protocol", "artifacts": {path.name: sha(path)}}
        receipt = {"format": 1, "board_sha256": sha(self.board), "assembly_serial": "fixture",
                   "operator": "test", "instrumentation": "scope", "as_tested_flash_sha256": self.standalone_digest(),
                   "measurements": [row]}
        expected = self.write(receipt)
        observation = reviewed_measurements(self.receipt, expected, self.board)["bench.refclk"]
        self.assertEqual(observation["result"], "FAIL")
        self.assertEqual(observation["assembly_serial"], "fixture")
        with self.assertRaisesRegex(ValueError, "independently obtained"):
            reviewed_measurements(self.receipt, None, self.board)
        receipt["measurements"].append(row)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            reviewed_measurements(self.receipt, self.write(receipt), self.board)
        receipt["measurements"].pop()
        self.write(receipt)
        path.write_bytes(b"altered after qualification")
        with self.assertRaisesRegex(ValueError, "invalid evidence"):
            reviewed_measurements(self.receipt, expected, self.board)
        self.assertEqual(reviewed_measurements(None, None, self.board), {})

    @staticmethod
    def standalone_digest():
        from hardware_coverage import FIRMWARE, FLASH_END, read_region
        return hashlib.sha256(read_region(FIRMWARE, 0, FLASH_END)).hexdigest()

    def test_stale_flash_and_wrong_update_layout_do_not_qualify_behavior(self):
        from hardware_coverage import FIRMWARE, FLASH_END, read_region
        from tools.field_update.field_image import APP_BASE
        field_artifacts = FIRMWARE.parents[1] / "field-boot/dist"
        boot = read_region(field_artifacts / "boot.hex", 0, APP_BASE)
        app = read_region(field_artifacts / "app.hex", APP_BASE, FLASH_END)
        linked_digest = hashlib.sha256(boot + app).hexdigest()
        file = self.folder / "capture.txt"
        file.write_text("Instrument capture fixture")
        receipt = {"format": 1, "board_sha256": sha(self.board), "assembly_serial": "unit-17",
                   "operator": "test", "instrumentation": "scope",
                   "measurements": [{"id": key, "result": "PASS", "procedure": "Run test procedure",
                                     "conditions": "3.3 V", "observation": "Pass", "acceptance_criteria": "Protocol",
                                     "artifacts": {file.name: sha(file)}}
                                    for key in ("bench.startup", "bench.field-update", "bench.fit")]}
        for digest, startup, update in (("0" * 64, "UNVERIFIED", "UNVERIFIED"),
                                        (self.standalone_digest(), "PASS", "UNVERIFIED"),
                                        (linked_digest, "PASS", "PASS")):
            receipt["as_tested_flash_sha256"] = digest
            rows = reviewed_measurements(self.receipt, self.write(receipt), self.board)
            with self.subTest(digest=digest):
                self.assertEqual(rows["bench.startup"]["result"], startup)
                self.assertEqual(rows["bench.field-update"]["result"], update)
                self.assertEqual(rows["bench.fit"]["result"], "PASS")
                self.assertEqual(rows["bench.startup"]["as_tested_flash_sha256"], digest)
                self.assertEqual(rows["bench.startup"]["assembly_serial"], "unit-17")
