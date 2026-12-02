"""Check R9 power and eject-control net assignments against circuit requirements."""
from pathlib import Path
import math
import re
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from simulation.hardware.board_model import engineering, read_board


# PI7C9X3G606GP, DS43484 Rev 5-2, section 3.8. These are package ball names.
SWITCH_BALLS = {
    "SW_CORE_0V95": "E5 E7 F6 F8 G5 G7 H6 H8 D4 D6 D7 J6 J7",
    "SW_1V8_AON": "D10 J3 D2 D8 J5",
    "GND": "B1 B4 B6 B7 B8 B9 B10 D5 E6 E8 F5 F7 F11 G6 G8 H5 H7 J8 K2 K11 L3 L4 L5 L8 L9 L10",
}

# Shutdown components already covered by the board-derived SPICE model are
# checked by read_board(). Here we connect that circuit to its sources and loads.
CONNECTIONS = {
    "M2_3V3": "J1.2 J1.4 J1.12 J1.14 J1.16 J1.18 J1.70 J1.72 J1.74 U3.5 U47.5 R61.1 C61.1",
    "V3V3": "U46.1 U46.11 U46.12 U40.4 U45.1 U45.3 R62.1 R64.1 R30.1",
    "EF_EN": "U47.1 R61.2",
    "EF_PGTH": "U47.4 R62.2 R63.1",
    "EF_PGOOD": "U47.3 U46.2 R64.2",
    "EF_ILM": "U47.9 R60.1",
    "EF_DVDT": "U47.7 C60.1",
    "CORE_FB": "U46.7 R53.2 R54.1 C59.2",
    "CORE_SS": "U46.8 C58.1",
    "SW_CORE_0V95": "U46.5 R53.1 C55.1 C56.1 C57.1 C59.1",
    "SW_1V8_AON": "U45.5 HPC_IF.24 U41.2 R52.1 R67.1",
    "GND": ("U46.4 U46.6 U46.9 U46.10 U46.13 U46.14 U47.2 U47.8 U45.2 "
            "U40.3 U40.EP C55.2 C56.2 C57.2 C58.2 C60.2 C61.2 R60.2 R63.2 R54.2 "
            "D11.1 SW1.2 J1.1 J1.3 J1.9 J1.15 J1.21 J1.27 J1.33 J1.39 J1.45 "
            "J1.51 J1.57 J1.71 J1.73 J1.75 J2.5 J2.6 J2.10 J2.13 J2.16 R48.2 R65.2 R5.2 R69.2"),
    "CARD_1V8": "J2.9",
    "CARD_3V3": "J2.4",
    "PERST_L": "J2.2 U43.1",
    "CLK_VALID": "U44.1",
    "REFCLK_P": "J2.7",
    "REFCLK_N": "J2.8",
    "CD_L": "J2.CD HPC_IF.16",
    "BUTTON_RAW_L": "SW1.1 U40.7 R30.2",
    "BUTTON_DEBOUNCED_L": "U40.17 HPC_IF.18 R52.2",
    "HP_SCL": "SWITCH_IF.L1 HPC_IF.22",
    "HP_SDA": "SWITCH_IF.M1 HPC_IF.23",
    "HP_INT_L": "SWITCH_IF.M2 HPC_IF.1",
    "HP_PWR_CMD": "HPC_IF.6 R48.1",
    "HP_CLK_CMD": "HPC_IF.7 R65.1",
    "SLOT_PERST_L": "HPC_IF.8 R5.1",
    "MGMT_SCL": "SWITCH_IF.L12 U41.3",
    "MGMT_SDA": "SWITCH_IF.M12 U41.4",
    "CTRL_SCL": "U41.6 U40.1",
    "CTRL_SDA": "U41.5 U40.20",
    "MON_PERST_L": "U43.4 U40.15",
    "MON_CLK_ENABLE": "U44.4 U40.16",
    "ADC_CARD18": "U40.5",
    "ADC_CARD33": "U40.6",
    "SLOT_PGOOD": "HPC_IF.20 R68.2 R69.1",
    "MCU_SLOT_GOOD": "U40.14 R68.1",
    "SLOT_FAULT_L": "U40.18 HPC_IF.19 R67.2",
    "SAFE_LED_DRIVE": "U40.10 R31.1",
    "SAFE_LED_A": "R31.2 D11.2",
}


