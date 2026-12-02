"""Check nominal R9 board-edge, mating-contact and user-interface geometry in mm."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import math
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


# Coordinates follow the R9 board datum: the insertion end is y=0.
OUTLINE = ((0, 80), (0, 4), (1.075, 4), (1.075, 0), (4.275, 0),
           (4.275, 3.4), (5.475, 3.4), (5.475, 0), (20.925, 0),
           (20.925, 4), (22, 4), (22, 80), (12.75, 80), (9.25, 80))
ARC_STARTS = {(4.275, 3.4), (12.75, 80)}
MOUNT_KEEPOUT = (7.5, 76.5, 14.5, 79.99)
# Fusion 2707.1.23 re-tessellates the unchanged R9 mounting mask on export.
# These are all straight contour segments of the R9 source and its native export.
MOUNT_MASK_CONTOURS = {
    "7487d5c77458ac667b97a6cb0c7cec0e8d820a56c20a1fd726517448760aafa1",
    "c4da2d978d9647af6b59c46ecd64783b76e41769412c5bc73dae44b1faf11e58",
}
FINGERS = set(range(1, 59)) | set(range(67, 76))
SOCKET_ZONES = {(-6, .45, 6, 1.35), (-6.75, 1.35, 6.75, 4.15),
                (-6, 4.15, 6, 6.85), (-6.75, 6.85, 6.75, 11.35),
                (-6, 11.35, 6, 12.65)}


def values(node, *attributes):
    return tuple(float(node.attrib[key]) for key in attributes)


def edge(start, end, sweep):
    return (start, end, sweep) if start < end else (end, start, -sweep)


def mount_mask_contour(polygon):
    vertices = polygon.findall("vertex")
    if (float(polygon.attrib["width"]) != .1 or polygon.get("pour", "solid") != "solid"
            or any(float(v.get("curve", "0")) != 0 for v in vertices)):
        raise ValueError("mounting-notch mask stroke, fill or curve changed")
    points = [(Decimal(v.attrib["x"]), Decimal(v.attrib["y"])) for v in vertices]
    # Rotation of the first vertex and traversal direction leave the mask unchanged.
    segments = sorted(tuple(sorted((a, b))) for a, b in zip(points, points[1:] + points[:1]))
    canonical = ";".join(",".join(format(n.normalize(), "f") for n in (*a, *b)) for a, b in segments)
    return sha256(canonical.encode("ascii")).hexdigest()


def check_outline(board):
    expected = Counter(edge(start, end, -180 if start in ARC_STARTS else 0)
                       for start, end in zip(OUTLINE, OUTLINE[1:] + OUTLINE[:1]))
    actual = Counter()
    for feature in board.findall("plain/*[@layer='20']"):
        if feature.tag != "wire":
            raise ValueError("unexpected R9 Dimension outline feature")
        actual[edge(values(feature, "x1", "y1"), values(feature, "x2", "y2"),
                    float(feature.get("curve", "0")))] += 1
    if actual != expected:
        raise ValueError("22 x 80 mm R9 Dimension outline, M-key cut or mounting notch changed")
    keepouts = [values(rect, "x1", "y1", "x2", "y2")
                for rect in board.findall("plain/rectangle[@layer='39']") if rect.get("rot", "R0") == "R0"]
    if MOUNT_KEEPOUT not in keepouts:
        raise ValueError("missing front mounting-screw placement keepout")
    x1, y1, x2, y2 = MOUNT_KEEPOUT
    for part in board.findall("elements/element"):
        x, y = values(part, "x", "y")
        if "M" not in part.get("rot", "R0") and x1 <= x <= x2 and y1 <= y <= y2:
            raise ValueError(f"{part.get('name')} placement origin enters the front mounting keepout")
    apertures = []
    for layer in ("29", "30"):
        matches = []
        for polygon in board.findall(f"plain/polygon[@layer='{layer}']"):
            points = [values(v, "x", "y") for v in polygon.findall("vertex")]
            if not points:
                continue
            xs, ys = zip(*points)
            if min(xs) >= x1 and max(xs) <= x2 and min(ys) >= y1 and max(ys) <= y2:
                matches.append(mount_mask_contour(polygon))
        if len(matches) != 1:
            raise ValueError(f"mounting-notch solder-mask aperture missing or displaced on layer {layer}")
        apertures.append(matches[0])
    if apertures[0] != apertures[1]:
        raise ValueError("front and rear mounting-notch mask apertures do not align")
    if apertures[0] not in MOUNT_MASK_CONTOURS:
        raise ValueError("mounting-notch mask contour differs from the R9 design and its native export")


def footprint(board, ref, package):
    part = board.find(f"elements/element[@name='{ref}']")
    if part is None or part.get("package") != package:
        raise ValueError(f"{ref}: expected the R9 {package} footprint")
    library = part.attrib["library"]
    found = board.find(f"libraries/library[@name='{library}']/packages/package[@name='{package}']")
    if found is None:
        raise ValueError(f"{ref}: missing footprint {library}/{package}")
    return part, found


def check_fingers(board):
    part, package = footprint(board, "J1", "MKEY")
    if values(part, "x", "y") != (0, 0) or part.get("rot", "R0") != "R0":
        raise ValueError("J1 M-key contacts displaced from the board datum")
    pads = package.findall("smd")
    if {pad.get("name") for pad in pads} != set(map(str, FINGERS)) or len(pads) != len(FINGERS):
        raise ValueError("J1 finger population changed around the M-key")
    for pad in pads:
        number = int(pad.attrib["name"])
        top = number % 2 == 1
        wanted = (20.5 - number * .25, 1.26 if top else 1.51, .33, 2 if top else 2.5)
        if (values(pad, "x", "y", "dx", "dy") != wanted
                or pad.get("layer") != ("1" if top else "16")
                or pad.get("rot", "R0") not in ("R0", "R180")
                or pad.get("stop", "yes") != "yes" or pad.get("cream", "yes") != "no"):
            raise ValueError(f"J1 finger {number}: position, land size, face, mask or paste changed")


def check_interfaces(board):
    for ref, package_name in (("J2", "SDX"), ("D11", "APHHS1005LCGCK"), ("SW1", "B3U_1000P")):
        part, package = footprint(board, ref, package_name)
        pads = package.findall("smd")
        if "M" in part.get("rot", "R0") or not pads or any(pad.get("layer") != "1" for pad in pads):
            raise ValueError(f"{ref} socket, indicator or button must be populated on the front")
    socket, package = footprint(board, "J2", "SDX")
    if socket.get("rot", "R0") != "R270" or values(socket, "x", "y") != (1.4, 69):
        raise ValueError("J2 socket no longer occupies its R9 side-entry position")
    rects = package.findall("rectangle[@layer='43']")
    zones = {values(rect, "x1", "y1", "x2", "y2") for rect in rects}
    if zones != SOCKET_ZONES or any(r.get("rot", "R0") != "R0" for r in rects):
        raise ValueError("J2 socket via restrictions changed")
    minimum = math.inf
    vias = board.findall("signals/signal/via")
    if not vias:
        raise ValueError("no R9 via lands available for the socket clearance check")
    for via in vias:
        # Transform the absolute via centre to J2-local coordinates at R270.
        x, y = values(via, "x", "y")
        local_x, local_y = 69 - y, x - 1.4
        if via.get("shape", "round") != "round" or "diameter" not in via.attrib:
            raise ValueError("socket clearance check requires explicit round via lands")
        radius = float(via.attrib["diameter"]) / 2
        for left, bottom, right, top in zones:
            dx = max(left - local_x, 0, local_x - right)
            dy = max(bottom - local_y, 0, local_y - top)
            clearance = math.hypot(dx, dy) - radius
            if clearance <= 0:
                raise ValueError(f"via at ({x}, {y}) touches the J2 socket via keepout")
            minimum = min(minimum, clearance)
    return minimum


def check(path):
    board = ET.parse(path).find(".//board")
    check_outline(board)
    check_fingers(board)
    gap = check_interfaces(board)
    print(f"R9 22 x 80 mm profile, 67 contacts and front interfaces verified; "
          f"minimum drawn via-land gap to J2 keepout {gap:.3f} mm")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
