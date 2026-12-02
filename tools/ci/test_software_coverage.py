import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import software_coverage as coverage
from software_coverage import ROOT, counts, lcov_files, test_lines


class ProductCoverage(unittest.TestCase):
    def test_repeated_units_merge_each_line_and_branch_once(self):
        name = "tools/tomorisdctl/src/main.rs"
        record = f"SF:{ROOT / name}\nDA:10,0\nBRDA:10,0,0,-\nBRDA:10,0,1,3\nend_of_record"
        other = f"SF:{ROOT / name}\nDA:10,3\nBRDA:10,0,0,2\nBRDA:10,0,1,0\nend_of_record"
        lines, branches = lcov_files("\n".join([record, other]), {name: ROOT / name})[name]
        self.assertEqual(counts(lines), {"covered": 1, "total": 1, "missing": []})
        self.assertEqual(counts(branches), {"covered": 2, "total": 2, "missing": []})

    def test_only_inline_tests_are_excluded(self):
        sample = "fn one() {}\n#[cfg(test)]\npub(crate) mod tests {\n    fn check() {}\n}\nfn two() {}"
        self.assertEqual(test_lines(sample), {2, 3, 4, 5})

    def test_unexecuted_outcomes_remain_visible(self):
        self.assertEqual(counts({(6, "0", "0"): False, (6, "0", "1"): True}),
                         {"covered": 1, "total": 2, "missing": [(6, "0", "0")]})

    def test_strict_host_gate_accepts_foreign_sources_but_rejects_unexpected_host_gaps(self):
        files = {"instrumented": {"lines": {"covered": 1, "total": 1},
                                  "branches": {"covered": 2, "total": 2}}}
        excluded = "tools/tomorisdctl/src/linux.rs"
        required = "tools/tomorisdctl/src/output.rs"
        avr = "work/A7-routing/rust/src/timing.rs"
        for gaps, expected_status in (([excluded, avr], 0), ([excluded, avr, required], 1)):
            with self.subTest(gaps=gaps), tempfile.TemporaryDirectory() as folder:
                report = Path(folder) / "summary.json"
                with (patch.object(coverage.platform, "system", return_value="Windows"),
                      patch.object(coverage, "rust_coverage", return_value=(files, dict.fromkeys(gaps, "no map"))),
                      patch.object(coverage, "python_coverage", return_value=files),
                      patch.object(coverage.sys, "argv", ["coverage", folder, "--enforce-target"]),
                      patch("sys.stdout", new_callable=io.StringIO)):
                    self.assertEqual(coverage.main(), expected_status)
                summary = json.loads(report.read_text())
                self.assertEqual(summary["at_target"], expected_status == 0)
                self.assertIsNot(summary["at_product_target"], True)
                self.assertEqual(summary["unexpected_unmapped_host_sources"], [required] if expected_status else [])


if __name__ == "__main__":
    unittest.main()