def load_board(path):
    board = ET.parse(path).find(".//board")
    parts = {e.attrib["name"]: e for e in board.findall("elements/element")}
    pins = {}
    for net in board.findall("signals/signal"):
        for ref in net.findall("contactref"):
            pin = f"{ref.attrib['element']}.{ref.attrib['pad']}"
            if pin in pins:
                raise ValueError(f"{pin} assigned more than once")
            pins[pin] = net.attrib["name"]
    return parts, pins


def check(board_path):
    values, _ = read_board(board_path)
    parts, pins = load_board(board_path)
    for net, endpoints in CONNECTIONS.items():
        expected = set(endpoints.split())
        if net == "SAFE_LED_A" and "Q45" in parts:
            expected.add("Q45.3")
        if net == "M2_3V3" and "U86" in parts:
            expected.update(("U86.5", "C86.1"))
        expected.update(f"SWITCH_IF.{pin}" for pin in SWITCH_BALLS.get(net, "").split())
        for pin in sorted(expected):
            if pins.get(pin) != net:
                raise ValueError(f"{pin}: expected {net}, found {pins.get(pin, 'unconnected')}")
        # These nets have a single specified source and a bounded set of loads.
        if net in {"M2_3V3", "SAFE_LED_DRIVE", "SAFE_LED_A"}:
            extras = sorted(pin for pin, signal in pins.items() if signal == net and pin not in expected)
            if extras:
                raise ValueError(f"{net} has an unexpected connection: {extras}")

    for ref, part in {"U46": "TPSM82816SIE", "U45": "TLV75518", "HPC_IF": "TCA9535",
                      "U40": "ATtiny1616", "SWITCH_IF": "PI7C9X3G606GP",
                      "D11": "APHHS1005LCGCK", "U43": "SN74LV1T08", "U44": "SN74LV1T08"}.items():
        if not parts[ref].attrib["value"].startswith(part):
            raise ValueError(f"{ref}: expected {part}")

    # These nominal components establish the configured R9 limits. Source
    # capacity, effective MLCC capacitance and dynamic regulation require other tests.
    for ref, nominal in {"R60": 1000, "C60": 3.3e-9, "R62": 15000, "R63": 10000,
                         "C55": 47e-6, "C56": 47e-6, "C57": 47e-6, "C58": 4.7e-9,
                         "C59": 10e-12, "R31": 1000}.items():
        measured = engineering(parts[ref].attrib["value"])
        if not math.isclose(measured, nominal):
            raise ValueError(f"{ref}: R9 nominal {nominal:g}, found {measured:g}")
    # TPSM82816 section 8.2.2.1, and DS43484 section 12.2 DC supply limits.
    r_top = engineering(parts["R53"].attrib["value"])
    r_bottom = engineering(parts["R54"].attrib["value"])
    if r_top <= 0 or not 0 < r_bottom <= 100000:
        raise ValueError("invalid core feedback divider")
    core_v = 0.6 * (1 + r_top / r_bottom)
    if not 0.90 <= core_v <= 0.99:
        raise ValueError(f"core set point {core_v:.4f} V outside 0.90..0.99 V")
    for high, low in [("R44", "R45"), ("R46", "R47")]:
        if values[low] <= 0 or not math.isclose(values[high], values[low]):
            raise ValueError(f"{high}/{low}: firmware ADC requires a 1:2 voltage divider")
    top_to_bottom = 56.2 if "U85" in parts else 24
    if values["R16"] <= 0 or not math.isclose(values["R15"], top_to_bottom * values["R16"]):
        raise ValueError(f"R15/R16: discharge comparator requires a {top_to_bottom:g}:1 resistor ratio")
    for resistor, capacitor, tau in [("R13", "C21", 22e-6), ("R14", "C22", 100e-6),
                                     ("R66", "C62", 22e-6)]:
        if not math.isclose(values[resistor] * values[capacitor], tau):
            raise ValueError(f"{resistor}/{capacitor}: nominal R9 guard time constant changed")

    if "Q45" in parts:
        check_led_inhibit(board_path)
    if "U85" in parts:
        resistor = parts["R85"]
        if ("PCAN1206K4R12FST5" not in resistor.get("value", "").split()
                or not math.isclose(values["R85"], 4.12)):
            raise ValueError("R85 requires the 2 W PCAN1206K4R12FST5 discharge resistor")
        library = resistor.get("library")
        package = resistor.get("package")
        lands = ET.parse(board_path).findall(
            f".//board/libraries/library[@name='{library}']/packages/package[@name='{package}']/smd")
        # Vishay 60125, 1206 land pattern, nominal pad size 0.0755 x 0.0710 inch.
        if len(lands) != 2 or any(
            not all(math.isclose(actual, nominal, abs_tol=.01) for actual, nominal in
                    zip(sorted(float(land.get(d)) for d in ("dx", "dy")), (1.8034, 1.9177)))
            for land in lands
        ):
            raise ValueError("R85 does not use the Vishay PCAN1206 solder lands")

    return {"nominal_core_v": core_v,
            "nominal_efuse_limit_a": 3334 / engineering(parts["R60"].attrib["value"]),
            "core_contacts": len(SWITCH_BALLS["SW_CORE_0V95"].split()),
            "switch_ground_contacts": len(SWITCH_BALLS["GND"].split())}


