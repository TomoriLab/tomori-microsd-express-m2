"""Power, load and fault stimuli for the A7 circuit experiments."""

SCENARIOS = {
    # Capacitance additional to the R9 board, equivalent running card load,
    # board MLCC effective/marked ratio, buck discharge current at 0.4 V,
    # comparator offset, and power / reset / clock command falling edge times.
    # All times in seconds, all other values in SI units.
    "clean_eject":  ((4.7e-6, 4.7e-6), (100., 100.), .8, .2, 0., (.005, .005, .005)),
    "loaded_eject": ((47e-6, 100e-6),  (12., 22.), 1., .075, -.012, (.005, .00506, .00508)),
    "fast_eject":   ((.1e-6, .47e-6),  (20., 33.), .65, .4, .012, (.005, .005, .005)),
    "brownout":     ((4.7e-6, 4.7e-6), (100., 100.), .8, .2, 0., (None, None, None)),
}
# Single-fault experiments share the clean card load and the powered initial condition.
FAULT_SCENARIOS = {
    name: (*SCENARIOS["clean_eject"][:-1], commands)
    for name, commands in {
        "host_keeps_power": (None, None, None),
        "reset_only": (None, .005, None),
        "clock_only": (None, None, .005),
        "power_only": (.005, None, None),
        "buck_stuck_on": (.005, .005, .005),
        "switch33_stuck_on": (.005, .005, .005),
    }.items()
}
