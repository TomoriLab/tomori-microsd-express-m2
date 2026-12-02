"""Exercise archived R11 corner evidence after loss, substitution and corruption."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from check_power import read_board
from check_rail_evidence import CORNERS, EEPROM, FIRMWARE, FLASH_END, LOADS, ROOT, check_rail_evidence, read_region


class RailEvidence(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.waves = Path(directory.name)
        corners = self.waves / "rail-corners"
        corners.mkdir()
        self.values, _ = read_board(ROOT / "hardware/A7/Tomori-A7-R11.brd")
        self.raw = b"time_s,card18_v,card33_v\n0,1.8,3.3\n.006,0,3.3\n.024,0,3.3\n.026,0,0\n.1,0,0\n"
        digest = hashlib.sha256(self.raw).hexdigest()
        self.manifest = {"brownout_corners": {}}
        for name in CORNERS:
            (corners / (name + ".csv")).write_bytes(self.raw)
            load, sign = name.removeprefix("brownout_").rsplit("_", 1)
            cap18, cap33, load18, load33, hold = LOADS[load]
            self.manifest["brownout_corners"][name] = {
                "sha256": digest, "rail_low_brackets_s": {"card18_v": [0, .006], "card33_v": [.024, .026]},
                "parameters_si": dict(ccard18=cap18, ccard33=cap33, load18=load18, load33=load33,
                                      vos=.012 if sign == "plus" else -.012, discharge_trace_ohm=.15),
                "reservoir_f": hold * self.values["C54"], "discharge_ohm": self.values["R85"] * 1.01**2,
            }
        (self.waves / "fast_grace.csv").write_bytes(self.raw)
        self.manifest["fast_grace"] = {
            "sha256": digest, "parameters_si": dict(grace_trip_fraction=.433, grace_input_leak=1e-6),
            "component_values_si": {ref: self.values[ref] * factor
                                    for ref, factor in (("C87", .72), ("R86", .99), ("R2", 1.01), ("R87", .99))},
        }
        offsets = list(range(17))
        self.sweep = dict(name="earliest_hold_slow_i2c", base_host_delay_ms=64.25, offset_step_ms=1, phases=17,
                          qualified=17, unsafe_rises=0, waveform_sha256=digest, qualifying_offsets_ms=offsets,
                          observations=[dict(offset_ms=i, host_delay_ms=64.25+i, extra_scl_low_polls=8,
                                             host_off_ms=100+i, mcu_off_received_ms=110+i, rail_witness_ms=115+i,
                                             safe_led_ms=145+i, unsafe_rises=0) for i in offsets])
        self.summary = dict(fast_grace=self.sweep, cases=[dict(name="ack_slow_i2c", expander_delay_ms=.73)],
                            firmware_full_flash_sha256=hashlib.sha256(read_region(FIRMWARE, 0, FLASH_END)).hexdigest(),
                            eeprom_sha256=hashlib.sha256(EEPROM.read_bytes()).hexdigest())

    def check(self):
        check_rail_evidence(self.waves, self.manifest, self.summary, self.values)

    def test_complete_evidence(self):
        self.check()

    def test_missing_corner(self):
        self.manifest["brownout_corners"].popitem()
        with self.assertRaisesRegex(ValueError, "missing or unexpected"):
            self.check()

    def test_changed_corner_file(self):
        next((self.waves / "rail-corners").glob("*.csv")).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "mismatched raw waveform"):
            self.check()

    def test_rebound_in_rehashed_corner(self):
        name = sorted(CORNERS)[0]
        changed = self.raw + b".101,.1,0\n"
        (self.waves / "rail-corners" / (name + ".csv")).write_bytes(changed)
        self.manifest["brownout_corners"][name]["sha256"] = hashlib.sha256(changed).hexdigest()
        with self.assertRaisesRegex(ValueError, "rebounded"):
            self.check()

    def test_missing_or_mislabeled_offsets(self):
        self.sweep["qualifying_offsets_ms"][-1] = 15
        with self.assertRaisesRegex(ValueError, "invalid 17-phase"):
            self.check()
        self.sweep["qualifying_offsets_ms"][-1] = 16
        self.sweep["observations"].pop()
        with self.assertRaisesRegex(ValueError, "missing per-phase"):
            self.check()

    def test_witness_outside_measured_rail_window(self):
        self.sweep["observations"][0]["rail_witness_ms"] = 135
        with self.assertRaisesRegex(ValueError, "lacks ordered OFF"):
            self.check()
