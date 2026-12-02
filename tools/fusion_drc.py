"""Run Fusion Electronics DRC through the enabled local Fusion MCP service."""

import argparse
import hashlib
import json
import shutil
import tempfile
import time
import urllib.request
from collections import Counter
from pathlib import Path


def check_board(source, output, port):
    source = source.resolve(strict=True)
    if source.suffix.lower() != ".brd" or output.suffix.lower() != ".tsv":
        raise ValueError("Expected a .brd input and a .tsv output")
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

    def rpc(method, params=None, call_id=1):
        request = {"jsonrpc": "2.0", "method": method}
        if call_id is not None:
            request["id"] = call_id
        if params is not None:
            request["params"] = params
        endpoint = f"http://127.0.0.1:{port}/mcp"
        message = urllib.request.Request(endpoint, json.dumps(request).encode(), headers)
        with urllib.request.urlopen(message, timeout=120) as response:
            session = response.getheader("Mcp-Session-Id")
            if session:
                headers["Mcp-Session-Id"] = session
            body = response.read().decode("utf-8")
            if not body.strip():
                return {}
            if response.getheader("Content-Type", "").startswith("text/event-stream"):
                body = next(line[5:].strip() for line in body.splitlines() if line.startswith("data:"))
            reply = json.loads(body)
            if "error" in reply:
                raise RuntimeError(reply["error"])
            return reply.get("result", {})

    rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                       "clientInfo": {"name": "Tomori PCB DRC", "version": "1"}})
    rpc("notifications/initialized", call_id=None)

    def execute(script, read_only=False):
        result = rpc("tools/call", {"name": "fusion_mcp_execute", "arguments": {
            "featureType": "script", "object": {"script": script, "readOnly": read_only}}})
        text = result["content"][0]["text"]
        if result.get("isError"):
            raise RuntimeError(text)
        response = json.loads(text)
        if not response.get("success"):
            raise RuntimeError(response)
        return response.get("message", "")

    # A new drawing identity prevents an earlier open tab from supplying stale results.
    with tempfile.TemporaryDirectory(prefix="tomori-drc-") as temp:
        folder = Path(temp)
        if any(c in folder.as_posix() for c in "'\";\n\r"):
            raise ValueError("Temporary path cannot be represented in an Electronics command")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        label = f"Tomori-{digest[:12]}-{folder.name[-6:]}"
        drawing = folder / (label + ".brd")
        shutil.copyfile(source, drawing)
        if source.with_suffix(".sch").is_file():
            shutil.copyfile(source.with_suffix(".sch"), drawing.with_suffix(".sch"))
        report = folder / "native.tsv"
        ulp = folder / "read.ulp"
        template = Path(__file__).with_name("fusion_drc.ulp").read_text(encoding="utf-8")
        ulp.write_text(template.replace("REPORT_PATH", report.as_posix()), encoding="utf-8")
        original = execute("""import adsk.core
def run(_context: str):
    app = adsk.core.Application.get()
    print(app.activeDocument.creationId)
    app.userInterface.commandDefinitions.itemById('NewElectronPcbDocumentCommand').execute()
""").strip()
        probe = """import adsk.core, adsk.electron
def run(_context: str):
    app = adsk.core.Application.get()
    if adsk.electron.Board.cast(app.activeProduct):
        print(app.activeDocument.creationId)
"""
        for _ in range(20):
            scratch = execute(probe, read_only=True).strip()
            if scratch and scratch != original:
                break
            time.sleep(0.2)
        else:
            raise RuntimeError("Fusion did not create a separate PCB workspace")
        script = f"""import adsk.core, adsk.electron
def run(_context: str):
    app = adsk.core.Application.get()
    if app.activeDocument.creationId != {scratch!r}:
        raise RuntimeError('The active document changed during verification')
    app.executeTextCommand("Electron.run EDIT '{drawing.as_posix()}';")
    doc = app.activeDocument
    board = adsk.electron.Board.cast(app.activeProduct)
    if not board or doc.name.split('.')[0] != {label!r}:
        raise RuntimeError('Fusion did not open the verification drawing')
    app.executeTextCommand('Electron.run RATSNEST;')
    app.executeTextCommand('Electron.run DRC;')
    if not board.checked:
        raise RuntimeError('Fusion did not complete DRC')
    app.executeTextCommand("Electron.run RUN '{ulp.as_posix()}';")
    print(board.errors.count)
    # Close only the temporary verification document created during this call.
    doc.close(False)
    for candidate in list(app.documents):
        if candidate.creationId == {scratch!r}:
            candidate.close(False)
    for candidate in app.documents:
        if candidate.creationId == {original!r} and not candidate.isActive:
            candidate.activate()
            break
"""
        count = int(execute(script).strip())
        rows = report.read_text(encoding="utf-8").splitlines()
        if rows[:1] != ["checked 1"]:
            raise RuntimeError("Fusion returned an unchecked board")
        issues = [row.split("\t") for row in rows[1:] if not row.startswith("AIR\t")]
        if len(issues) != count or any(len(row) != 8 for row in issues):
            raise RuntimeError("Fusion and the exported error record disagree")
        output.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(report, output)
        severity = Counter(row[0] for row in issues)
        return {"board_sha256": digest, "records": count, "by_type": dict(severity),
                "airwires": sum(row.startswith("AIR\t") for row in rows)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--port", type=int, default=27182)
    args = parser.parse_args()
    print(json.dumps(check_board(args.board, args.report, args.port), indent=2))
