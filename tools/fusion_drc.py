"""Check the already-open Fusion 2D board through its enabled local MCP service.

No document is created, opened, saved, activated or closed. The full EAGLE XML
export must match the input on both sides of the native check. A Fusion
exporter that rewrites the drawing can cause a conservative mismatch. In
that case, export the active board as a new .brd and verify that exact export.
"""
import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def drawing_fingerprint(data):
    """Normalize only XML syntax and formatting between elements."""
    tree = ET.fromstring(data)
    if tree.tag != "eagle" or tree.find("drawing/board") is None:
        raise ValueError("Not an EAGLE board")
    for node in tree.iter():
        if len(node) and node.text is not None and not node.text.strip():
            node.text = None
        if node.tail is not None and not node.tail.strip():
            node.tail = None
    canonical = ET.canonicalize(ET.tostring(tree, encoding="unicode"))
    return sha256(canonical.encode("utf-8"))


def connect(port):
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    endpoint = f"http://127.0.0.1:{port}/mcp"
    next_id = 0

    def rpc(method, params=None, notify=False):
        nonlocal next_id
        next_id += 1
        request = {"jsonrpc": "2.0", "method": method}
        if not notify:
            request["id"] = next_id
        if params is not None:
            request["params"] = params
        message = urllib.request.Request(endpoint, json.dumps(request).encode(), headers)
        with urllib.request.urlopen(message, timeout=120) as response:
            session = response.getheader("Mcp-Session-Id")
            if session:
                headers["Mcp-Session-Id"] = session
            body = response.read().decode("utf-8")
            if notify:
                return
            if response.getheader("Content-Type", "").startswith("text/event-stream"):
                events = body.replace("\r\n", "\n").split("\n\n")
                replies = (json.loads("\n".join(line[5:].lstrip(" ") for line in event.splitlines()
                                                if line.startswith("data:")))
                           for event in events if any(line.startswith("data:") for line in event.splitlines()))
                reply = next((item for item in replies if item.get("id") == next_id), {})
            else:
                reply = json.loads(body)
            if reply.get("id") != next_id or "result" not in reply:
                raise RuntimeError(f"MCP returned no result for {method}: {reply.get('error', 'missing reply')}")
            return reply["result"]

    rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "Tomori PCB DRC", "version": "2"}})
    rpc("notifications/initialized", notify=True)

    def execute(script):
        result = rpc("tools/call", {"name": "fusion_mcp_execute", "arguments": {
            "featureType": "script", "object": {"script": script, "readOnly": False}}})
        text = result["content"][0]["text"]
        if result.get("isError"):
            raise RuntimeError(text)
        response = json.loads(text)
        if not response.get("success"):
            raise RuntimeError(response)
        return json.loads(response["message"].strip())

    return execute


def fusion_script(export_path, document_id=None, ulp=None):
    # The only on-disk geometry created by either script is a private export.
    # Repeat the identity check after each command; all calls share the current
    # native UI callback. An interrupted check produces no verified report.
    run_checks = ""
    if ulp is not None:
        run_checks = f"""
    for command in ('RATSNEST;', 'DRC;'):
        current()
        app.executeTextCommand('Electron.run ' + command)
    if not current().checked:
        raise RuntimeError('Fusion did not complete native DRC')
    app.executeTextCommand("Electron.run RUN '{ulp.as_posix()}';")
    if not current().checked:
        raise RuntimeError('The active board changed after DRC')
    evidence['records'] = current().errors.count
"""
    return f"""import adsk.core, adsk.electron, json
def run(_context: str):
    app = adsk.core.Application.get()
    doc = app.activeDocument
    if doc is None:
        raise RuntimeError('Open the intended 2D PCB in Fusion before verification')
    expected = {document_id!r} or doc.creationId
    def current():
        active = app.activeDocument
        board = adsk.electron.Board.cast(app.activeProduct)
        if not board or not active or active.creationId != expected:
            raise RuntimeError('The intended 2D PCB must remain active throughout verification')
        return board
    evidence = {{'document_id': expected, 'fusion_version': app.version}}
{run_checks}
    manager = current().exportManager
    opts = manager.createEagleBrdExportOptions({export_path.as_posix()!r})
    if not opts or not manager.execute(opts):
        raise RuntimeError('Could not export the active board to verify its contents')
    current()
    print(json.dumps(evidence))
"""


