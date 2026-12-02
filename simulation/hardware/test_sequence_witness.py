"""Exercise order and cancellation on controlled waveform samples for the proposed latch."""
import unittest

from sequence_witness import electrical_history, proposed_indication


def samples(*changes):
    state = {"protected_v": 3.3, "host_power_on": 1.0, "perst_n_v": 1.8,
             "refclk_isolated": 0.0, "card18_v": 1.8, "card33_v": 3.3}
    rows = []
    for step, change in enumerate(({}, *changes)):
        state.update(change)
        rows.append({**state, "time_s": step / 1000})
    return rows


OFF = ({"host_power_on": 0.0}, {"perst_n_v": 0.0}, {"refclk_isolated": 1.0})
LOW18 = {"card18_v": 0.0}
LOW33 = {"card33_v": 0.0}
TRIAL = {"attention_ms": 3.0, "host_off_ms": 8.0, "mcu_off_received_ms": 12.0,
         "expander_delay_ms": 0.25}


def attempt(*changes, **overrides):
    history = electrical_history(samples(*changes), 8 * 2 * 2.5 / 1024, 2.7)
    return proposed_indication(history, {**TRIAL, **overrides})[0]


class SequenceWitness(unittest.TestCase):
    def test_late_read_uses_previously_recorded_rail_order(self):
        self.assertEqual(attempt(*OFF, LOW18, LOW33, {}, {}, mcu_off_received_ms=14.0), 14.0)

    def test_unsampled_order_and_33_first_are_both_rejected(self):
        self.assertIsNone(attempt(*OFF, LOW33, LOW18, {}))
        self.assertIsNone(attempt(*OFF, LOW18 | LOW33, {}))
        self.assertIsNone(attempt(OFF[0], OFF[2], OFF[1], LOW18, LOW33))

    def test_rebound_revocation_or_brownout_invalidates_the_attempt(self):
        for change in ({"protected_v": 2.6}, {"perst_n_v": 1.8}, {"refclk_isolated": 0.0},
                       {"card18_v": .041}, {"card33_v": .041}, {"host_power_on": 1.0}):
            with self.subTest(change=change):
                self.assertIsNone(attempt(*OFF, LOW18, LOW33, change, {}))

    def test_missing_or_out_of_window_host_confirmation(self):
        self.assertIsNone(attempt(*OFF, LOW18, LOW33, mcu_off_received_ms=None))
        self.assertIsNone(attempt(*OFF, LOW18, LOW33, mcu_off_received_ms=22.0))
        self.assertIsNone(attempt(*OFF, LOW18, LOW33, host_off_ms=None))
        self.assertIsNone(attempt(*OFF, LOW18, LOW33, attention_ms=9.0))

