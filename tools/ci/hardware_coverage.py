"""Measure coverage of the declared A7 hardware requirements against a particular board."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import sys

from check_board import check as check_board
from check_mechanical import check as check_mechanical
from check_pcie import check as check_pcie
from check_power import check as check_power
from check_operator import REQUIREMENTS as OPERATOR_REQUIREMENTS
from check_service_port import check as check_service_port
from circuit_acceptance import evaluate, read_json, sha

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.field_update.field_image import APP_BASE, FLASH_END, read_region
from tools.fusion_drc import drawing_fingerprint, parse_report
from simulation.hardware.board_model import read_board


FIRMWARE = ROOT / "work/A7-routing/rust/dist/tomori-a7-attiny1616.hex"
FIELD_IMAGES = ROOT / "work/A7-routing/rust/field-boot/dist"
EEPROM = ROOT / "work/A7-routing/a7_eeprom_bench_only.bin"
TEMPLATE = ROOT / "simulation/hardware/r9_slot.cir"

# These IDs describe the verification contract independently of the tests that supply evidence.
DESIGN = {
    "cad.schematic": "Schematic parts, pin mapping and six-layer PCB nets agree",
    "cad.mechanical": "2280 outline, edge contacts, socket restrictions and front interfaces",
    "cad.pcie": "PCIe P/N copper continuity, paired transitions and planar skew limits",
    "cad.power": "Switch supplies, grounds, eFuse, guards and SAFE LED connectivity",
    "cad.service-port": "Front UPDI service pads, voltage sense, ground and MCU copper continuity",
    "cad.drc": "Fusion reports zero errors, warnings and airwires for this board",
}
ACCEPTANCE = {
    "cad.phy-reference": ("connectivity", "PHY termination reference"),
    "cad.switch-bias": ("connectivity", "switch mode and test pin bias"),
    "cad.clkreq-level": ("connectivity", "3.3 V host CLKREQ compatibility"),
    "sim.host-denied": ("simulation", "no approval: withhold SAFE"),
    "sim.collapse.order": ("simulation", "input collapse: 1.8 V discharges before 3.3 V"),
    "sim.collapse.safe": ("simulation", "input collapse: withhold SAFE"),
}
FAULTS = ("host_keeps_power", "reset_only", "clock_only", "power_only", "buck_stuck_on", "switch33_stuck_on")
ACCEPTANCE.update({key: ("simulation", title) for key, title in OPERATOR_REQUIREMENTS.items()})
COMMANDS = ("ack_clean", "ack_loaded", "ack_fast", "ack_slow_i2c")
for fault in FAULTS:
    ACCEPTANCE[f"sim.fault.{fault}"] = ("simulation", fault)
for fault in ("buck_stuck_on", "switch33_stuck_on"):
    ACCEPTANCE[f"sim.fault.{fault}.safe"] = ("simulation", fault + ": withhold SAFE")
for case in COMMANDS:
    for suffix, label in (
        ("order", "discharge ordering"),
        ("comparator", "U15 input below its modeled trip before U4 disable"),
        ("safe", "SAFE after approval and discharge at every sampled phase"),
    ):
        ACCEPTANCE[f"sim.{case}.{suffix}"] = ("simulation", case + ": " + label)

BENCH = {
    "bench.refclk": "Measure off-state REFCLK injection with the card rails off",
    "bench.reverse": "Measure eFuse reverse current and charge on abrupt host-power loss",
    "bench.inrush": "Measure peak startup current and simultaneous switch/card load margin",
    "bench.startup": "Verify managed configuration and supply sequence before upstream enumeration",
    "bench.eeprom": "Verify production EEPROM autoload and its register mapping on the switch",
    "bench.sequencing": "Capture host-OFF, PERST#, REFCLK, both rails and LED across removal and collapse",
    "bench.impedance": "Verify impedance of the fabricated 0.8 mm six-layer stack",
    "bench.signal": "Measure Gen3 x1 link margin and REFCLK at the card",
    "bench.thermal": "Measure steady and transient switch/card temperatures and autonomous throttling",
    "bench.updi": "Restore the controller on an isolated board through the service pads",
    "bench.field-update": "Complete a qualified per-unit firmware update and recovery on the board",
    "bench.fit": "Verify socket access, indicator visibility and mechanical clearance in the ORICO enclosure",
}
for connection in ("internal-m2", "orico-aagm2-u4"):
    for system in ("linux", "windows", "macos"):
        BENCH[f"bench.swap.{connection}.{system}"] = (
            f"Verify native NVMe, host-approved removal, reinsertion and data integrity on {connection}/{system}")


def counters(rows):
    statuses = Counter(row["result"] for row in rows)
    total = len(rows)
    executed = statuses["PASS"] + statuses["FAIL"]
    return {"declared": total, "executed": executed, "passed": statuses["PASS"],
            "failed": statuses["FAIL"], "unverified": statuses["UNVERIFIED"],
            "executed_percent": round(100 * executed / total, 2),
            "passed_percent": round(100 * statuses["PASS"] / total, 2)}


def check_case_trace(path, case):
    with path.open(newline="", encoding="utf-8") as stream:
        events = list(csv.DictReader(stream))
    if not events or events[0]["event"] != "start" or events[-1]["event"] not in ("mcu_reset_held", "end"):
        raise ValueError(f"{path.name}: incomplete event trace")
    for field, event in (("host_off_ms", "host_slot_off"), ("mcu_off_received_ms", "mcu_host_off_received"),
                         ("safe_led_ms", "safe_led_rise"), ("rail_witness_ms", "adc_ordered_witness")):
        times = [float(row["time_ms"]) for row in events if row["event"] == event]
        if case[field] != (times[-1] if times else None):
            raise ValueError(f"{path.name}: {event} disagrees with co-simulation summary")
    unsafe = sum(row["event"] == "safe_led_rise" and row["detail"].startswith("UNSAFE") for row in events)
    if unsafe != case["unsafe_rises"]:
        raise ValueError(f"{path.name}: unsafe rising edges disagree with co-simulation summary")


def check_phase_sweep(summary, commanded):
    sweeps = summary["phase_sweep"]
    if Counter(sweep["name"] for sweep in sweeps) != Counter(commanded):
        raise ValueError("incomplete or duplicate phase sweep")
    cases = {case["name"]: case for case in summary["cases"]}
    for sweep in sweeps:
        name = sweep["name"]
        case = cases[name]
        step = 1 if name == "ack_slow_i2c" else 0.5
        offsets = sweep["qualifying_offsets_ms"]
        if (sweep["phases"] != 17 or sweep["offset_step_ms"] != step
                or sweep["base_host_delay_ms"] != case["host_delay_ms"]
                or len(offsets) != len(set(offsets)) or len(offsets) != sweep["qualified"]
                or not set(offsets).issubset({phase * step for phase in range(17)})
                or (0 in offsets) != (case["safe_led_ms"] is not None)
                or sweep["unsafe_rises"] < case["unsafe_rises"]):
            raise ValueError(f"{name}: phase counts or offsets disagree with co-simulation observations")


def checked_acceptance(path, board):
    report = read_json(path)
    if report.get("board_sha256") != sha(board) or report.get("board") != board.name:
        raise ValueError("acceptance does not belong to the selected board")
    directory = path.parent
    flash_hash = hashlib.sha256(read_region(FIRMWARE, 0, FLASH_END)).hexdigest()
    values, _ = read_board(board)
    shutdown_hash = sha(TEMPLATE.with_name("r11_shutdown.cir")) if "R85" in values else None
    for subdir, wave_dir, cases in (("cosim", "waveforms", (*COMMANDS, "host_denied", "brownout")),
                                    ("fault-cosim", "fault-waveforms", ("buck_stuck_on", "switch33_stuck_on"))):
        summary = read_json(directory / subdir / "cosim-summary.json")
        manifest = read_json(directory / wave_dir / "analog-manifest.json")
        if (summary["firmware_full_flash_sha256"] != flash_hash or summary["eeprom_sha256"] != sha(EEPROM)
                or manifest["template_sha256"] != sha(TEMPLATE)
                or manifest.get("shutdown_template_sha256") != shutdown_hash):
            raise ValueError(f"{subdir}: firmware, EEPROM or analog template differs from tested input")
        if Counter(case["name"] for case in summary["cases"]) != Counter(cases):
            raise ValueError(f"{subdir}: missing or duplicate co-simulation case")
        for case in summary["cases"]:
            check_case_trace(directory / subdir / ("cosim-" + case["name"] + ".csv"), case)
        check_phase_sweep(summary, COMMANDS if subdir == "cosim" else ())
    if evaluate(directory, board) != report:
        raise ValueError("acceptance does not match independently evaluated traces and board checks")
    results = report["requirements"]
    if Counter(row["requirement"] for row in results) != Counter(title for _, title in ACCEPTANCE.values()):
        raise ValueError("acceptance requirements differ from the coverage catalog")
    return {row["requirement"]: row for row in results}


def native_verdict(path, board):
    payload, separator, footer = path.read_bytes().rpartition(b"# verification\t")
    if not separator:
        raise ValueError(f"{path}: missing board-bound Fusion verification record")
    metadata = json.loads(footer)
    if (metadata["board_sha256"] != sha(board)
            or metadata["native_xml_sha256"] != drawing_fingerprint(board.read_bytes())):
        raise ValueError("Fusion report does not belong to the selected board")
    # The producer inserts a newline before the verification footer when the native export has none.
    candidates = (payload, payload.removesuffix(b"\n"))
    raw = next((data for data in candidates if hashlib.sha256(data).hexdigest() == metadata["native_report_sha256"]), None)
    if raw is None or not metadata["document_id"] or not metadata["fusion_version"]:
        raise ValueError("Fusion report integrity or document identity is missing")
    verdict = parse_report(raw, metadata["records"])
    expected = {key: metadata[key] for key in verdict}
    if json.loads(json.dumps(verdict)) != expected:
        raise ValueError("Fusion verification footer differs from the native records")
    return ("PASS" if verdict["passed"] else "FAIL"), verdict


def reviewed_measurements(path, expected_digest, board):
    """Verify the measurement files and the as-tested 16 KiB flash image.

    Power, timing, recovery and host behavior need the current standalone or
    combined boot+application build. Field updates require the combined image
    after recovery. Mechanical fit and passive stack impedance depend on the PCB.
    Keep observations from other builds available for comparison.
    """
    if path is None and expected_digest is None:
        return {}
    if path is None or expected_digest is None or sha(path) != expected_digest:
        raise ValueError("bench report requires a matching independently obtained SHA-256")
    report = read_json(path)
    if report["format"] != 1 or report["board_sha256"] != sha(board):
        raise ValueError("bench report version or as-designed board revision does not match")
    for name in ("assembly_serial", "operator", "instrumentation"):
        if not isinstance(report[name], str) or not report[name].strip():
            raise ValueError(f"bench report requires {name}")
    tested_digest = report["as_tested_flash_sha256"]
    if not re.fullmatch(r"[a-f0-9]{64}", tested_digest):
        raise ValueError("bench report requires an as-tested flash image digest")
    standalone_digest = hashlib.sha256(read_region(FIRMWARE, 0, FLASH_END)).hexdigest()
    boot = read_region(FIELD_IMAGES / "boot.hex", 0, APP_BASE)
    app = read_region(FIELD_IMAGES / "app.hex", APP_BASE, FLASH_END)
    linked_digest = hashlib.sha256(boot + app).hexdigest()
    observations = {}
    for row in report["measurements"]:
        key = row["id"]
        if key not in BENCH or key in observations or row["result"] not in ("PASS", "FAIL"):
            raise ValueError(f"invalid or duplicate bench observation: {key}")
        if any(not isinstance(row[name], str) or not row[name].strip()
               for name in ("procedure", "conditions", "observation", "acceptance_criteria")):
            raise ValueError(f"{key}: missing procedure, conditions, observation or acceptance criteria")
        if not isinstance(row["artifacts"], dict) or not row["artifacts"]:
            raise ValueError(f"{key}: missing raw bench measurements")
        for filename, digest in row["artifacts"].items():
            relative = Path(filename)
            artifact = (path.parent / relative).resolve(strict=True)
            if (relative.is_absolute() or not artifact.is_relative_to(path.parent.resolve())
                    or artifact == path.resolve() or not artifact.is_file() or artifact.stat().st_size == 0
                    or sha(artifact) != digest):
                raise ValueError(f"{key}: invalid evidence file {filename}")
        observations[key] = {**row, "assembly_serial": report["assembly_serial"], "operator": report["operator"],
                             "instrumentation": report["instrumentation"],
                             "as_tested_flash_sha256": tested_digest}
        if key in ("bench.fit", "bench.impedance"):
            continue
        allowed = (linked_digest,) if key == "bench.field-update" else (standalone_digest, linked_digest)
        if tested_digest not in allowed:
            observations[key].update(result="UNVERIFIED", as_tested_result=row["result"],
                                     reason="As-tested flash differs from the current qualifying firmware",
                                     expected_flash_sha256=allowed)
    if not observations:
        raise ValueError("bench report contains no results")
    return observations


def measure(acceptance, board, drc=None, bench=None, bench_sha256=None):
    data = checked_acceptance(acceptance, board)
    measured = reviewed_measurements(bench, bench_sha256, board)
    rows = []

    def record(key, kind, title, result, evidence):
        rows.append({"id": key, "kind": kind, "requirement": title, "result": result, "evidence": evidence})

    for key, checker in (("cad.schematic", lambda: check_board(board.with_suffix(".sch"), board)),
                         ("cad.mechanical", lambda: check_mechanical(board)),
                         ("cad.pcie", lambda: check_pcie(board)), ("cad.power", lambda: check_power(board)),
                         ("cad.service-port", lambda: check_service_port(board))):
        try:
            checker()
        except ValueError as error:
            result, evidence = "FAIL", str(error)
        else:
            result, evidence = "PASS", "Recomputed from source design"
        record(key, "connectivity", DESIGN[key], result, evidence)
    result, evidence = (native_verdict(drc, board) if drc is not None
                        else ("UNVERIFIED", "No board-bound Fusion report supplied"))
    record("cad.drc", "native_drc", DESIGN["cad.drc"], result, evidence)
    for key, (kind, title) in ACCEPTANCE.items():
        observation = data[title]
        record(key, kind, title, observation["result"], observation["evidence"])
    for key, title in BENCH.items():
        if key in measured:
            record(key, "bench", title, measured[key]["result"], measured[key])
        else:
            record(key, "bench", title, "UNVERIFIED", "No qualified measurement for this requirement")
    grouped = {kind: counters([row for row in rows if row["kind"] == kind])
               for kind in sorted({row["kind"] for row in rows})}
    return {"catalog_version": 2, "target_percent": 100, "board": board.name,
            "board_sha256": sha(board), "acceptance_sha256": sha(acceptance), "bench_report_sha256": bench_sha256,
            "at_target": all(row["result"] == "PASS" for row in rows),
            "overall": counters(rows), "by_kind": grouped, "requirements": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("acceptance", type=Path)
    parser.add_argument("board", type=Path)
    parser.add_argument("--drc", type=Path, help="Board-matched native Fusion report with its verification footer")
    parser.add_argument("--bench", type=Path, help="Reviewed physical measurements and raw files; behavior results "
                        "require the SHA-256 of the matching full 16 KiB flash, including 0xff padding")
    parser.add_argument("--bench-sha256", help="Expected SHA-256 obtained from the independent bench review")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--enforce-target", action="store_true", help="Return 1 unless every requirement passes")
    args = parser.parse_args()
    try:
        report = measure(args.acceptance, args.board, args.drc, args.bench, args.bench_sha256)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as error:
        parser.exit(2, f"Hardware coverage evidence rejected: {error}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    lines = ["| Hardware coverage | Executed | Passed | Failed | Unverified | Declared |",
             "|---|---:|---:|---:|---:|---:|"]
    for group, count in {**report["by_kind"], "Overall": report["overall"]}.items():
        lines.append("| {0} | {executed} | {passed} | {failed} | {unverified} | {declared} |".format(group, **count))
    print("\n".join(lines))
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write("\n" + "\n".join(lines) + "\n")
    return int(args.enforce_target and not report["at_target"])


if __name__ == "__main__":
    sys.exit(main())
