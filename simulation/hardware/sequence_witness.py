"""Replay a proposed discharge history latch against R10 operator and ngspice traces."""
import argparse
import csv
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path


STAGES = ("perst_n_v", "refclk_isolated", "card18_v", "card33_v")
COMMANDS = {"ack_clean": "clean_eject", "ack_loaded": "loaded_eject",
            "ack_fast": "fast_eject", "ack_slow_i2c": "clean_eject"}
FAULT_WAVES = {"host_denied": "host_keeps_power", "brownout": "brownout",
               "buck_stuck_on": "buck_stuck_on", "switch33_stuck_on": "switch33_stuck_on"}


@dataclass(frozen=True)
class ElectricalHistory:
    transitions: dict
    host_edge_ms: float | None
    end_ms: float
    invalid: str | None


def electrical_history(rows, rail_low, cutoff):
    """Retain conservative sample brackets; simultaneous unresolvable stages cannot qualify."""
    def levels(row):
        return dict(zip(("host_power_on", *STAGES), (
            row["host_power_on"] <= 0.5, row["perst_n_v"] <= 0.65,
            row["refclk_isolated"] >= 0.5, row["card18_v"] < rail_low, row["card33_v"] < rail_low)))

    rows = iter(rows)
    previous = next(rows)
    old = levels(previous)
    valid_start = (previous["protected_v"] >= cutoff and previous["refclk_isolated"] == 0
                   and previous["card18_v"] > 1.65 and previous["card33_v"] > 3.0
                   and not any(old.values()))
    invalid = None if valid_start else "slot not initially powered and running"
    transitions = {}
    host_edge = None
    for row in rows:
        left, right = previous["time_s"] * 1000, row["time_s"] * 1000
        if right <= left or not all(math.isfinite(v) for v in row.values()):
            raise ValueError("invalid waveform sample")
        new = levels(row)
        if row["protected_v"] < cutoff:
            invalid = invalid or "controller supply below model cutoff"
        for name, asserted in new.items():
            if asserted == old[name]:
                continue
            if not asserted:
                invalid = invalid or f"{name} returned to its operating state"
            elif name not in transitions:
                transitions[name] = (left, right)
                if name == "host_power_on":
                    host_edge = left + (right - left) * (0.5 - previous[name]) / (row[name] - previous[name])
        previous, old = row, new
    if invalid is None:
        for first, second in zip(STAGES, STAGES[1:]):
            if first not in transitions or second not in transitions:
                invalid = "incomplete shutdown sequence"
                break
            if transitions[first][1] > transitions[second][0]:
                invalid = f"{first} and {second} out of order or unresolved"
                break
        if host_edge is None:
            invalid = invalid or "slot power command output stayed on"
        elif "refclk_isolated" in transitions and transitions["host_power_on"][1] > transitions["refclk_isolated"][0]:
            invalid = invalid or "slot OFF output arrived after clock isolation"
    return ElectricalHistory(transitions, host_edge, previous["time_s"] * 1000, invalid)


def proposed_indication(history, trial):
    """The hypothetical capture circuit arms per request; the controller still needs a real slot read."""
    request, command, receipt = (trial[k] for k in ("attention_ms", "host_off_ms", "mcu_off_received_ms"))
    if request is None or command is None or receipt is None or not request < command <= receipt:
        return None, "no confirmed host OFF after the button request"
    if history.invalid:
        return None, history.invalid
    origin = command + trial["expander_delay_ms"] - history.host_edge_ms
    if command > origin + history.transitions["perst_n_v"][0]:
        return None, "host command did not precede the observed reset"
    eligible = max(receipt, origin + history.transitions["card33_v"][1])
    if eligible > origin + history.end_ms:
        return None, "host readback outside the raw waveform interval"
    return round(eligible, 6), "host OFF received and ordered discharge captured"


def json_file(path):
    return json.loads(path.read_bytes())


