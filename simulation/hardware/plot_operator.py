"""Render operator actions and LED timing from completed co-simulation trials."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


def timeline(axis, trial, reference, labels, title):
    times = {event["event"]: event["time_ms"] for event in trial["events"]}
    axis.set_title(title, loc="left", fontsize=12, pad=12)
    axis.set_xlabel("Time from " + reference.replace("_", " ") + " (ms)")
    observed = [(label, times[event] - times[reference]) for event, label in labels if event in times]
    axis.set_yticks(range(len(observed)), [label for label, _ in observed])
    axis.invert_yaxis()
    for idx, (_, value) in enumerate(observed):
        axis.hlines(idx, 0, value, color="#a8b9b5")
        axis.scatter(value, idx, s=45, color="#175a52", zorder=3)
        axis.annotate(f"{value:.1f}", (value, idx), xytext=(7, 0), textcoords="offset points", va="center")
    span = max((value for _, value in observed), default=1)
    axis.set_xlim(-span * .05, span * 1.22 + .2)
    axis.margins(y=.18)
    axis.grid(axis="x", color="#d9dedc", linewidth=.6)


def plot(source, destination):
    report = json.loads(source.read_bytes())
    fig = plt.figure(figsize=(12.4, 6.4), layout="constrained")
    grid = fig.add_gridspec(2, 2, height_ratios=[1.0, 1.25])
    axis = fig.add_subplot(grid[0, :])
    groups = {"ack_clean": "Nominal load", "ack_loaded": "Heavy load",
              "ack_fast": "Fast discharge", "ack_slow_i2c": "Stretched I²C"}
    palette = {"replaced": "#197363", "waited": "#d2d8d6", "incomplete": "#b94d38", "cancelled": "#ca8748"}
    for row, name in enumerate(groups):
        trials = sorted((t for t in report["trials"] if t["kind"] == "phase" and t["scenario"] == name),
                        key=lambda trial: trial["phase_offset_ms"])
        axis.scatter(range(len(trials)), [row] * len(trials), marker="s", s=120,
                     color=[palette[t["outcome"]] for t in trials])
    axis.set_yticks(range(len(groups)), groups.values())
    axis.set_xticks(range(17))
    axis.set_xlim(-.5, 16.5)
    axis.set_ylim(3.6, -.65)
    axis.set_xlabel("Host command phase index (0.5 ms per step, 1.0 ms for stretched I²C)")
    count = sum(t["kind"] == "phase" for t in report["trials"])
    axis.set_title(f"Card exchange across {count} command timings", loc="left", fontsize=14, fontweight="bold")
    shown = {t["outcome"] for t in report["trials"] if t["kind"] == "phase"}
    handles = [Line2D([], [], linestyle="none", marker="s", color=c, label=k.capitalize())
               for k, c in palette.items() if k in shown]
    axis.legend(handles=handles, loc="lower right", bbox_to_anchor=(1, 1.01), ncol=len(handles), frameon=False)
    normal = next((t for t in report["trials"] if t["kind"] == "phase" and t["outcome"] == "replaced"), None)
    if normal:
        timeline(fig.add_subplot(grid[1, 0]), normal, "host_slot_off",
                 [("analog_rail33_low", "Final rail low"), ("safe_led_rise", "SAFE lit"),
                  ("user_removed", "Card pulled"), ("safe_led_fall", "SAFE cleared"),
                  ("user_inserted", "Card inserted"), ("mcu_slot_present", "Presence read")],
                 f"Completed exchange · {groups[normal['scenario']]} · +{normal['phase_offset_ms']:g} ms phase")
    late, = report["challenges"]
    if any(e["event"] == "host_withdraws_off" for e in late["events"]):
        timeline(fig.add_subplot(grid[1, 1]), late, "host_withdraws_off",
                 [("host_withdraws_off", "OFF withdrawn"), ("user_removed", "Card pulled"),
                  ("safe_led_fall", "SAFE cleared"), ("user_cancelled", "Pull cancelled")],
                 "Host withdraws OFF 1 ms before the planned pull")
    for panel in fig.axes:
        panel.spines[["top", "right", "left"]].set_visible(False)
        panel.tick_params(axis="y", length=0)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(destination, dpi=145, metadata={"Board SHA256": report["board_sha256"]})
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    plot(args.report, args.destination)
