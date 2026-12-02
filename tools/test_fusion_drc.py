"""Offline regression of the DRC runner against the actual saved R7 and R9 records."""
import contextlib
import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fusion_drc


BOARDS = Path(__file__).resolve().parents[1]/"hardware"/"A7"


class OfflineFusion:
    """Execute the generated script using only the API surface it may access."""
    def __init__(self, board, records):
        self.contents = board.read_bytes()
        self.report = records
        issues = [s for s in records.decode().splitlines()[1:] if not s.startswith("AIR\t")]
        self.after = None
        self.calls = []
        self.doc = SimpleNamespace(creationId="test-instance")
        self.board = SimpleNamespace(checked=False, errors=SimpleNamespace(count=len(issues)))
        self.board.exportManager = SimpleNamespace(createEagleBrdExportOptions=Path, execute=self.export)
        self.app = SimpleNamespace(activeDocument=self.doc, activeProduct=self.board, version="test",
                                   executeTextCommand=self.command)

    def export(self, path):
        path.write_bytes(self.after if self.after is not None and self.calls else self.contents)
        return True

    def command(self, command):
        self.calls.append(command)
        if command == "Electron.run RATSNEST;":
            return
        if command == "Electron.run DRC;":
            self.board.checked = True
            return
        match = re.fullmatch(r"Electron.run RUN '([^']+)';", command)
        if match is None:
            raise AssertionError(f"Unexpected interactive/document operation: {command}")
        ulp = Path(match[1]).read_text(encoding="utf-8")
        path = re.search(r'output\("([^"]+)", "wt"\)', ulp)[1]
        Path(path).write_bytes(self.report)

    def execute(self, script):
        core = SimpleNamespace(Application=SimpleNamespace(get=lambda: self.app))
        electron = SimpleNamespace(Board=SimpleNamespace(cast=lambda product: product))
        adsk = SimpleNamespace(core=core, electron=electron)
        namespace = {}
        with patch.dict(sys.modules, {"adsk": adsk, "adsk.core": core, "adsk.electron": electron}):
            exec(script, namespace)
            with contextlib.redirect_stdout(io.StringIO()) as output:
                namespace["run"]("")
        return json.loads(output.getvalue())


class DrcTests(unittest.TestCase):
    def native(self, rev):
        board = BOARDS/f"Tomori-A7-{rev}.brd"
        saved = board.with_suffix(".drc.tsv").read_bytes()
        native, marker, metadata = saved.partition(b"# verification\t")
        if marker:
            self.assertEqual(hashlib.sha256(native).hexdigest(), json.loads(metadata)["native_report_sha256"])
        return board, native

    def check_exit(self, fake, board, output):
        with patch.object(fusion_drc, "connect", return_value=fake.execute):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return fusion_drc.main([str(board), str(output)])

    def test_native_r7_fails_and_r9_passes_with_bound_report(self):
        for rev, expected, count, air in [("R7",1,112,2),("R9",0,0,0)]:
            board,records=self.native(rev)
            fake = OfflineFusion(board,records)
            # Formatting-only XML differences must not prevent a valid match.
            fake.contents = fake.contents.replace(b'  <drawing>', b'\n<drawing>')
            with self.subTest(rev=rev), tempfile.TemporaryDirectory() as temp:
                output=Path(temp)/"result.tsv"
                self.assertEqual(self.check_exit(fake,board,output),expected)
                native,binding=output.read_bytes().rsplit(b"# verification\t",1)
                self.assertEqual(native,records)
                evidence=json.loads(binding)
                self.assertEqual((evidence["records"],evidence["airwires"]),(count,air))
                self.assertEqual(evidence["board_sha256"],hashlib.sha256(board.read_bytes()).hexdigest())
                self.assertEqual(evidence["native_report_sha256"],hashlib.sha256(records).hexdigest())
                self.assertEqual(len(fake.calls),3)

    def test_unrouted_without_error_markers_still_fails(self):
        board,_=self.native("R9")
        fake=OfflineFusion(board,b"checked 1\nAIR\tGND\t0\t1\t2\t3\n")
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(self.check_exit(fake,board,Path(temp)/"result.tsv"),1)

    def test_any_warning_or_approved_error_still_fails(self):
        for kind,state in [(1,0),(2,1)]:
            result = fusion_drc.parse_report(
                f"checked 1\n{kind}\t23\t{state}\t1\t1\t2\tlabel\tsignature\n".encode(), 1)
            self.assertFalse(result["passed"])

    def test_changed_geometry_does_not_replace_evidence(self):
        board,records=self.native("R9")
        for after in (False,True):
            fake=OfflineFusion(board,records)
            # Even an unrelated drawing with the same displayed name must fail.
            changed=fake.contents.replace(b'value="0.12mm"',b'value="0.10mm"',1)
            self.assertNotEqual(changed,fake.contents)
            if after:
                fake.after=changed
            else:
                fake.contents=changed
            with self.subTest(after=after), tempfile.TemporaryDirectory() as temp:
                out=Path(temp)/"result.tsv"
                out.write_bytes(b"prior report")
                self.assertEqual(self.check_exit(fake,board,out),2)
                self.assertEqual(out.read_bytes(),b"prior report")
                self.assertEqual(len(fake.calls),3 if after else 0)

    def test_flipped_active_document_refuses_to_check(self):
        board,records=self.native("R9")
        fake=OfflineFusion(board,records)
        original_execute=fake.execute
        def switch_after_probe(script):
            response=original_execute(script)
            fake.doc.creationId="other-document"
            return response
        fake.execute=switch_after_probe
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(self.check_exit(fake,board,Path(temp)/"result.tsv"),2)
            self.assertEqual(fake.calls,[])

    def test_reject_truncated_report_even_if_count_is_zero(self):
        for report,count in [(b"checked 0\n",0),(b"checked 1\nAIR\tGND\n",0),(b"checked 1\n",1)]:
            with self.assertRaises((RuntimeError,ValueError)):
                fusion_drc.parse_report(report,count)


if __name__ == "__main__":
    unittest.main()