def replay(directory):
    operators = json_file(directory / "operator/operator-summary.json")
    eject = json_file(directory / "cosim/cosim-summary.json")
    sweep = {item["name"]: item for item in eject["phase_sweep"]}
    manifests = {name: json_file(directory / name / "analog-manifest.json")
                 for name in ("waveforms", "fault-waveforms")}
    for key in ("board_sha256", "template_sha256"):
        if not all(manifest[key] == operators[key] for manifest in manifests.values()):
            raise ValueError(f"operator and ngspice inputs disagree on {key}")
    for key in ("firmware_full_flash_sha256", "eeprom_sha256"):
        if operators[key] != eject[key]:
            raise ValueError(f"operator and reference firmware disagree on {key}")
    histories = {}
    for group, wave_names in (("waveforms", {*COMMANDS.values(), "brownout"}),
                              ("fault-waveforms", set(FAULT_WAVES.values()) - {"brownout"})):
        for wave in sorted(wave_names):
            path = directory / group / (wave + ".csv")
            digest = sha256(path.read_bytes()).hexdigest()
            if (digest != manifests[group]["scenarios"][wave]["sha256"]
                    or (wave != "host_keeps_power" and operators["waveform_sha256"][wave] != digest)):
                raise ValueError(f"{wave}: raw waveform checksum mismatch")
            with path.open(newline="") as stream:
                rows = ({k: float(v) for k, v in r.items()} for r in csv.DictReader(stream))
                histories[wave] = electrical_history(rows, eject["adc_discharge_boundary_v"],
                                                     eject["assumed_mcu_cutoff_v"])

    results = []
    phases = set()
    faults = set()
    for trial in operators["trials"]:
        name = trial["scenario"]
        if trial["kind"] == "phase":
            wave = COMMANDS[name]
            phase = (name, trial["phase_offset_ms"])
            if phase in phases or wave != trial["wave"]:
                raise ValueError(f"{name}: duplicate phase or incorrect analog load")
            phases.add(phase)
            if (trial["safe_led_ms"] is not None) != (phase[1] in sweep[name]["qualifying_offsets_ms"]):
                raise ValueError(f"{name}: operator and baseline firmware disagree on SAFE")
        elif name in FAULT_WAVES and trial["kind"] == "fault":
            wave = FAULT_WAVES[name]
            if name in faults or (name != "host_denied" and wave != trial["wave"]):
                raise ValueError(f"{name}: duplicate fault or incorrect analog load")
            faults.add(name)
        else:
            continue
        for field, event in (("attention_ms", "attention_assert"), ("host_off_ms", "host_slot_off"),
                             ("mcu_off_received_ms", "mcu_host_off_received")):
            recorded = [e["time_ms"] for e in trial["events"] if e["event"] == event]
            if recorded != ([] if trial[field] is None else [trial[field]]):
                raise ValueError(f"{name}: {field} disagrees with operator events")
        eligible, verdict = proposed_indication(histories[wave], trial)
        results.append({"scenario": name, "phase_offset_ms": trial["phase_offset_ms"],
                        "kind": trial["kind"], "wave": wave, "r10_safe_led_ms": trial["safe_led_ms"],
                        "candidate_evidence_available_ms": eligible, "reason": verdict})
    expected = {(name, i * sweep[name]["offset_step_ms"]) for name in COMMANDS for i in range(17)}
    if phases != expected or faults != FAULT_WAVES.keys():
        raise ValueError("operator traces must include all 68 phases and all four fault controls")
    normal = [trial for trial in results if trial["kind"] == "phase"]
    controls = [trial for trial in results if trial["kind"] == "fault"]
    report = {"model": "Proposed ordered-edge latch; no R10 circuit or firmware implements this capture path.",
              "scope": "Initially powered slot; sample brackets must establish stage order. The card rails, "
                       "clock isolation, slot command and supply must remain valid through the raw waveform. "
                       "The availability timestamp is the earliest usable evidence, not an LED or a removal event. "
                       "Host OFF time is the simulated host reference. No independent evidence of the disk's "
                       "flush exists in this model. Comparator offset, propagation, synchronizers and sub-sample "
                       "rebounds are unresolved. A host revocation after the CSV interval is outside this replay.",
              "board_sha256": manifests["waveforms"]["board_sha256"],
              "firmware_full_flash_sha256": eject["firmware_full_flash_sha256"],
              "operator_report_sha256": sha256((directory / "operator/operator-summary.json").read_bytes()).hexdigest(),
              "phases": len(normal), "r10_indicated": sum(t["r10_safe_led_ms"] is not None for t in normal),
              "candidate_capture_and_readback": sum(t["candidate_evidence_available_ms"] is not None for t in normal),
              "negative_controls": len(controls),
              "negative_controls_with_evidence": sum(t["candidate_evidence_available_ms"] is not None for t in controls),
              "trials": results}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = replay(args.directory)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"R10 LED {report['r10_indicated']}/{report['phases']}; candidate evidence "
          f"{report['candidate_capture_and_readback']}/{report['phases']}; unexpected fault evidence "
          f"{report['negative_controls_with_evidence']}/{report['negative_controls']}")
    raise SystemExit(int(report["negative_controls_with_evidence"] > 0))
