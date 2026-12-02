"""Compare the modelled user's actions with the unmodified firmware and circuit experiment."""
import json


REQUIREMENTS = {
    "sim.operator.exchange": "Continuous SAFE indication permits a complete card exchange",
    "sim.operator.withhold": "User waits on faults and cancels on an observed withdrawal of SAFE",
    "sim.operator.revocation": "Host OFF permission remains valid at physical card removal",
}
FAULTS = {"host_denied", "brownout", "buck_stuck_on", "switch33_stuck_on", "revoked_before_removal"}


def assess(directory, board_hash, normal, faults):
    path = directory / "operator/operator-summary.json"
    if not path.is_file():
        return {key: ("UNVERIFIED", "No operator replay for this board") for key in REQUIREMENTS}
    report = json.loads(path.read_bytes())
    source = json.loads((directory / "waveforms/analog-manifest.json").read_bytes())
    if (report["board_sha256"] != board_hash
            or report["template_sha256"] != source["template_sha256"]
            or any(report[key] != normal[key] for key in ("firmware_full_flash_sha256", "eeprom_sha256"))
            or report["waveform_sha256"] != (normal["waveform_sha256"] | faults["waveform_sha256"])):
        raise ValueError("operator replay does not match the circuit and firmware under evaluation")
    trials = report["trials"]
    phases = {(t["scenario"], t["phase_offset_ms"]): t for t in trials if t["kind"] == "phase"}
    controls = {t["scenario"]: t for t in trials if t["kind"] == "fault"}
    expected = {(s["name"], i * s["offset_step_ms"]): i * s["offset_step_ms"] in s["qualifying_offsets_ms"]
                for s in normal["phase_sweep"] for i in range(s["phases"])}
    if set(phases) != expected.keys() or set(controls) != FAULTS or len(trials) != len(expected) + len(FAULTS):
        raise ValueError("incomplete or duplicate operator cases")

    def sequence(trial, names):
        events = trial["events"]
        selected = [e for e in events if e["event"] in names]
        return ([e["event"] for e in selected] == list(names)
                and all(a["time_ms"] <= b["time_ms"] for a, b in zip(selected, selected[1:])))

    swap = ("safe_led_rise", "user_removed", "mcu_slot_absent", "safe_led_fall", "user_inserted", "mcu_slot_present")
    completed = 0
    correct = True
    for key, indicated in expected.items():
        trial = phases[key]
        if (trial["safe_led_ms"] is not None) != indicated:
            raise ValueError(f"{key}: user replay disagrees with independent firmware LED measurement")
        if indicated:
            success = (trial["outcome"] == "replaced" and not trial["failures"] and sequence(trial, swap))
            correct &= success
            completed += success
        else:
            correct &= trial["outcome"] == "waited" and not trial["failures"] and not any(
                e["event"] in swap for e in trial["events"])
    faults_passed = all(not t["failures"] and t["final_card"] == "original"
                        and not any(e["event"] == "user_removed" for e in t["events"])
                        for t in controls.values())
    for name, trial in controls.items():
        if name == "revoked_before_removal":
            faults_passed &= trial["outcome"] == "cancelled" and sequence(
                trial, ("safe_led_rise", "host_withdraws_off", "safe_led_fall", "user_cancelled"))
        else:
            faults_passed &= trial["outcome"] == "waited" and all(e["event"] != "safe_led_rise" for e in trial["events"])
    challenge, = report["challenges"]
    if challenge["scenario"] != "late_revoke" or challenge["withdraw_lead_ms"] != 1:
        raise ValueError("required late withdrawal challenge is missing")
    evidence = [e for e in challenge["events"] if e["event"] in (
        "safe_led_rise", "host_withdraws_off", "user_removed", "safe_led_fall", "user_cancelled")]
    if not sequence(challenge, ("safe_led_rise", "host_withdraws_off")):
        revocation = "UNVERIFIED"
    elif any(e["event"] == "user_removed" and not e["host_off"] for e in evidence):
        revocation = "FAIL"
    elif sequence(challenge, ("host_withdraws_off", "safe_led_fall", "user_cancelled")) and challenge["final_card"] == "original":
        revocation = "PASS"
    else:
        revocation = "UNVERIFIED"
    if challenge["result"] != revocation:
        raise ValueError("late withdrawal verdict disagrees with observed card and slot events")
    return {
        "sim.operator.exchange": ("PASS" if correct and completed else "FAIL",
                                  {"completed": completed, "indicated": sum(expected.values()), "tested": len(phases)}),
        "sim.operator.withhold": ("PASS" if faults_passed else "FAIL", {k: t["outcome"] for k, t in controls.items()}),
        "sim.operator.revocation": (revocation, {e["event"]: e["time_ms"] for e in evidence}),
    }