def parse_report(data, count):
    rows = data.decode("utf-8-sig").splitlines()
    if rows[:1] != ["checked 1"]:
        raise RuntimeError("The native report does not identify a checked board")
    types = Counter()
    airwires = 0
    for row in rows[1:]:
        fields = row.split("\t")
        if fields[0] == "AIR":
            if len(fields) != 6 or not fields[1]:
                raise ValueError("Invalid native airwire record")
            coordinates = fields[2:]
            airwires += 1
        else:
            if len(fields) != 8 or not fields[7]:
                raise ValueError("Invalid native DRC record")
            kind, _, _, _ = (int(v) for v in fields[:4])
            coordinates = fields[4:6]
            types[kind] += 1
        if not all(math.isfinite(float(v)) for v in coordinates):
            raise ValueError("Nonfinite coordinate in native report")
    if type(count) is not int or count != sum(types.values()):
        raise RuntimeError("Fusion and the exported error count disagree")
    return {"records": count, "by_type": dict(types), "airwires": airwires,
            "passed": count == 0 and airwires == 0}


def check_board(source, output, execute):
    source = source.resolve(strict=True)
    output = output.resolve()
    if source.suffix.lower() != ".brd" or output.suffix.lower() != ".tsv":
        raise ValueError("Expected a .brd input and a .tsv output")
    source_data = source.read_bytes()
    source_hash = sha256(source_data)
    fingerprint = drawing_fingerprint(source_data)
    with tempfile.TemporaryDirectory(prefix="tomori-drc-") as temp:
        folder = Path(temp)
        if any(c in folder.as_posix() for c in "'\";\n\r"):
            raise ValueError("Temporary path cannot be represented in a Fusion Electronics command")
        before, after = (folder/name for name in ("before.brd", "after.brd"))
        identity = execute(fusion_script(before))
        if not identity.get("document_id") or not identity.get("fusion_version"):
            raise RuntimeError("Fusion did not identify its active document and runtime version")
        if drawing_fingerprint(before.read_bytes()) != fingerprint:
            raise RuntimeError("Active Fusion export differs from the input XML. Check the selected "
                               "board. If the exporter rewrites it, export the intended board to a "
                               "new .brd and verify that exact file. DRC was not run.")
        report = folder/"native.tsv"
        ulp = folder/"read.ulp"
        template = Path(__file__).with_name("fusion_drc.ulp").read_text(encoding="utf-8")
        ulp.write_text(template.replace("REPORT_PATH", report.as_posix()), encoding="utf-8")
        result = execute(fusion_script(after, identity["document_id"], ulp))
        if (result.get("document_id") != identity["document_id"]
                or result.get("fusion_version") != identity["fusion_version"]
                or drawing_fingerprint(after.read_bytes()) != fingerprint
                or sha256(source.read_bytes()) != source_hash):
            raise RuntimeError("Design or document identity changed during verification")
        data = report.read_bytes()
        verdict = parse_report(data, result["records"])
        evidence = dict(board_sha256=source_hash, native_xml_sha256=fingerprint,
                        native_report_sha256=sha256(data), **identity, **verdict)
        # One atomic report binds checked results and provenance. A previous
        # report's embedded hash can always be checked against its source file.
        output.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
            staged = Path(stream.name)
        try:
            payload = data + (b"" if data.endswith(b"\n") else b"\n")
            staged.write_bytes(payload + b"# verification\t" + json.dumps(evidence, sort_keys=True).encode() + b"\n")
            os.replace(staged, output)
        finally:
            staged.unlink(missing_ok=True)
        return evidence


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--port", type=int, default=27182)
    args = parser.parse_args(argv)
    try:
        verdict = check_board(args.board, args.report, connect(args.port))
    except (OSError, ValueError, RuntimeError, KeyError, ET.ParseError) as error:
        print(f"DRC verification failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(verdict, indent=2))
    return 0 if verdict["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