def check_led_inhibit(board_path):
    """Check that the physical lamp can go dark while PB4 still requests light."""
    from check_pcie import lands
    from check_service_port import has_centerline_path

    parts, pins = load_board(board_path)
    q45 = parts.get("Q45")
    if q45 is None or q45.get("value") != "PMV20XNER" or q45.get("populate") == "no":
        raise ValueError("Q45 must be a populated PMV20XNER shunt across D11")
    expected = {"Q45.1": "RUN_OK", "Q45.2": "GND", "Q45.3": "SAFE_LED_A",
                "U42.1": "HP_PWR_CMD", "U42.2": "PRESENT_FILTER_IN", "U42.3": "GND",
                "U42.4": "RUN_OK", "U42.5": "V3V3", "D11.1": "GND",
                "D11.2": "SAFE_LED_A", "R31.1": "SAFE_LED_DRIVE", "R31.2": "SAFE_LED_A"}
    for pin, net in expected.items():
        if pins.get(pin) != net:
            raise ValueError(f"{pin}: expected {net} in the SAFE LED inhibit path")
    if not parts["U42"].get("value", "").startswith("SN74LV1T08") or parts["U42"].get("populate") == "no":
        raise ValueError("U42 must drive Q45 from card presence and the slot power command")
    board = ET.parse(board_path).find(".//board")
    pads = lands(board)
    for qpin, other in [("Q45.1", "U42.4"), ("Q45.2", "D11.1"), ("Q45.3", "D11.2")]:
        signal = board.find(f"signals/signal[@name='{expected[qpin]}']")
        if not has_centerline_path(signal, pads, qpin, other):
            raise ValueError(f"no physical copper between {qpin} and {other}")


def check_phy_reference(board_path):
    """Check the dedicated termination-calibration resistor required by DS43484 §3.1."""
    parts, pins = load_board(board_path)
    net = pins.get("SWITCH_IF.C6")
    if not net or net == "GND":
        raise ValueError("SWITCH_IF.C6 RESREF needs a 200 ohm precision resistor to GND")
    connections = [pin for pin, name in pins.items() if name == net and pin != "SWITCH_IF.C6"]
    if len(connections) != 1:
        raise ValueError(f"RESREF {net} must feed one dedicated resistor")
    ref = connections[0].split(".")[0]
    if not re.fullmatch(r"R[0-9_][A-Za-z0-9_]*", ref) or ref not in parts:
        raise ValueError(f"RESREF endpoint {connections[0]} is not an identified resistor")
    resistor_nets = sorted(signal for pin, signal in pins.items() if pin.startswith(ref + "."))
    part = parts[ref]
    resistance = re.match(r"^(\d+(?:\.\d+)?)\s*(k|R|Ω|ohms?)?(?=\s|$)",
                          part.attrib["value"], re.I)
    ohms = (float(resistance[1]) * (1000 if (resistance[2] or "").lower() == "k" else 1)
            if resistance else None)
    if (part.get("populate", "yes") == "no" or resistor_nets != sorted([net, "GND"]) or ohms != 200):
        raise ValueError(f"RESREF requires a populated 200 ohm resistor to GND at {ref}")
    # A value alone does not identify a tolerance or a temperature coefficient.
    spec = " ".join([part.attrib["value"]] + [a.get("value", "") for a in part.findall("attribute")])
    tolerance = re.search(r"(\d+(?:\.\d+)?)\s*%", spec)
    tcr = re.search(r"(\d+(?:\.\d+)?)\s*ppm\s*/\s*(?:°?C|K)\b", spec, re.I)
    if not tolerance or float(tolerance[1]) > 1 or not tcr or float(tcr[1]) > 100:
        raise ValueError(f"{ref}: RESREF requires documented tolerance <=1% and TCR <=100 ppm/K")
    return {"part": ref, "resistance_ohm": 200, "tolerance_percent": float(tolerance[1]),
            "tcr_ppm_per_k": float(tcr[1])}
