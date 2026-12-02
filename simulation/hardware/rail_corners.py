"""Exercise opposite card-rail loading and input-reservoir tolerances on R11."""
import csv


def discharged_rail_brackets(path):
    """Require both rails to stay low after first crossing, with distinct sample intervals."""
    threshold = 8 * 2 * 2.5 / 1024
    brackets = {}
    with path.open(newline="") as stream:
        rows = csv.DictReader(stream)
        previous = next(rows)
        for row in rows:
            for net in ("card18_v", "card33_v"):
                voltage = float(row[net])
                if voltage < threshold <= float(previous[net]):
                    brackets[net] = (float(previous["time_s"]), float(row["time_s"]))
                if net in brackets and voltage >= threshold:
                    raise ValueError(f"{path.stem}: {net} rebounded at {row['time_s']} s")
            previous = row
    if len(brackets) != 2 or brackets["card18_v"][1] >= brackets["card33_v"][0]:
        raise ValueError(f"{path.stem}: unresolved or reversed discharge at {brackets}")
    return brackets


def solve_fast_grace(solve, case, dest, solver, template, values, caps):
    # Use a partly derated timing capacitor, a short R86, pessimistic HIGH-to-LOW
    # Schmitt threshold and sinking input leakage. Sample only a fully charged slot.
    parts = dict(values, C87=.72 * values["C87"], R86=.99 * values["R86"],
                 R2=1.01 * values["R2"], R87=.99 * values["R87"])
    result = solve("fast_grace", case, dest, solver, template, parts, caps,
                   grace_trip_fraction=.433, grace_input_leak=1e-6)
    result["component_values_si"] = {ref: parts[ref] for ref in ("C87", "R86", "R2", "R87")}
    return result


def check_brownout_corners(solve, dest, solver, template, values, caps):
    directory = dest / "rail-corners"
    directory.mkdir(exist_ok=True)
    # Independent capacitance and load combinations bound the original matched
    # card cases. They are sensitivity tests, not limits on all SD Express cards.
    cases = {
        "heavy18_min_hold": ((47e-6, .47e-6), (10000., 12.), 1.20, .40, .40),
        "heavy18_max_hold": ((47e-6, .47e-6), (10000., 12.), 1.20, .40, 1.56),
        "light18_min_hold": ((.1e-6, .47e-6), (20., 33.), .65, .40, .40),
        "heavy33_max_hold": ((.1e-6, 100e-6), (12., 22.), .65, 1.20, 1.56),
    }
    output = {}
    for case_name, (card_caps, loads, factor18, other_mlcc, reservoir) in cases.items():
        adjusted_caps = {}
        for rail, components in caps.items():
            factor = factor18 if rail == "cboard18" else other_mlcc
            adjusted_caps[rail] = {ref: value * factor for ref, value in components.items()}
        for offset in (-.012, .012):
            name = f"brownout_{case_name}_{'plus' if offset > 0 else 'minus'}"
            # Initial +1% and +100 ppm/°C over 100 °C are independent corners.
            parts = dict(values, R85=values["R85"] * 1.01 * 1.01, C54=values["C54"] * reservoir)
            case = (card_caps, loads, 1., .075, offset, (None, None, None))
            result = solve(name, case, directory, solver, template, parts, adjusted_caps, discharge_trace_ohm=.15)
            brackets = discharged_rail_brackets(directory / (name + ".csv"))
            result.update(rail_low_brackets_s=brackets, reservoir_f=parts["C54"], discharge_ohm=parts["R85"])
            output[name] = result
    return output
