"""Validate R11 tolerance experiments from archived electrical and firmware observations."""
import hashlib
import math
from pathlib import Path

from simulation.hardware.rail_corners import discharged_rail_brackets
from tools.field_update.field_image import FLASH_END, read_region


ROOT = Path(__file__).resolve().parents[2]
FIRMWARE = ROOT / "work/A7-routing/rust/dist/tomori-a7-attiny1616.hex"
EEPROM = ROOT / "work/A7-routing/a7_eeprom_bench_only.bin"
LOADS = {
    "heavy18_min_hold": (47e-6, .47e-6, 10000., 12., .40),
    "heavy18_max_hold": (47e-6, .47e-6, 10000., 12., 1.56),
    "light18_min_hold": (.1e-6, .47e-6, 20., 33., .40),
    "heavy33_max_hold": (.1e-6, 100e-6, 12., 22., 1.56),
}
CORNERS = {f"brownout_{load}_{sign}" for load in LOADS for sign in ("minus", "plus")}


def checked_wave(path, metadata):
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != metadata.get("sha256"):
        raise ValueError(f"{path.name}: missing or mismatched raw waveform")
    return discharged_rail_brackets(path)


def check_rail_evidence(waves, manifest, summary, nominal):
    corners = manifest.get("brownout_corners", {})
    if set(corners) != CORNERS:
        raise ValueError("missing or unexpected R11 brownout corner")
    for name, case in corners.items():
        brackets = checked_wave(waves / "rail-corners" / (name + ".csv"), case)
        observed = {net: list(bounds) for net, bounds in brackets.items()}
        parameters = case["parameters_si"]
        load, sign = name.removeprefix("brownout_").rsplit("_", 1)
        *expected_load, reservoir = LOADS[load]
        load_fields = ("ccard18", "ccard33", "load18", "load33")
        if (observed != case.get("rail_low_brackets_s")
                or any(not math.isclose(parameters.get(key, 0), value) for key, value in zip(load_fields, expected_load))
                or parameters.get("vos") != (.012 if sign == "plus" else -.012)
                or parameters.get("discharge_trace_ohm") != .15
                or not math.isclose(case.get("reservoir_f", 0), nominal["C54"] * reservoir)
                or not math.isclose(case.get("discharge_ohm", 0), nominal["R85"] * 1.01**2)):
            raise ValueError(f"{name}: raw discharge observations or corner settings disagree")

    fast = manifest.get("fast_grace", {})
    window = checked_wave(waves / "fast_grace.csv", fast)
    expected_parts = {"C87": .72, "R86": .99, "R2": 1.01, "R87": .99}
    if (any(not math.isclose(fast.get("component_values_si", {}).get(ref, 0), nominal[ref] * factor)
            for ref, factor in expected_parts.items())
            or fast["parameters_si"].get("grace_trip_fraction") != .433
            or fast["parameters_si"].get("grace_input_leak") != 1e-6):
        raise ValueError("fast_grace: incorrect RC timing corner")

    replay = summary.get("fast_grace", {})
    offsets = list(range(17))
    if (replay.get("name") != "earliest_hold_slow_i2c" or replay.get("base_host_delay_ms") != 64.25
            or replay.get("offset_step_ms") != 1 or replay.get("phases") != 17
            or replay.get("qualified") != 17 or replay.get("unsafe_rises") != 0
            or replay.get("waveform_sha256") != fast["sha256"] or replay.get("qualifying_offsets_ms") != offsets):
        raise ValueError("fast_grace: missing or invalid 17-phase firmware sweep")
    if (summary["firmware_full_flash_sha256"] != hashlib.sha256(read_region(FIRMWARE, 0, FLASH_END)).hexdigest()
            or summary["eeprom_sha256"] != hashlib.sha256(EEPROM.read_bytes()).hexdigest()):
        raise ValueError("fast_grace: firmware or EEPROM differs from the replayed image")

    trials = replay.get("observations", [])
    if [row.get("offset_ms") for row in trials] != offsets:
        raise ValueError("fast_grace: missing per-phase firmware observations")
    # The simulator aligns its command at 5 ms in the analog waveform. Expander
    # propagation separates the host event from the physical slot power edge.
    slow = next(case for case in summary["cases"] if case["name"] == "ack_slow_i2c")
    for offset, trial in enumerate(trials):
        times = [trial.get(key) for key in ("host_off_ms", "mcu_off_received_ms", "rail_witness_ms", "safe_led_ms")]
        if not all(isinstance(t, (int, float)) and math.isfinite(t) for t in times):
            raise ValueError("fast_grace: missing firmware timestamp")
        command, receipt, witness, led = times
        origin = command + slow["expander_delay_ms"] - 5.0
        low18 = origin + window["card18_v"][1] * 1000
        before_low33, after_low33 = [origin + time * 1000 for time in window["card33_v"]]
        if (trial.get("host_delay_ms") != 64.25 + offset or trial.get("extra_scl_low_polls") != 8
                or trial.get("unsafe_rises") != 0 or not command <= receipt <= witness
                or not low18 <= witness < before_low33 or led < after_low33):
            raise ValueError(f"fast_grace: phase {offset} lacks ordered OFF, ADC witness and SAFE")
