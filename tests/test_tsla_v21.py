"""Integration checks for forecast attribution, calendar and replay acceptance."""

import unittest
from copy import deepcopy

from lane_z.tsla_v18_data import TRAIN as V20_TRAIN
from lane_z.tsla_v21 import BASE, DAYS, DELAY_MS, GROUPS, MAIN, STRESS, TRAIN, assess
from lane_z.tsla_v21_train import join
from test_tsla_v21_labels import COSTS, fill, interval, order


class ExitReplayTests(unittest.TestCase):
    def test_calendar(self):
        self.assertEqual(len(set(TRAIN)), 28)
        self.assertFalse(set(V20_TRAIN).intersection(TRAIN))
        self.assertLess(max(TRAIN), min(DAYS))
        self.assertEqual(len(set(DAYS)), 20)
        self.assertEqual(DELAY_MS, 500)

    def test_join_by_send_not_fill_uses_full_proposed_notional(self):
        path = interval([order(1, 980, 6000, 400, 10)],
                        [fill(1, 6000, 400, 10), fill(-1, 7000, 397, 10, False)])
        initial = (400., [1.], [.4, 2., 3.], True)
        proposals = {(0, 1): initial, (6_000_000, 1): (400., [2.], [.2, 1., 0.], True)}
        row, = join([path], proposals, COSTS)
        self.assertEqual(row["forecast"], initial[2])
        self.assertEqual(row["x"], initial[1])
        self.assertAlmostEqual(row["cost_bps"], (.03 + 4*.00008 + 3.97*.00014)*10000/20)
        self.assertEqual(join([dict(path, failure="unknown_book")], proposals, COSTS), [])
        for bad in [{}, {(0, 1): (399., *initial[1:])}, {(0, 1): (*initial[:3], False)}]:
            with self.assertRaises(ValueError):
                join([path], bad, COSTS)

    def test_no_pass_on_idle_incomplete_or_failed_stress(self):
        good = dict(net_bps=1, net_usd=.1, net_double_usd=.05, both_share=.4)
        scores = {MAIN: good, BASE: dict(good, net_bps=.8, net_usd=.08), **dict.fromkeys(STRESS, good)}
        groups = {"comparison": {"summary": scores}}
        daily = {day: {"summary": scores.copy()} for day in DAYS}
        verified = assess(daily, groups)
        self.assertEqual(verified["decision"], "needs_confirmation")
        self.assertFalse(verified["comparison_coverage"])
        for day, key, value in [(DAYS[-1], MAIN, {}), (GROUPS["comparison"][0], "cancel_500", {}),
                                (DAYS[0], MAIN, dict(good, net_double_usd=0))]:
            incomplete = deepcopy(daily)
            incomplete[day]["summary"][key] = value
            self.assertEqual(assess(incomplete, groups)["decision"], "failed")
        scores[MAIN] = dict(good, net_bps=None)
        self.assertFalse(assess(daily, groups)["checks"]["beats_v20"])


if __name__ == "__main__":
    unittest.main()
