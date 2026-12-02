"""Evaluate A7 safety and availability requirements from circuit and firmware traces."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

from check_power import check_phy_reference, read_board
from check_rail_evidence import check_rail_evidence
from check_operator import REQUIREMENTS as OPERATOR_REQUIREMENTS, assess as assess_operator
from check_pinout import check_straps, check_clkreq_isolation

LOW = 8 * 2 * 2.5 / 1024  # Conversion boundary used by the installed firmware.
COMMANDED = ("ack_clean", "ack_loaded", "ack_fast", "ack_slow_i2c")
FAULTS = {
    # Steady-state expectations: reset asserted, clock isolated, 1.8 V on, 3.3 V on.
    "host_keeps_power": (False, False, True, True),
    "reset_only": (True, False, True, True),
    "clock_only": (True, True, True, True),
    "power_only": (True, True, False, False),
    "buck_stuck_on": (True, True, True, True),
    "switch33_stuck_on": (True, True, False, True),
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def samples(path):
    with path.open(newline="") as stream:
        return [{k: float(v) for k, v in row.items()} for row in csv.DictReader(stream)]


def matches_state(row, state):
    reset, isolated, rail18, rail33 = state
    return (row["perst_n_v"] <= .65 if reset else row["perst_n_v"] > 1.3) and (
        row["refclk_isolated"] == int(isolated)
        and (row["card18_v"] > 1.65 if rail18 else row["card18_v"] < LOW)
        and (row["card33_v"] > 3.0 if rail33 else row["card33_v"] < LOW)
    )


def falling_edge(rows, level):
    for left, right in zip(rows, rows[1:]):
        a, b = level(left), level(right)
        if a > 0 >= b:
            fraction = a / (a - b)
            return {key: left[key] + fraction * (right[key] - left[key]) for key in left}
    raise ValueError("required falling edge absent from waveform")


def evaluate(directory, board):
    results = []

    def record(name, passed, evidence):
        results.append({"requirement": name, "result": "PASS" if passed else "FAIL", "evidence": evidence})

    manifest = read_json(directory / "waveforms/analog-manifest.json")
    faults = read_json(directory / "fault-waveforms/analog-manifest.json")
    summary = read_json(directory / "cosim/cosim-summary.json")
    fault_summary = read_json(directory / "fault-cosim/cosim-summary.json")
    if any(m["board_sha256"] != sha(board) for m in (manifest, faults)):
        raise ValueError("waveform provenance does not match the requested board")
    if (summary["firmware_full_flash_sha256"] != fault_summary["firmware_full_flash_sha256"]
            or summary["eeprom_sha256"] != fault_summary["eeprom_sha256"]):
        raise ValueError("fault and removal experiments used different firmware or EEPROM")
    values, _ = read_board(board)
    if "R85" in values:
        check_rail_evidence(directory / "waveforms", manifest, summary, values)
    for path, report, sim in (("waveforms", manifest, summary), ("fault-waveforms", faults, fault_summary)):
        if set(sim["waveform_sha256"]) != {c["wave"] for c in sim["cases"]}:
            raise ValueError("co-simulation does not identify every consumed waveform")
        for case, metadata in report["scenarios"].items():
            digest = sha(directory / path / (case + ".csv"))
            used = sim["waveform_sha256"]
            if digest != metadata["sha256"] or (case in used and used[case] != digest):
                raise ValueError(f"{case}: waveform integrity check failed")
    for name, check, evidence in (
        ("PHY termination reference", check_phy_reference, "C6 resistor path to GND"),
        ("switch mode and test pin bias", check_straps, "documented strap connections"),
        ("3.3 V host CLKREQ compatibility", check_clkreq_isolation, "no direct host-to-E3 connection"),
    ):
        try:
            check(board)
        except ValueError as error:
            record(name, False, str(error))
        else:
            record(name, True, evidence)

    if set(faults["scenarios"]) != set(FAULTS):
        raise ValueError("incomplete fault stimulus data")
    for name, state in FAULTS.items():
        rows = samples(directory / "fault-waveforms" / (name + ".csv"))
        before = [r for r in rows if r["time_s"] < .0049]
        after = [r for r in rows if r["time_s"] >= .010]
        passed = (bool(before and after) and all(matches_state(r, FAULTS["host_keeps_power"]) for r in before)
                  and all(matches_state(r, state) for r in after))
        record(name, passed, "Checked powered initial state and every sample from 10 ms to end of trace")

    stuck = {case["name"]: case for case in fault_summary["cases"]}
    for name in ("buck_stuck_on", "switch33_stuck_on"):
        case = stuck[name]
        record(f"{name}: withhold SAFE", case["host_off_ms"] is not None and
               case["mcu_off_received_ms"] is not None and case["safe_led_ms"] is None
               and case["unsafe_rises"] == 0, "MCU received slot OFF with a powered card rail")

    by_name = {case["name"]: case for case in summary["cases"]}
    sweep = {s["name"]: s for s in summary["phase_sweep"]}
    for name in COMMANDED:
        case, phases = by_name[name], sweep[name]
        edges = case["analog_edges_ms"]
        record(name + ": discharge ordering", case["host_off_ms"] <= edges["reset_low"]
               <= edges["isolated"] < edges["rail18_low"] < edges["rail33_low"], edges)
        rows = samples(directory / "waveforms" / (case["wave"] + ".csv"))
        offset = manifest["scenarios"][case["wave"]]["parameters_si"]["vos"]
        witness = falling_edge(rows, lambda r: r["card18_v"] - r["discharge_reference_v"] - offset)
        cutoff = falling_edge(rows, lambda r: r["keep33_v"] - .9)
        record(name + ": U15 input below its modeled trip before U4 disable",
               witness["time_s"] <= cutoff["time_s"],
               {"trip_us": witness["time_s"] * 1e6, "disable_us": cutoff["time_s"] * 1e6,
                "card18_mV_at_disable": cutoff["card18_v"] * 1e3,
                "firmware_low_mV": LOW * 1e3})
        record(name + ": SAFE after approval and discharge at every sampled phase",
               phases["qualified"] == phases["phases"] == 17 and phases["unsafe_rises"] == 0,
               {"indicated": phases["qualified"], "tested": phases["phases"], "premature": phases["unsafe_rises"]})
    deny = by_name["host_denied"]
    record("no approval: withhold SAFE", deny["host_off_ms"] is None and deny["safe_led_ms"] is None,
           "Button request while host kept slot powered")
    brownout = by_name["brownout"]
    edges = brownout["analog_edges_ms"]
    record("input collapse: 1.8 V discharges before 3.3 V", edges["rail18_low"] < edges["rail33_low"],
           {"card18_low_ms": edges["rail18_low"], "card33_low_ms": edges["rail33_low"]})
    record("input collapse: withhold SAFE", brownout["safe_led_ms"] is None and brownout["unsafe_rises"] == 0,
           "Observed until modeled MCU cutoff")
    rows = samples(directory / "waveforms/brownout.csv")
    reverse_charge = sum((b["time_s"] - a["time_s"]) *
                         (max(0, -a["input_current_a"]) + max(0, -b["input_current_a"])) / 2
                         for a, b in zip(rows, rows[1:]))
    for key, (verdict, evidence) in assess_operator(directory, sha(board), summary, fault_summary).items():
        results.append({"requirement": OPERATOR_REQUIREMENTS[key], "result": verdict, "evidence": evidence})
    return {"board": board.name, "board_sha256": sha(board), "requirements": results,
            "brownout_model_reverse_charge_uC": reverse_charge * 1e6,
            "unverified": ["REFCLK off-state injected current and absolute eFuse reverse charge",
                           "cold-start timing and Gen3 electrical compliance", "real board and enclosure behavior"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("board", type=Path)
    args = parser.parse_args()
    report = evaluate(args.directory, args.board)
    (args.directory / "acceptance.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for row in report["requirements"]:
        print(row["result"], row["requirement"], row["evidence"])
    print("UNVERIFIED", "; ".join(report["unverified"]))
    return int(any(r["result"] != "PASS" for r in report["requirements"]))


if __name__ == "__main__":
    sys.exit(main())

