"""V13 order semantics, execution-only quote changes and independent weekly decisions."""

import unittest

from lane_z.tsla_v13 import evaluate
from lane_z.tsla_v13_order import DELAYS
from lane_z.tsla_v14 import CASES, GROUPS, WEEKLY, _overlap, assess, period, verdict
from lane_z.tsla_v14_signal import Gap
from test_tsla_v11_replay import T, U, state, tape


class ExecutionTests(unittest.TestCase):
    def test_base_trade_and_new_execution_book_are_independent(self):
        original, feed = tape(seconds=750)
        event = Gap(T, 1, 1, 249.99, 250.35, 10, 11, 300, 450_000, 170_000)
        phase = feed, [event], {}
        stop = T + 750 * U
        runs, _, errors = evaluate(original.states, [], original.blocks, {None: phase}, stop, cases=CASES)
        self.assertFalse(errors)
        # New offers before a simulated buy move out of reach, without changing its decision.
        alternate = [state(s.venue, 250.30, 250.31) if T < s.venue <= T + 2*U else s
                     for s in original.states]
        check = _overlap(original.states, alternate, [], original.blocks, phase, stop, runs, errors)
        self.assertFalse(errors)
        for d in DELAYS:
            item = check[str(d)]
            self.assertEqual(item["matched"]["outcomes"], {"full_to_miss": 1})
            self.assertEqual(item["finer"]["round_trips"], 0)
            for name, rule in CASES.items():
                trade, = runs[f"{name}_{d}"]["trades"]
                self.assertEqual(trade["side"], rule.direction)
                fill = T + d*1000 + rule.skip*250_000
                self.assertEqual(trade["first_fill"], fill)
                self.assertEqual(trade["exit_time"], fill + rule.hold_s*U + d*1000 + rule.skip*250_000)
                self.assertAlmostEqual(trade["net_usd"], trade["gross_usd"] -
                                       (trade["entry_usd"] + trade["exit_usd"]) * .00014)


class DecisionTests(unittest.TestCase):
    def test_extra_reference_delay_is_mandatory(self):
        stats = dict(scoreable=True, round_trips=10, net_usd=.4,
                     net_at_1bp_slippage_usd=.3, net_without_best_day_usd=.2)
        results = {f"{k}_500": stats for k in ("base", "extra", "refresh", "lag")}
        timing = dict(scoreable=8, median_net_usd=.18)
        self.assertTrue(assess(results, timing, "500", .15)["passed"])
        for lag in (dict(stats, net_usd=.15), dict(scoreable=False)):
            decision = assess({**results, "lag_500": lag}, timing, "500", .15)
            self.assertFalse(decision["passed"])
            self.assertEqual(decision["checks"]["complete"], lag["scoreable"])
            self.assertFalse(decision["checks"]["delayed_reference"])

    def test_full_calendar_and_all_weekly_tests_required(self):
        self.assertEqual(len(set(sum(WEEKLY.values(), ()))), 25)
        self.assertEqual(len(set(sum(GROUPS.values(), ()))), 27)
        groups = {g: {"grades": {str(d): {"passed": g in WEEKLY} for d in DELAYS}} for g in GROUPS}
        self.assertEqual(verdict(groups), "needs_finer_confirmation")
        for group in WEEKLY:
            for d in DELAYS:
                case = groups[group]["grades"][str(d)]
                case["passed"] = False
                self.assertEqual(verdict(groups), "failed")
                case["passed"] = True
        with self.assertRaises(ValueError):
            period("jun01", {})
        with self.assertRaises(ValueError):
            verdict({g: groups[g] for g in WEEKLY})
