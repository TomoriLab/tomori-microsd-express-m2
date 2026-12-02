import unittest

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


if __name__ == "__main__":
    unittest.main()
