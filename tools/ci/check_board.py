"""Compare R9 schematic pin-to-pad mappings, board nets and populated footprints."""
from collections import Counter
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


def check(schematic, board):
    sch = ET.parse(schematic).find(".//schematic")
    pcb = ET.parse(board).find(".//board")
    devices = {
        (lib.get("name"), group.get("name"), device.get("name")): device
        for lib in sch.findall("libraries/library")
        for group in lib.findall("devicesets/deviceset")
        for device in group.findall("devices/device")
    }
    pins = {}
    parts = {}
    for part in sch.findall("parts/part"):
        name = part.attrib["name"]
        dev = devices[tuple(part.attrib[key] for key in ("library", "deviceset", "device"))]
        parts[name] = (part.get("value"), dev.attrib["package"])
        for pin in dev.findall("connects/connect"):
            pins[name, pin.get("gate"), pin.get("pin")] = pin.attrib["pad"].split()
    placed = {p.attrib["name"]: (p.get("value"), p.get("package"))
              for p in pcb.findall("elements/element")}
    if placed != parts or not placed:
        changed = sorted(name for name in parts.keys() | placed.keys() if parts.get(name) != placed.get(name))
        raise ValueError(f"schematic/PCB part or footprint mismatch: {changed}")
    expected = Counter()
    for net in sch.findall("sheets/sheet/nets/net"):
        for pin in net.findall("segment/pinref"):
            key = tuple(pin.attrib[k] for k in ("part", "gate", "pin"))
            for pad in pins[key]:
                expected[net.attrib["name"], key[0], pad] += 1
    actual = Counter((net.attrib["name"], pin.attrib["element"], pin.attrib["pad"])
                     for net in pcb.findall("signals/signal") for pin in net.findall("contactref"))
    if not expected or expected != actual:
        raise ValueError(f"net/pad mismatch: missing {list((expected-actual).items())[:8]}, extra {list((actual-expected).items())[:8]}")
    setup = pcb.find("designrules/param[@name='layerSetup']")
    if setup is None or setup.get("value") != "(1*2+3*14+15*16)":
        raise ValueError("R9 six-layer stack definition changed")
    print(f"{len(parts)} component footprints and {sum(actual.values())} net-to-pad connections match")


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:]))
