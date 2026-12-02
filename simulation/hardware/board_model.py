"""Extract the shutdown circuit topology and component values from Fusion board XML."""
import re
import xml.etree.ElementTree as ET


RAILS = {"cm2": "M2_3V3", "cprotected": "V3V3", "chold": "CTRL_HOLD",
         "cboard18": "CARD_1V8", "cboard33": "CARD_3V3"}


def engineering(value):
    match = re.match(r"^(\d+(?:\.\d+)?)([Rknup]?)", value)
    if not match:
        raise ValueError(f"Unsupported CAD value {value!r}")
    scale = {"": 1, "R": 1, "k": 1e3, "n": 1e-9, "u": 1e-6, "p": 1e-12}
    return float(match[1]) * scale[match[2]]


def read_board(path):
    board = ET.parse(path).find(".//board")
    parts = {e.get("name"): e.get("value") for e in board.findall("elements/element")}
    nets = {r: {} for r in parts}
    for signal in board.findall("signals/signal"):
        for p in signal.findall("contactref"):
            nets[p.get("element")][p.get("pad")] = signal.get("name")
    # Keep any wiring or component revision that changes this topology from
    # silently using an outdated model.
    required = {
        "U47": ("TPS259474L", {"5":"M2_3V3","6":"V3V3"}),
        "U14": ("LM66100", {"1":"V3V3","3":"CTRL_HOLD","6":"CTRL_HOLD","5":"GND"}),
        "U4": ("TPS22919", {"1":"V3V3","3":"KEEP33","5":"CARD_3V3","6":"CARD_3V3"}),
        "U1": ("TPS6282518", {"1":"EN18","3":"CARD_1V8","5":"CARD_BUCK_SW","6":"V3V3"}),
        "U11": ("TMUX136", {"3":"REFCLK_N","4":"REFCLK_P","5":"GND","7":"DOWN_REFCLK_P","8":"DOWN_REFCLK_N","9":"CLK_VALID","10":"CTRL_HOLD"}),
        "U15": ("TLV3012", {"3":"CARD_1V8","4":"DISCH_REF","5":"REF1242","1":"ABOVE_DISCH","6":"CTRL_HOLD"}),
        "U16": ("SN74LVC1G332", {"1":"EN33","6":"EN18","3":"ABOVE_DISCH","4":"KEEP33"}),
        "U3": ("TPS3808G33", {"5":"M2_3V3","3":"RUN_OK","1":"EN33"}),
        "U5": ("TPS3808G33", {"5":"CARD_3V3","3":"ALLOW18","1":"EN18"}),
        "U7": ("TPS3808G18", {"5":"CARD_1V8","3":"EN18","1":"PERST_L"}),
        "U12": ("TPS3808G18", {"5":"CARD_1V8","3":"CLK_RELEASE_OK","1":"CLK_VALID"}),
        "U17": ("SN74LVC2G17", {"1":"RESET_GUARD","6":"ALLOWCLK","3":"CLK_GUARD","4":"ALLOW18"}),
        "U42": ("SN74LV1T08", {"1":"HP_PWR_CMD","2":"PRESENT_FILTER_IN","4":"RUN_OK"}),
        "U48": ("SN74LV1T08", {"1":"SLOT_PERST_L","2":"HP_CLK_CMD","4":"CARD_RESET_PERMISSION"}),
        "U49": ("SN74LV1T08", {"1":"HP_CLK_CMD","4":"CLK_CMD_3V3"}),
        "U50": ("SN74LVC1G17", {"2":"CLK_CMD_RC","4":"CLK_CMD_GUARD"}),
        "U51": ("SN74LV1T08", {"1":"ALLOWCLK","2":"CLK_CMD_GUARD","4":"CLK_RELEASE_OK"}),
        "U8": ("SN74LVC1G07", {"2":"CARD_RESET_PERMISSION","4":"PERST_L"}),
        "U10": ("SN74LVC1G07", {"2":"EN33","4":"PERST_L"}),
        "L1": ("TFM201610ALM-R47", {"1":"CARD_BUCK_SW","2":"CARD_1V8"}),
    }
    for ref, (part, pins) in required.items():
        if not parts[ref].startswith(part) or not pins.items() <= nets[ref].items():
            raise ValueError(f"{ref} no longer matches the modeled R9 device or topology")
    edges = {
        "R2":"CTRL_HOLD EN33", "R3":"V3V3 EN18", "R4":"CARD_1V8 PERST_L",
        "R10":"CARD_1V8 GND", "R11":"CARD_1V8 CLK_VALID", "R12":"CLK_VALID GND",
        "R13":"EN33 RESET_GUARD", "R14":"ALLOWCLK CLK_GUARD",
        "R15":"REF1242 DISCH_REF", "R16":"DISCH_REF GND",
        "C21":"RESET_GUARD GND", "C22":"CLK_GUARD GND", "C62":"CLK_CMD_RC GND",
        "R66":"CLK_CMD_3V3 CLK_CMD_RC", "R44":"CARD_1V8 ADC_CARD18",
        "R45":"ADC_CARD18 GND", "R46":"CARD_3V3 ADC_CARD33", "R47":"ADC_CARD33 GND",
    }
    values = {}
    for ref, endpoints in edges.items():
        if set(nets[ref].values()) != set(endpoints.split()):
            raise ValueError(f"{ref} rail/control endpoints changed")
        values[ref] = engineering(parts[ref])
    values["RAD18"] = values["R44"] + values["R45"]
    values["RAD33"] = values["R46"] + values["R47"]
    capacitors = {param: {r: engineering(parts[r]) for r, pins in nets.items()
                          if re.fullmatch("C[0-9]+", r) and set(pins.values()) == {net, "GND"}}
                  for param, net in RAILS.items()}
    return values, capacitors
