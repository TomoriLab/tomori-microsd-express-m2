"""Check the R10 front recovery pads and their copper paths in the Fusion board."""
import argparse
from collections import defaultdict
import math
from pathlib import Path
import xml.etree.ElementTree as ET

from check_pcie import LAYERS, lands, node, trace, xy


BOARD = Path(__file__).resolve().parents[2] / "hardware/A7/Tomori-A7-R10.brd"
CONTACTS = (("VTREF", "SERVICE_VREF"), ("GND", "GND"), ("UPDI", "SERVICE_UPDI"))


def has_centerline_path(signal, pads, start, end):
    """Follow explicit copper centers on shared rails, without assuming polygon connectivity."""
    graph = defaultdict(set)
    endpoints = defaultdict(set)

    def terminal(layer, point):
        endpoints[layer].add(point)
        return node(layer, point)

    def join(a, b):
        graph[a].add(b)
        graph[b].add(a)

    for wire in signal.findall("wire"):
        layer = int(wire.attrib["layer"])
        if layer in LAYERS and float(wire.attrib["width"]) > 0:
            join(terminal(layer, xy(wire, "1")), terminal(layer, xy(wire, "2")))
    for via in signal.findall("via"):
        first, last = map(int, via.attrib["extent"].split("-"))
        for layer in LAYERS:
            if first <= layer <= last:
                join(terminal(first, xy(via)), terminal(layer, xy(via)))
    for contact in signal.findall("contactref"):
        name = f"{contact.attrib['element']}.{contact.attrib['pad']}"
        land = pads[name]
        center = node(land.layer, land.center)
        if center not in graph:
            # Fusion stores rotated land centers on a 1/320000 mm grid. Its
            # transform can differ from the ideal center by one unit per axis.
            for point in endpoints[land.layer]:
                if all(abs(a - b) <= 1 / 320000 + 1e-12 for a, b in zip(point, land.center)):
                    join(name, node(land.layer, point))
        join(name, center)
    seen = {start}
    pending = [start]
    while pending:
        here = pending.pop()
        if here == end:
            return True
        unseen = graph[here] - seen
        pending.extend(unseen)
        seen.update(unseen)
    return False


def check(board_file=BOARD):
    board = ET.parse(board_file).find(".//board")
    elements = board.find("elements")
    port = elements.find("element[@name='JDBG']")
    if port is None:
        raise ValueError("JDBG recovery port is missing")
    package = board.find(f"libraries/library[@name='{port.attrib['library']}']"
                         f"/packages/package[@name='{port.attrib['package']}']")
    pads = lands(board)
    signals = {signal.attrib["name"]: signal for signal in board.findall("signals/signal")}
    if len(package.findall("smd")) != len(CONTACTS):
        raise ValueError("JDBG must have exactly three exposed contacts")
    for index, (legend, signal) in enumerate(CONTACTS, 1):
        contact = package.find(f"smd[@name='{index}']")
        land = pads[f"JDBG.{index}"]
        if (land.layer != 1 or land.half != (.5, .5) or land.radius != .5
                or contact.get("stop", "yes") != "yes" or contact.get("cream") != "no"
                or math.dist(land.center, (1.3 + (index-1)*2.5, 78.6)) > .001):
            raise ValueError(f"JDBG.{index}: unmasked front 1 mm no-paste pad or fixture position changed")
        labels = [label for label in board.findall("plain/text[@layer='21']") if label.text == legend]
        if len(labels) != 1 or math.dist(xy(labels[0]), (land.center[0]-.85, 77.05)) > .25:
            raise ValueError(f"JDBG.{index}: front {legend} pad identification is missing or misplaced")
        if signals[signal].find(f"contactref[@element='JDBG'][@pad='{index}']") is None:
            raise ValueError(f"JDBG.{index}: expected {signal}")
    resistor = elements.find("element[@name='R79']")
    if resistor is None or resistor.get("value") != "10k" or resistor.get("populate") == "no":
        raise ValueError("VTREF needs populated 10 kΩ R79")
    # These private nets must carry only the two endpoints. An unexpected clamp on
    # PA0 or branch on the sense lead changes the fixture's electrical interface.
    for signal, endpoints in (("SERVICE_UPDI", ["JDBG.3", "U40.19"]),
                              ("SERVICE_VREF", ["JDBG.1", "R79.2"]),
                              ("PHY_RESREF", ["SWITCH_IF.C6", "R78.1"])):
        trace(signals[signal], endpoints, pads)
    for signal, start, end in (("V3V3", "R79.1", "U40.4"), ("GND", "JDBG.2", "J2.S00"),
                               ("GND", "R78.2", "U8.3")):
        if not has_centerline_path(signals[signal], pads, start, end):
            raise ValueError(f"{signal}: no continuous copper between {start} and {end}")
    return "JDBG front pad geometry, legends, PA0, ground, resistor-limited VTREF sense and RESREF copper passed"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path, nargs="?", default=BOARD)
    print(check(parser.parse_args().board))
