"""Trace the R9 PCIe differential nets from pad to pad in the EAGLE board XML."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import heapq
import itertools
import math
from pathlib import Path
import xml.etree.ElementTree as ET


BOARD = Path(__file__).resolve().parents[2] / "hardware/A7/Tomori-A7-R9.brd"
LAYERS = (1, 2, 3, 14, 15, 16)
# The first two contacts are the through-path ends. Additional contacts are ESD shunts.
# Limits are planar length-regression ceilings in mm for this artwork, not PCIe specifications.
PAIRS = {
    "UP_HOST_TX": ("J1.49 UP_GATE.2", "J1.47 UP_GATE.3", .001),
    "P0_TX": ("UP_GATE.34 SWITCH_IF.A10", "UP_GATE.33 SWITCH_IF.A9", .001),
    "SW_TX0": ("SWITCH_IF.C10 C30.1", "SWITCH_IF.C9 C31.1", .001),
    "P0_RX": ("C30.2 UP_GATE.32", "C31.2 UP_GATE.31", .055),
    "UP_HOST_RX": ("UP_GATE.6 J1.43", "UP_GATE.7 J1.41", .001),
    "UP_REFCLK": ("J1.55 SWITCH_IF.A6", "J1.53 SWITCH_IF.A5", .001),
    "SW_TX1": ("SWITCH_IF.C8 C32.1", "SWITCH_IF.C7 C33.1", .001),
    "CARD_RX": ("C32.2 J2.11 D4.1", "C33.2 J2.12 D3.2", .001),
    "CARD_TX": ("J2.15 C2.1 D1.2", "J2.14 C1.1 D2.1", .001),
    "SW_RX1": ("C2.2 SWITCH_IF.A8", "C1.2 SWITCH_IF.A7", .023),
    "DOWN_REFCLK": ("SWITCH_IF.A2 U11.7", "SWITCH_IF.A1 U11.8", .001),
    "REFCLK": ("U11.4 J2.7 D6.1", "U11.3 J2.8 D5.2", .007),
}


def xy(element, suffix=""):
    return tuple(float(element.attrib[key + suffix]) for key in "xy")


def rotate(p, degrees):
    radians = math.radians(degrees)
    c, s = math.cos(radians), math.sin(radians)
    return p[0] * c - p[1] * s, p[0] * s + p[1] * c


def closest(a, b, p):
    dx, dy = b[0] - a[0], b[1] - a[1]
    denom = dx * dx + dy * dy
    t = max(0., min(1., ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / denom)) if denom else 0.
    return a[0] + t * dx, a[1] + t * dy


def crossings(a, b, c, d):
    """Return centerline intersections, including the ends of collinear overlaps."""
    ab = (b[0] - a[0], b[1] - a[1])
    cd = (d[0] - c[0], d[1] - c[1])
    delta = (c[0] - a[0], c[1] - a[1])
    def cross(u, v):
        return u[0]*v[1] - u[1]*v[0]
    denom = cross(ab, cd)
    if abs(denom) > 1e-13:
        t, u = cross(delta, cd)/denom, cross(delta, ab)/denom
        if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
            yield (a[0] + t*ab[0], a[1] + t*ab[1])
    else:
        for p in (a, b, c, d):
            if math.dist(p, closest(a, b, p)) < 1e-8 and math.dist(p, closest(c, d, p)) < 1e-8:
                yield p


@dataclass
class Land:
    center: tuple
    layer: int
    angle: float
    half: tuple
    radius: float

    def gap(self, a, b):
        """Distance from the rounded rectangular land to a straight segment."""
        points = [rotate((p[0]-self.center[0], p[1]-self.center[1]), -self.angle) for p in (a, b)]
        x, y = (dim - self.radius for dim in self.half)
        def outside(p):
            return math.hypot(max(abs(p[0])-x, 0), max(abs(p[1])-y, 0))
        corners = [(-x,-y), (-x,y), (x,y), (x,-y)]
        if any(list(crossings(*points, c, d)) for c, d in zip(corners, corners[1:]+corners[:1])):
            return 0.
        distance = min(*(outside(p) for p in points), *(math.dist(p, closest(*points, p)) for p in corners))
        return max(0., distance - self.radius)


def lands(board):
    packages = {(lib.get("name"), pkg.get("name")): pkg for lib in board.findall("libraries/library")
                for pkg in lib.findall("packages/package")}
    result = {}
    for part in board.findall("elements/element"):
        orientation = part.get("rot", "R0")
        mirrored = "M" in orientation
        angle = float(orientation.split("R")[1])
        px, py = xy(part)
        for smd in packages[part.attrib["library"], part.attrib["package"]].findall("smd"):
            x, y = rotate(xy(smd), angle)
            center = (px - x if mirrored else px + x, py + y)
            layer = int(smd.attrib["layer"])
            half = tuple(float(smd.attrib[k])/2 for k in ("dx", "dy"))
            direction = angle + float(smd.get("rot", "R0").split("R")[1])
            name = part.attrib["name"] + "." + smd.attrib["name"]
            result[name] = Land(center, 17-layer if mirrored else layer, -direction if mirrored else direction,
                                half, min(half)*float(smd.get("roundness", 0))/100)
    return result


@dataclass
class Track:
    layer: int
    a: tuple
    b: tuple
    half_width: float
    joints: set


def node(layer, p):
    return (layer, round(p[0], 5), round(p[1], 5))


def trace(signal, contacts, pads):
    name = signal.attrib["name"]
    if any(child.tag not in {"contactref", "wire", "via"} for child in signal):
        raise ValueError(f"{name}: unsupported copper primitive on routed differential net")
    if Counter(contacts) != Counter(c.attrib["element"]+"."+c.attrib["pad"] for c in signal.findall("contactref")):
        raise ValueError(f"{name}: connector, switch, capacitor or ESD pad assignment changed")
    graph = defaultdict(dict)
    def link(a, b, length):
        if a != b:
            graph[a][b] = graph[b][a] = min(length, graph[a].get(b, math.inf))

    tracks = []
    for w in signal.findall("wire"):
        layer = int(w.attrib["layer"])
        if layer not in LAYERS or float(w.get("curve", 0)) or float(w.attrib["width"]) <= 0:
            raise ValueError(f"{name}: unsupported track geometry or non-copper layer")
        a, b = xy(w, "1"), xy(w, "2")
        tracks.append(Track(layer, a, b, float(w.attrib["width"])/2, {a,b}))
    for w, other in itertools.combinations(tracks, 2):
        if w.layer == other.layer:
            for p in crossings(w.a, w.b, other.a, other.b):
                w.joints.add(p)
                other.joints.add(p)
    vias = {}
    for i, v in enumerate(signal.findall("via")):
        pos = xy(v)
        if v.get("extent") != "1-16" or abs(float(v.attrib["drill"]) - .2) > 1e-7:
            raise ValueError(f"{name}: expected R9 through via with 0.20 mm drill")
        radius = float(v.attrib["diameter"])/2
        key = ("via", i)
        vias[key] = pos, radius
        for w in tracks:
            foot = closest(w.a, w.b, pos)
            gap = math.dist(foot, pos)
            if gap < radius + w.half_width - 1e-6:
                w.joints.add(foot)
                link(key, node(w.layer, foot), gap)
    for ref in contacts:
        land = pads[ref]
        for key, (pos, radius) in vias.items():
            if land.gap(pos, pos) < radius:
                link(ref, key, math.dist(land.center, pos))
        for w in tracks:
            if w.layer == land.layer and land.gap(w.a,w.b) < w.half_width - 1e-6:
                foot = closest(w.a,w.b,land.center)
                w.joints.add(foot)
                link(ref, node(w.layer, foot), math.dist(land.center, foot))
    for w in tracks:
        points = sorted(w.joints, key=lambda p: math.dist(w.a, p))
        for a, b in zip(points, points[1:]):
            link(node(w.layer,a), node(w.layer,b), math.dist(a,b))

    start, end = contacts[:2]
    cost, previous = {start: 0.}, {}
    count = itertools.count()
    queue = [(0., next(count), start)]
    while queue:
        distance, _, here = heapq.heappop(queue)
        if cost[here] != distance:
            continue
        for there, length in graph[here].items():
            candidate = distance + length
            if candidate < cost.get(there, math.inf):
                cost[there] = candidate
                previous[there] = here
                heapq.heappush(queue,(candidate, next(count), there))
    if not all(ref in cost for ref in contacts) or not (graph.keys() | vias.keys()) <= cost.keys():
        raise ValueError(f"{name}: disconnected copper, via or assigned pad along {start} to {end}")
    trail = []
    here = end
    while here != start:
        trail.append(here)
        here = previous[here]
    # Layer transitions along the through path exclude the shunt branch to its ESD diode.
    sequence = [pads[start].layer] + [p[0] for p in reversed(trail) if isinstance(p,tuple)
                                      and isinstance(p[0],int)] + [pads[end].layer]
    return cost[end], tuple(layer for layer, _ in itertools.groupby(sequence)), len(vias)


def check(board_file):
    board = ET.parse(board_file).find(".//board")
    pads = lands(board)
    nets = {n.attrib["name"]: n for n in board.findall("signals/signal")}
    parts = {p.attrib["name"]: p for p in board.findall("elements/element")}
    for name in ("C1", "C2", "C30", "C31", "C32", "C33"):
        if parts[name].get("value") != "220n" or parts[name].get("populate") == "no":
            raise ValueError(f"{name}: R9 series AC coupling requires a populated 220 nF capacitor")
    ground = {(c.attrib["element"], c.attrib["pad"]) for c in nets["GND"].findall("contactref")}
    for name, ground_pad in (("D1","1"), ("D2","2"), ("D3","1"), ("D4","2"), ("D5","1"), ("D6","2")):
        if (name,ground_pad) not in ground:
            raise ValueError(f"{name}.{ground_pad}: differential ESD shunt lost its ground contact")
    result = {}
    for pair, (positive, negative, limit) in PAIRS.items():
        p, n = (trace(nets[f"{pair}_{suffix}"], assignment.split(), pads)
                for suffix, assignment in (("P", positive), ("N", negative)))
        skew = abs(p[0]-n[0])
        if p[1:] != n[1:]:
            raise ValueError(f"{pair}: asymmetric layer sequence or via count: {p[1:]} / {n[1:]}")
        if skew > limit + 1e-7:
            raise ValueError(f"{pair}: {skew:.6f} mm planar skew exceeds {limit:.3f} mm R9 limit")
        result[pair] = (p, n)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path, nargs="?", default=BOARD)
    for name, (p, n) in check(parser.parse_args().board).items():
        print(f"{name}: P {p[0]:.6f}, N {n[0]:.6f}, skew {abs(p[0]-n[0]):.6f} mm; layers {p[1]}, {p[2]} vias/net")
