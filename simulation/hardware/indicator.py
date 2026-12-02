"""Bind the removable-card indicator and power-reapplication experiment to the PCB."""
import csv
import hashlib
import re
import xml.etree.ElementTree as ET


def read_indicator(path):
    board = ET.parse(path).find(".//board")
    parts = {p.get("name"): p.get("value") for p in board.findall("elements/element")
             if p.get("populate") != "no"}
    pins = {(p.get("element"), p.get("pad")): signal.get("name")
            for signal in board.findall("signals/signal") for p in signal.findall("contactref")}

    def require(name, value, connections):
        if (parts.get(name) != value or
                any(pins.get((name, pad)) != net for pad, net in connections.items())):
            raise ValueError(f"{name} does not match the indicator/reapplication circuit")

    require("U40", "ATtiny1616-MNR", {"10": "SAFE_LED_DRIVE"})
    require("R31", "1k", {"1": "SAFE_LED_DRIVE", "2": "SAFE_LED_A"})
    require("D11", "APHHS1005LCGCK", {"1": "GND", "2": "SAFE_LED_A"})
    if "Q45" not in parts:
        if "U86" in parts:
            raise ValueError("The managed 3.3 V hold circuit requires the D11 shunt")
        return {"shunt": None}
    require("Q45", "PMV20XNER", {"1": "RUN_OK", "2": "GND", "3": "SAFE_LED_A"})
    require("U42", "SN74LV1T08DBVR", {"1": "HP_PWR_CMD", "2": "PRESENT_FILTER_IN",
                                       "3": "GND", "4": "RUN_OK", "5": "V3V3"})
    for ref, model in (("U3", "G33"), ("U5", "G33"), ("U7", "G18"), ("U12", "G18")):
        require(ref, f"TPS3808{model}DBVR", {"4": "RESET_CT" if ref == "U7" else None})
    require("C11", "47n", {"1": "RESET_CT", "2": "GND"})
    return {"shunt": "Q45", "gate": "RUN_OK", "series_ohm": 1000,
            "shunt_settling_allowance_us": 10, "open_ct_release_ms": 20, "reset_ct_nf": 47}


def solve_reapply(solve, case, dest, solver, template, values, caps, board):
    """Solve the loaded shutdown, then return power to the same discharged card."""
    indicator = read_indicator(board)
    if not indicator["shunt"]:
        raise ValueError("The reapplication test requires the hardware indicator interlock")
    reapply_s = .105
    for placeholder, fall_s in zip(("POWER", "RESET", "CLOCK"), case[-1]):
        pulse = f"PWL(0 1 {fall_s:.9g} 1 {fall_s + 1e-8:.9g} 0 {reapply_s} 0 {reapply_s + 1e-8} 1)"
        template = template.replace(f"@{placeholder}@", pulse)
    # TI TPS3808, sections 6.6 and 7.3.2. The three open CT pins use the nominal
    # 20 ms release and U7 has the CT-to-ground capacitor specified by the PCB.
    # Qualifying SENSE and MR charge the timer, a falling qualifier clears it.
    # This supplements the existing assertion propagation model on power return.
    template, n = re.subn(r"(?m)^\.subckt supervisor (.+)$",
                          rf".subckt supervisor \1 release={indicator['open_ct_release_ms']}m", template)
    if n != 1:
        raise ValueError("Missing supervisor in reapplication circuit")
    timer = """Bqual qualified 0 V=min(V(sdelay),V(mdelay))
Rcharge qualified timer 1k
Ctimer timer 0 {release/(0.693147*1000)}
Bclear timer qualified I=max(0,V(timer,qualified))/.01
Bpull od 0 I=V(od)*edge(.5-min(V(qualified),V(timer)),.002)/9"""
    template, n = re.subn(r"(?m)^Bpull od 0 .+$", lambda _: timer, template)
    if n != 1:
        raise ValueError("Missing supervisor output in reapplication circuit")
    t_reset = indicator["reset_ct_nf"] / 175 + .0005
    template = re.sub(r"(?m)^(Xsup7 .+)$", rf"\1 release={t_reset:.9g}", template)
    # The shutdown model's ideal instantaneous turn-on would produce a spurious
    # repeat undervoltage with the 100 uF load. Approximate the two specified
    # soft starts using a first-order ramp (typical times only). Keep the load
    # switch current flowing out of the protected 3.3 V source.
    load = """Btarget33 cmd33 0 V=V(protected)*edge(V(keep33)-.9,.03)
Rrise33 cmd33 slew33 1k
Crise33 slew33 0 .5u
Bload protected card33 I=max(min(V(protected,card33),V(slew33,card33)),0)*edge(V(keep33)-.9,.03)/.09"""
    buck = """Btarget18 cmd18 0 V=max(min(1.8,V(protected)-.025),0)*edge(V(en18)-.9,.025)
Rrise18 cmd18 slew18 1k
Crise18 slew18 0 .417u
Bdriven buck 0 V=V(slew18)"""
    template = re.sub(r"(?m)^Bload protected card33 .+$", lambda _: load, template)
    template = re.sub(r"(?m)^Bdriven buck 0 .+$", lambda _: buck, template)
    template = re.sub(r"(?m)^tran .+$", "tran 10u 460m 0 10u", template)
    result = solve("loaded_reapply", case, dest, solver, template, values, caps)
    # Validate power restoration independently, including the open-CT holdoff.
    with (dest / "loaded_reapply.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    quiet = [r for r in rows if reapply_s - .001 < float(r["time_s"]) < reapply_s + .012]
    if (not quiet or any(float(r["card18_v"]) >= .039 or float(r["card33_v"]) >= .039 for r in quiet)
            or float(rows[-1]["card18_v"]) < 1.65 or float(rows[-1]["card33_v"]) < 3
            or float(rows[-1]["perst_n_v"]) < 1.3):
        raise ValueError("Reapplication waveform failed its discharge, holdoff or power restoration checks")
    result.update(file="loaded_reapply.csv", power_rise_s=reapply_s + 5e-9,
                  startup_template_sha256=hashlib.sha256(template.encode("ascii")).hexdigest(),
                  supervisor_source="https://www.ti.com/lit/ds/symlink/tps3808.pdf",
                  switch_source="https://www.ti.com/lit/ds/symlink/tps22919.pdf",
                  buck_source="https://www.ti.com/lit/ds/symlink/tps62825.pdf")
    return result
