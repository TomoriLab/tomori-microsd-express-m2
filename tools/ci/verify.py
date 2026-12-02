"""Run the A7 CI suites locally. Each command is also a GitHub Actions entry point."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from check_board import check
from check_mechanical import check as check_mechanical
from check_pcie import check as check_pcie
from check_power import check as check_power

ROOT = Path(__file__).resolve().parents[2]
FW = Path("work/A7-routing/rust")
CLI = Path("tools/tomorisdctl")
BOARD = Path("hardware/A7/Tomori-A7-R11.brd")
HEX = FW / "dist/tomori-a7-attiny1616.hex"
EEPROM = FW.parent / "a7_eeprom_bench_only.bin"


def run(*args, **kwargs):
    args = list(map(str, args))
    print("+", subprocess.list2cmdline(args), flush=True)
    return subprocess.run(args, check=True, cwd=ROOT, **kwargs)


def software():
    for crate in (FW, FW / "field-boot", CLI):
        run("cargo", "test", "--locked", "--manifest-path", crate / "Cargo.toml")
    for directory in ("tools", "tools/ci", "tools/field_update", "tools/firmware_update", "simulation/hardware"):
        run(sys.executable, "-m", "unittest", "discover", "-v", "-s", directory)
    run("cargo", "build", "--release", "--locked", "--manifest-path", CLI / "Cargo.toml")
    exe = CLI / "target/release" / ("tomorisdctl.exe" if os.name == "nt" else "tomorisdctl")
    result = run(exe, "list", "--json", capture_output=True, text=True)
    if not isinstance(json.loads(result.stdout)["adapters"], list):
        raise RuntimeError("CLI adapter listing schema mismatch")


def board(path):
    check(path.with_suffix(".sch"), path)
    check_mechanical(path)
    print("PCIe P/N route metrics:", check_pcie(path))
    print("Power topology:", check_power(path))
    with tempfile.TemporaryDirectory() as folder:
        generator = Path(folder) / "make_eeprom.py"
        shutil.copyfile(ROOT / EEPROM.parent / generator.name, generator)
        run(sys.executable, generator)
        if (generator.parent / EEPROM.name).read_bytes() != (ROOT / EEPROM).read_bytes():
            raise RuntimeError("bench EEPROM differs from generator output")


def avr():
    run("pwsh", "-NoProfile", "-File", FW / "build.ps1")
    run("pwsh", "-NoProfile", "-File", FW / "field-boot/build.ps1", "-ValidationBaseline")
    run("node", FW / "src/tests/watchdog_timing.cjs", HEX, EEPROM)
    run("node", FW / "field-boot/tests/target.cjs", "normal", "bad-app", "blank-key", "alias",
        "low-supply", "update", "resume", "real-update")
    run("cargo", "build", "--release", "--locked", "--manifest-path", CLI / "Cargo.toml")
    executable = CLI / "target/release" / ("tomorisdctl.exe" if os.name == "nt" else "tomorisdctl")
    run(sys.executable, "simulation/field_update/replay.py", "--updater-cli", executable, "--avr-recovery")


def analog(output, board_path):
    waves = output / "waveforms"
    results = output / "cosim"
    run(sys.executable, "simulation/hardware/run.py", waves, "--board", board_path)
    run("node", "simulation/hardware/firmware_cosim.cjs", waves, results)
    summary = json.loads((results / "cosim-summary.json").read_text())
    cases = {case["name"]: case for case in summary["cases"]}
    commanded = {"ack_clean", "ack_loaded", "ack_fast", "ack_slow_i2c"}
    if set(cases) != commanded | {"host_denied", "brownout"}:
        raise ValueError("incomplete circuit/firmware scenario coverage")
    for name in commanded:
        case = cases[name]
        edges = case["analog_edges_ms"]
        if not (case["host_off_ms"] <= edges["reset_low"] <= edges["isolated"]
                < edges["rail18_low"] < edges["rail33_low"]):
            raise ValueError(f"{name}: commanded shutdown sequencing failed")
    sweeps = summary["phase_sweep"]
    if ({s["name"] for s in sweeps} != commanded or len(sweeps) != len(commanded)
            or any(s["phases"] != 17 or s["unsafe_rises"] for s in sweeps)):
        raise ValueError("phase sweep incomplete or premature SAFE indication")
    if any(cases[name]["safe_led_ms"] is not None for name in ("host_denied", "brownout")):
        raise ValueError("SAFE LED asserted without host authorization")
    if not any(s["qualified"] > 0 for s in sweeps):
        raise ValueError("SAFE LED never asserted in the commanded-removal sweep")
    brownout = cases["brownout"]["analog_edges_ms"]
    print("Brownout rail crossings (ms):", brownout["rail18_low"], brownout["rail33_low"])
    run(sys.executable, "simulation/hardware/run.py", output / "fault-waveforms", "--suite", "faults", "--board", board_path)
    run("node", "simulation/hardware/firmware_cosim.cjs", output / "fault-waveforms", output / "fault-cosim", "faults")
    operator = output / "operator"
    run("node", "simulation/hardware/firmware_cosim.cjs", waves, operator, "operator",
        "--fault-waves", output / "fault-waveforms")
    proposal = operator / "witness-proposal.json"
    if "shutdown_template_sha256" in json.loads((waves / "analog-manifest.json").read_text()):
        proposal.unlink(missing_ok=True)
    else:
        run(sys.executable, "simulation/hardware/sequence_witness.py", output, "--output", proposal)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=["software", "board", "avr", "analog"])
    parser.add_argument("--output", type=Path, default=ROOT / "outputs/ci")
    parser.add_argument("--board", type=Path, default=ROOT / BOARD)
    args = parser.parse_args()
    os.environ.setdefault("PYTHON", sys.executable)
    if args.suite == "analog":
        analog(args.output.resolve(), args.board.resolve())
    elif args.suite == "board":
        board(args.board.resolve())
    else:
        {"software": software, "avr": avr}[args.suite]()


if __name__ == "__main__":
    main()
