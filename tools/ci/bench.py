"""Read-only Linux R9 bench acceptance. The runner supplies its physical unit and card."""
import argparse
import json
from pathlib import Path
import re
import stat
import subprocess
import sys


CONFIG = Path("/etc/tomori-a7/bench.json")
BDF = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[01][0-9a-f]\.[0-7]")
PORTS = {1, 4, 5, 6, 7}
SWITCH = 0xC00812D8
MANAGED = (1 << 19) | (1 << 15) | (18 << 7) | 0x43


def require(condition, message):
    if not condition:
        raise ValueError(message)


def expectations(value):
    require(isinstance(value, dict) and set(value) == {"dsn", "card_model"},
            "The bench config must specify dsn and card_model")
    serial, card = value["dsn"], value["card_model"]
    require(isinstance(serial, str) and re.fullmatch("[0-9a-f]{16}", serial)
            and serial not in ("0000000000000000", "ffffffffffffffff", "08164896000012d8"),
            "A provisioned non-default unit serial is required")
    require(card is None or (isinstance(card, str) and card == card.strip() and
            0 < len(card) <= 40 and card.isascii() and card.isprintable()),
            "card_model must be null or the exact NVMe model")
    return serial, card


def read_config():
    # The device and card expectation comes from the bench, never from a PR or dispatch input.
    for component in (CONFIG, *CONFIG.parents):
        info = component.lstat()
        require(info.st_uid == 0 and not info.st_mode & 0o022 and
                (stat.S_ISREG(info.st_mode) if component == CONFIG else stat.S_ISDIR(info.st_mode)),
                "The bench config and its parent directories must be protected and root-owned")
    return expectations(json.loads(CONFIG.read_bytes()))


def field(file, offset, length):
    file.seek(offset)
    data = file.read(length)
    require(len(data) == length, "PCI configuration read was restricted or the device disappeared")
    return int.from_bytes(data, "little")


def capability(file):
    require(field(file, 0, 4) == SWITCH and field(file, 0xe, 1) & 0x7f == 1
            and field(file, 0xa, 2) == 0x0604 and field(file, 6, 2) & 0x10,
            "Expected a Diodes Type-1 PCI bridge")
    pos = field(file, 0x34, 1)
    seen = set()
    while 0x40 <= pos <= 0xfc and pos % 4 == 0 and pos not in seen:
        seen.add(pos)
        cap = field(file, pos, 2)
        if cap & 255 == 0x10:
            require(pos + 0x1c <= 0x100, "Malformed PCIe capability")
            return pos
        pos = cap >> 8
    raise ValueError("No standard PCIe capability")


def port(path):
    with (path / "config").open("rb", buffering=0) as f:
        cap = capability(f)
        flags, link = field(f, cap + 2, 2), field(f, cap + 12, 4)
        require(flags & 15 == 2 and link & 0xfff == 0x13, "Expected PCIe v2 capability, Gen3 x1 maximum")
        role = flags >> 4 & 15
        status = field(f, cap + 0x12, 2)
        require(status != 0xffff and not status & 0x0800, "PCIe link unreadable or training")
        number = link >> 24
        info = {"port": number, "role": role, "link": link, "status": status}
        if role == 5:
            require(number == 0 and not flags & 0x100 and field(f, 0x1a0, 2) == 3,
                    "Expected upstream port zero and its R9 DSN capability")
            info["dsn"] = f"{field(f, 0x1a4, 8):016x}"
        elif number == 1 and role == 6:
            require(flags & 0x100 and field(f, cap + 0x14, 4) == MANAGED,
                    "Incorrect P1 managed hotplug or 1.8 W slot configuration")
            info["off"] = bool(field(f, cap + 0x18, 2) & 0x0400)
            info["present"] = bool(field(f, cap + 0x1a, 2) & 0x0040)
        return info


def children(path):
    return sorted(p for p in path.iterdir() if BDF.fullmatch(p.name))


def negotiated(status):
    generation, width = status & 15, status >> 4 & 63
    require(generation in (1, 2, 3) and width == 1, "Unexpected negotiated speed or width")
    return generation


def snapshot(entries, serial, expected_card, sysroot=Path("/sys")):
    tree = (sysroot / "devices").resolve(strict=True)
    selected = []
    for row in entries:
        path = Path(row["location"]).resolve(strict=True)
        require(path.is_relative_to(tree) and BDF.fullmatch(path.name) and
                (sysroot / "bus/pci/devices" / path.name).resolve(strict=True) == path,
                "CLI location is not the enumerated Linux PCI function")
        up = port(path)
        if up.get("dsn") == serial:
            selected.append((path, up, row))
    require(len(selected) == 1, "The CLI must detect exactly one adapter with the configured unit DSN")
    path, up, row = selected[0]
    require(row["name"] == "Tomori microSD Express M.2" and row["identification"] == "layout"
            and row["models"] == ([] if expected_card is None else [expected_card]),
            "The CLI identity or card does not match the bench configuration")
    require(up["link"] & 0xff3c0fff == 0x00040013, "P0 advertisement mismatch")
    upstream_gen = negotiated(up["status"])
    ports = {}
    for child in children(path):
        p = port(child)
        number = p["port"]
        require(p["role"] == 6 and number in PORTS and number not in ports and
                p["link"] & 0xff3c0fff == ((number << 24) | 0x00380013),
                "Unexpected downstream port number, capability or role")
        ports[number] = (child, p)
    require(set(ports) == PORTS, "Missing R9 downstream ports")
    for number in PORTS - {1}:
        child, p = ports[number]
        require(not children(child) and not p["status"] & 0x2000, "An unwired downstream port is active")
    slot, p = ports[1]
    attached = children(slot)
    loaded = expected_card is not None
    require(p["off"] != loaded and p["present"] == loaded and
            bool(p["status"] & 0x2000) == loaded and len(attached) == int(loaded),
            "P1 physical presence, slot power, link or direct endpoint disagrees with the expected state")
    card_gen = None
    if loaded:
        endpoint = attached[0]
        require(int((endpoint / "class").read_text().strip(), 16) == 0x010802,
                "P1 child is not an NVMe controller")
        models = [p.read_text().strip() for p in (endpoint / "nvme").glob("nvme*/model")
                  if re.fullmatch(r"nvme\d+", p.parent.name)]
        require(models == [expected_card], "NVMe model reported by the P1 controller differs")
        card_gen = negotiated(p["status"])
    return {"bridge": path.name, "card_port": slot.name, "upstream_gen": upstream_gen,
            "card_gen": card_gen, "card_model": expected_card}


def run(cli):
    require(sys.platform == "linux", "The physical bench requires Linux PCI sysfs")
    serial, card = read_config()
    def sample():
        result = subprocess.run([str(cli.resolve(strict=True)), "list", "--json"], check=True,
                                capture_output=True, text=True, timeout=20)
        return snapshot(json.loads(result.stdout)["adapters"], serial, card)
    first = sample()
    require(first == sample(), "The adapter or card changed during read-only verification")
    return first


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tomorisdctl", type=Path)
    try:
        print(json.dumps(run(parser.parse_args().tomorisdctl), ensure_ascii=True))
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Physical bench failed: {error}")
