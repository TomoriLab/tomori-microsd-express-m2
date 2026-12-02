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
        self.assertEqual(len(set(DESIGN) | set(ACCEPTANCE) | set(BENCH)), 49)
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
                   "operator": "test", "instrumentation": "scope", "as_tested_flash_sha256": "a" * 64,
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
