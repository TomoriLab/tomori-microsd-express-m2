"""Check switch strap resistors and the upstream CLKREQ# voltage domain."""
import argparse
from pathlib import Path
import re

from check_power import load_board


def check_straps(board_path):
    # DS43484 Rev 5-2 sections 3.2, 3.6 and 3.7 give the external strap values
    # and JTAG termination when the boundary scan interface is unused.
    parts, pins = load_board(board_path)
    required = {
        "E1": ("PM_L11_EN_L", {("GND", 330), ("SW_1V8_AON", 5100)}),
        "E2": ("TEST", {("GND", 330)}),
        "H10": ("TMS", {("GND", 330)}),
        "J9": ("TRST_L", {("GND", 330)}),
    }
    issues = []
    for ball, (name, valid) in required.items():
        signal = pins.get(f"SWITCH_IF.{ball}")
        endpoints = [pin for pin, net in pins.items() if net == signal]
        biases = []
        for pin in endpoints:
            ref, pad = pin.split(".", 1)
            if not re.fullmatch(r"R[0-9_][A-Za-z0-9_]*", ref) or pad not in ("1", "2"):
                continue
            part = parts[ref]
            value = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(R|k|Ω)?(?:\s+.*)?",
                                 part.get("value", ""), re.I)
            if value and part.get("populate", "yes") != "no":
                other = pins.get(f"{ref}.{'2' if pad == '1' else '1'}")
                resistance = float(value[1]) * (1000 if (value[2] or "").lower() == "k" else 1)
                biases.append((other, resistance))
        if not signal or signal in ("GND", "SW_1V8_AON") or len(biases) != 1 or biases[0] not in valid:
            issues.append(f"SWITCH_IF.{ball} ({name}) has no single specified pull resistor")
    if issues:
        raise ValueError("; ".join(issues))


def check_clkreq_isolation(board_path):
    # DS43484 sections 3.4 and 12.1. An open-drain GPIO still sees the
    # external high level on its package ball while the driver is released.
    _, pins = load_board(board_path)
    connector = pins.get("J1.52")
    switch = pins.get("SWITCH_IF.E3")
    if not connector or not switch:
        raise ValueError("upstream CLKREQ# contact or switch ball E3 is unconnected")
    if connector == switch:
        raise ValueError("M.2 J1.52 is wired directly to SWITCH_IF.E3; a 3.3 V pull-up "
                         "exceeds the 2.75 V digital-I/O absolute maximum")
    if any(sum(net == signal for net in pins.values()) < 2 for signal in (connector, switch)):
        raise ValueError("upstream CLKREQ# has a dangling connector-side or switch-side net")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    args = parser.parse_args()
    for check in (check_straps, check_clkreq_isolation):
        check(args.board)
