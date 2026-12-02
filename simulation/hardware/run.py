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
if __package__:
    from .board_model import read_board
    from .scenarios import FAULT_SCENARIOS, SCENARIOS
else:
    from board_model import read_board
    from scenarios import FAULT_SCENARIOS, SCENARIOS


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
COLUMNS = ("time_s input_v protected_v ctrl_hold_v host_power_on slot_perst_cmd "
           "slot_clk_cmd perst_n_v refclk_enable_v refclk_isolated card18_v "
           "card33_v keep33_v input_current_a comparator_out_v discharge_reference_v").split()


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
                    "BUCKEN":"V(protected)" if name == "buck_stuck_on" else "V(en18)",
                    "SWITCHEN":"V(protected)" if name == "switch33_stuck_on" else "V(keep33)",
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
    parser.add_argument("--suite", choices=("eject", "faults"), default="eject")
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
    cases = FAULT_SCENARIOS if args.suite == "faults" else SCENARIOS
    for name,case in cases.items():
        report["scenarios"][name]=solve(name,case,dest,solver,template.read_text(),values,caps)
        print(f"{name}: {report['scenarios'][name]['rows']} samples",flush=True)
    (dest/"analog-manifest.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")


if __name__ == "__main__":
    main()
