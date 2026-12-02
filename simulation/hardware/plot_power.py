"""Plot the R9 card rail transients from the ngspice CSVs in physical units."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D


def plot(input_dir, destination):
    cases = [
        ("clean_eject", "Nominal card removal", 1.4),
        ("loaded_eject", "Higher capacitance and load", 8.0),
        ("fast_eject", "Low-capacitance card removal", 0.55),
        ("brownout", "Input supply collapse", 8.0),
    ]
    rail18, rail33, input_color = "#0075a2", "#be551e", "#575b63"
    figure, axes = plt.subplots(2, 2, figsize=(10, 6.5), layout="constrained")
    for ax, (name, title, end_ms) in zip(axes.flat, cases):
        with (input_dir / (name + ".csv")).open(newline="") as f:
            rows = list(csv.DictReader(f))
        times = [1000 * float(row["time_s"]) - 5.0 for row in rows]
        cols = [("card33_v", rail33, "-"), ("card18_v", rail18, "-")]
        if name == "brownout":
            cols.append(("input_v", input_color, "--"))
        for column, color, style in cols:
            ax.plot(times, [float(row[column]) for row in rows],
                    color=color, ls=style, lw=2 if style == "-" else 1.2)
        ax.axhline(8 * 5 / 1024, ls=":", lw=1, color="0.3")
        ax.axvline(0, ls=":", lw=0.8, color="0.5")
        ax.set(xlim=(-0.06 * end_ms, end_ms), ylim=(-0.09, 3.65),
               title=title, xlabel="Time from stimulus (ms)", ylabel="Voltage (V)")
        ax.grid(axis="y", lw=0.5, alpha=0.3)
        ax.spines[["top", "right"]].set_visible(False)
    figure.suptitle("A7 R9  |  Simulated card power", fontsize=17)
    legend = [
        Line2D([], [], color=rail33, label="3.3 V card rail", lw=2),
        Line2D([], [], color=rail18, label="1.8 V card rail", lw=2),
        Line2D([], [], color=input_color, label="M.2 input (brownout)", ls="--"),
        Line2D([], [], color="0.3", label="ADC discharge threshold (39 mV)", ls=":"),
    ]
    figure.legend(handles=legend, loc="outside lower center", ncols=2, frameon=False)
    destination.parent.mkdir(exist_ok=True, parents=True)
    figure.savefig(destination, dpi=180)
    plt.close(figure)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_dir", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    plot(args.input_dir, args.destination)
