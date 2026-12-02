"""Solve the Tomori A7 R9 shutdown circuit using ngspice, starting powered."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
COLUMNS = ("time_s input_v protected_v ctrl_hold_v host_power_on slot_perst_cmd "
           "slot_clk_cmd perst_n_v refclk_enable_v refclk_isolated card18_v "
           "card33_v keep33_v input_current_a").split()
SCENARIOS = {
    # Capacitance additional to the R9 board, equivalent running card load,
    # board MLCC effective/marked ratio, buck discharge current at 0.4 V,
    # comparator offset, and power / reset / clock command falling edge times.
    # All times in seconds, all other values in SI units.
    "clean_eject":  ((4.7e-6, 4.7e-6), (100., 100.), .8, .2, 0., (.005, .005, .005)),
    "loaded_eject": ((47e-6, 100e-6),  (12., 22.), 1., .075, -.012, (.005, .00506, .00508)),
    "fast_eject":   ((.1e-6, .47e-6),  (20., 33.), .65, .4, .012, (.005, .005, .005)),
    "brownout":     ((4.7e-6, 4.7e-6), (100., 100.), .8, .2, 0., (None, None, None)),
}
RAILS = {"cm2": "M2_3V3", "cprotected": "V3V3", "chold": "CTRL_HOLD",
         "cboard18": "CARD_1V8", "cboard33": "CARD_3V3"}


def engineering(value):
    match = re.match(r"^(\d+(?:\.\d+)?)([Rknup]?)", value)
    if not match:
        raise ValueError(f"Unsupported CAD value {value!r}")
    scale = {"": 1, "R": 1, "k": 1e3, "n": 1e-9, "u": 1e-6, "p": 1e-12}
    return float(match[1]) * scale[match[2]]


def read_board(path):
    board = ET.parse(path).find(".//board")
    parts = {e.get("name"): e.get("value") for e in board.findall("elements/element")}
    nets = {r: {} for r in parts}
    for signal in board.findall("signals/signal"):
        for p in signal.findall("contactref"):
            nets[p.get("element")][p.get("pad")] = signal.get("name")
    # Keep any wiring or component revision that changes this topology from
    # silently using an outdated model.
    required = {
        "U47": ("TPS259474L", {"5":"M2_3V3","6":"V3V3"}),
        "U14": ("LM66100", {"1":"V3V3","3":"CTRL_HOLD","6":"CTRL_HOLD","5":"GND"}),
        "U4": ("TPS22919", {"1":"V3V3","3":"KEEP33","5":"CARD_3V3","6":"CARD_3V3"}),
        "U1": ("TPS6282518", {"1":"EN18","3":"CARD_1V8","5":"CARD_BUCK_SW","6":"V3V3"}),
        "U11": ("TMUX136", {"3":"REFCLK_N","4":"REFCLK_P","5":"GND","7":"DOWN_REFCLK_P","8":"DOWN_REFCLK_N","9":"CLK_VALID","10":"CTRL_HOLD"}),
        "U15": ("TLV3012", {"3":"CARD_1V8","4":"DISCH_REF","5":"REF1242","1":"ABOVE_DISCH","6":"CTRL_HOLD"}),
        "U16": ("SN74LVC1G332", {"1":"EN33","6":"EN18","3":"ABOVE_DISCH","4":"KEEP33"}),
        "U3": ("TPS3808G33", {"5":"M2_3V3","3":"RUN_OK","1":"EN33"}),
        "U5": ("TPS3808G33", {"5":"CARD_3V3","3":"ALLOW18","1":"EN18"}),
        "U7": ("TPS3808G18", {"5":"CARD_1V8","3":"EN18","1":"PERST_L"}),
        "U12": ("TPS3808G18", {"5":"CARD_1V8","3":"CLK_RELEASE_OK","1":"CLK_VALID"}),
        "U17": ("SN74LVC2G17", {"1":"RESET_GUARD","6":"ALLOWCLK","3":"CLK_GUARD","4":"ALLOW18"}),
        "U42": ("SN74LV1T08", {"1":"HP_PWR_CMD","2":"PRESENT_FILTER_IN","4":"RUN_OK"}),
        "U48": ("SN74LV1T08", {"1":"SLOT_PERST_L","2":"HP_CLK_CMD","4":"CARD_RESET_PERMISSION"}),
        "U49": ("SN74LV1T08", {"1":"HP_CLK_CMD","4":"CLK_CMD_3V3"}),
        "U50": ("SN74LVC1G17", {"2":"CLK_CMD_RC","4":"CLK_CMD_GUARD"}),
        "U51": ("SN74LV1T08", {"1":"ALLOWCLK","2":"CLK_CMD_GUARD","4":"CLK_RELEASE_OK"}),
        "U8": ("SN74LVC1G07", {"2":"CARD_RESET_PERMISSION","4":"PERST_L"}),
        "U10": ("SN74LVC1G07", {"2":"EN33","4":"PERST_L"}),
        "L1": ("TFM201610ALM-R47", {"1":"CARD_BUCK_SW","2":"CARD_1V8"}),
    }
    for ref, (part, pins) in required.items():
        if not parts[ref].startswith(part) or not pins.items() <= nets[ref].items():
            raise ValueError(f"{ref} no longer matches the modeled R9 device or topology")
    edges = {
        "R2":"CTRL_HOLD EN33", "R3":"V3V3 EN18", "R4":"CARD_1V8 PERST_L",
        "R10":"CARD_1V8 GND", "R11":"CARD_1V8 CLK_VALID", "R12":"CLK_VALID GND",
        "R13":"EN33 RESET_GUARD", "R14":"ALLOWCLK CLK_GUARD",
        "R15":"REF1242 DISCH_REF", "R16":"DISCH_REF GND",
        "C21":"RESET_GUARD GND", "C22":"CLK_GUARD GND", "C62":"CLK_CMD_RC GND",
        "R66":"CLK_CMD_3V3 CLK_CMD_RC", "R44":"CARD_1V8 ADC_CARD18",
        "R45":"ADC_CARD18 GND", "R46":"CARD_3V3 ADC_CARD33", "R47":"ADC_CARD33 GND",
    }
    values = {}
    for ref, endpoints in edges.items():
        if set(nets[ref].values()) != set(endpoints.split()):
            raise ValueError(f"{ref} rail/control endpoints changed")
        values[ref] = engineering(parts[ref])
    values["RAD18"] = values["R44"] + values["R45"]
    values["RAD33"] = values["R46"] + values["R47"]
    capacitors = {param: {r: engineering(parts[r]) for r, pins in nets.items()
                          if re.fullmatch("C[0-9]+", r) and set(pins.values()) == {net, "GND"}}
                  for param, net in RAILS.items()}
    return values, capacitors


def find_solver():
    for name in ("ngspice", "ngspice_con"):
        if command := shutil.which(name):
            return Path(command)
    installs = Path(os.environ.get("LOCALAPPDATA", "")) / "Autodesk/webdeploy/production"
    return next(installs.glob("*/Applications/Electron/LibEagle/ngspice/bin/ngspice_con.exe"), None)


def fall(t):
    return "DC 1" if t is None else f"PWL(0 1 {t:.9g} 1 {t+1e-8:.9g} 0)"


def solve(name, case, dest, solver, template, values, caps):
    (c18,c33), (r18,r33), factor, idis, vos, cmds = case
    params = dict(rsource=.10, base_ohm=12, rcb_tau=.217e-6, lout=.47e-6,
                  ccard18=c18, ccard33=c33, load18=r18, load33=r33, idis=idis, vos=vos)
    params.update({rail: sum(parts.values()) * factor for rail, parts in caps.items()})
    params_text = ".param " + " ".join(f"{k}={v:.12g}" for k,v in params.items())
    replacements = {"PARAMS":params_text, **dict(zip(("POWER","RESET","CLOCK"),map(fall,cmds))),
                    "INPUT":"PWL(0 3.3 5m 3.3 5.005m 0)" if name == "brownout" else "DC 3.3",
                    **{k:f"{v:.12g}" for k,v in values.items()}}
    expanded = re.sub(r"@([A-Z0-9]+)@", lambda m:replacements[m[1]], template)
    with tempfile.TemporaryDirectory(prefix="tomori-circuit-") as tmp:
        cwd = Path(tmp)
        (cwd/"slot.cir").write_text(expanded, encoding="ascii")
        proc = subprocess.run([str(solver), "-b", "-o", "solver.log", "slot.cir"],
                              cwd=cwd,capture_output=True,timeout=90)
        log = (cwd/"solver.log").read_text(errors="replace") if (cwd/"solver.log").exists() else ""
        if proc.returncode or not (cwd/"waveform.txt").is_file() or "simulation(s) aborted" in log.lower():
            raise RuntimeError(f"{name}: ngspice failed: {log[-5000:]} {proc.stderr[-1000:]}")
        with (cwd/"waveform.txt").open() as src:
            rows = [list(map(float, line.split())) for line in src if line.strip()]
        if (not rows or rows[-1][0] < .029999 or rows[0][0] > .00001 or
            any(len(r)!=len(COLUMNS) or not all(map(math.isfinite,r)) for r in rows) or
            any(b[0] <= a[0] for a,b in zip(rows,rows[1:])) or
            not (rows[0][10] > 1.65 and rows[0][11] > 3. and rows[0][9]==0)):
            raise RuntimeError(f"{name}: invalid or incomplete operating point/transient. {log[-2500:]}")
    out = dest / (name+".csv")
    with out.open("w",newline="") as fp:
        writer=csv.writer(fp,lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    return {"rows":len(rows),"sha256":hashlib.sha256(out.read_bytes()).hexdigest(),
            "parameters_si":params,"command_fall_times_s":dict(zip(("power","reset","clock"),cmds))}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir",type=Path)
    parser.add_argument("--board",type=Path,default=ROOT/"hardware/A7/Tomori-A7-R9.brd")
    parser.add_argument("--ngspice",type=Path)
    args=parser.parse_args()
    solver=args.ngspice or find_solver()
    if not solver:
        parser.error("ngspice missing: supply --ngspice <executable>")
    solver=solver.resolve()
    dest=args.output_dir.resolve()
    dest.mkdir(parents=True,exist_ok=True)
    template=HERE/"r9_slot.cir"
    values,caps=read_board(args.board)
    version=subprocess.run([str(solver),"--version"],capture_output=True,text=True,timeout=10)
    report={"solver":(version.stdout+version.stderr).strip(),"board_sha256":hashlib.sha256(args.board.read_bytes()).hexdigest(),
            "template_sha256":hashlib.sha256(template.read_bytes()).hexdigest(),"design_values_si":values,
            "nominal_capacitors_f":caps,"scenarios":{}}
    for name,case in SCENARIOS.items():
        report["scenarios"][name]=solve(name,case,dest,solver,template.read_text(),values,caps)
        print(f"{name}: {report['scenarios'][name]['rows']} samples",flush=True)
    (dest/"analog-manifest.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")


if __name__ == "__main__":
    main()
