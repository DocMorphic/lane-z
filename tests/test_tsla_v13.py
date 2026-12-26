"""Signal timing, slower fill protection, sensitivity controls and period gates."""

import unittest

from lane_z.tsla_v11_replay import replay
from lane_z.tsla_v13 import CASES, GROUPS, RESERVED, evaluate, grade, verdict
from lane_z.tsla_v13_order import DELAYS, TimedBook
from lane_z.tsla_v13_signal import MINUTE, Setup, setups
from test_tsla_v11_replay import T, U, local, tape


def prices(values=(100, 100.3, 100.15, 100.225), *, delay=None, old=None, spread=.02):
    rows = []
    for i, mid in zip((0, 15, 19, 20), values, strict=True):
        t = T + i * MINUTE
        width = spread if i == 20 else .02
        rows.append((t - (2*U + 1 if old == i else 0), t + int(i == delay), mid-width/2, mid+width/2))
    return local(*rows).book


def detect(*args, **kwargs):
    return setups(prices(*args, **kwargs), T, T + 21*MINUTE)[0]


class PullbackTests(unittest.TestCase):
    def test_symmetric_inclusive_thresholds(self):
        for values, side in (((100, 100.3, 100.15, 100.225), 1), ((100, 99.7, 99.85, 99.775), -1)):
            event, = detect(values)
            self.assertEqual(event.decision, T + 20*MINUTE)
            self.assertEqual(event.side, side)
            self.assertAlmostEqual(event.trend_bps, 30 * side)
            self.assertAlmostEqual(event.pullback_bps, 15)
            self.assertAlmostEqual(event.recovery_bps, 7.5)
        self.assertEqual(len(detect((100, 100.4, 100.35, 100.375))), 1)

    def test_miss_if_threshold_not_met(self):
        for p in ((100, 100.29, 100.2, 100.26), (100, 100.3, 100.14, 100.3),
                  (100, 100.3, 100.26, 100.3), (100, 100.3, 100.2, 100.249),
                  (100, 100.3, 100.31, 100.4), (100, 100.3, 100.2, 100.1)):
            self.assertEqual(detect(p), [])
        self.assertFalse(detect(spread=.06))
        self.assertFalse(setups(prices(), T, T + 20*MINUTE)[0])

    def test_original_cutoff_at_each_minute(self):
        for i in (0, 15, 19, 20):
            self.assertEqual(detect(delay=i), [])
            self.assertEqual(detect(old=i), [])
        future = T + 20 * MINUTE + 1
        rows = [(int(r["venue"]), int(r["receive"]), r["bid"], r["ask"]) for r in prices().rows]
        ds, _ = setups(local(*rows, (future, future, 140, 141)).book, T, T + 21*MINUTE)
        self.assertEqual(ds, detect())

    def test_timing_and_reserve_include_both_slow_legs(self):
        base, feed = tape(seconds=700)
        book = TimedBook(base.states, [], base.blocks, outbound_ms=2000, refresh=True)
        for room, guarded in ((639 * U, 1), (639 * U + 1, 0)):
            r = replay(book, feed, [(T, 1)], hold_s=600, flat_by=T + room)
            self.assertEqual(r["counts"].get("guarded", 0), guarded)
            if not guarded:
                self.assertEqual(r["trades"][0]["exit_time"], T + 604*U)

    def test_each_control_runs_its_own_positions_and_fills(self):
        base, feed = tape(seconds=1000)
        signals = [Setup(t, 1, 31, 8, 6) for t in (T, T + 300*U)]
        phases = {i: (feed, signals, {}) for i in (None, 0)}
        runs, trace, failures = evaluate(base.states, [], base.blocks, phases, T + 1000*U)
        self.assertFalse(failures)
        self.assertEqual(len(runs), len(CASES) * len(DELAYS))
        for speed in DELAYS:
            self.assertEqual(len(trace[str(speed)]), 1)
            for k, rule in CASES.items():
                result = runs[f"{k}_{speed}"]
                self.assertFalse(result["failure"])
                self.assertEqual(len(result["trades"]), 2 if k == "short_hold" else 1)
                trade = result["trades"][0]
                self.assertEqual(trade["side"], rule.direction)
                self.assertEqual(trade["first_fill"], T + speed*1000 + rule.skip*250_000)
                self.assertGreaterEqual(trade["exit_time"] - trade["first_fill"], rule.hold_s*U + speed*1000)


class GateTests(unittest.TestCase):
    def test_missing_and_concentrated_results_cannot_pass(self):
        base = dict(scoreable=True, round_trips=10, net_usd=.3, net_at_1bp_slippage_usd=.2,
                    net_without_best_day_usd=.2)
        timing = dict(scoreable=8, median_net_usd=.2)
        self.assertTrue(grade(base, base, base, timing, .15)["passed"])
        for changed in (dict(round_trips=9), dict(net_at_1bp_slippage_usd=.15),
                        dict(net_without_best_day_usd=.1), dict(net_usd=.14)):
            self.assertFalse(grade({**base, **changed}, base, base, timing, .15)["passed"])
        incomplete = grade(base, base, {"scoreable": False}, {"scoreable": 7}, .15)
        self.assertFalse(incomplete["passed"])
        self.assertIsNone(incomplete["checks"]["refreshed_book"])
        self.assertIsNone(incomplete["checks"]["median_timing"])

    def test_need_both_weeks_at_every_speed(self):
        groups = {g: {"grades": {str(d): {"passed": True} for d in DELAYS}} for g in GROUPS}
        self.assertEqual(verdict(groups), "needs_finer_confirmation")
        for group in RESERVED:
            for d in DELAYS:
                case = groups[group]["grades"][str(d)]
                case["passed"] = False
                self.assertEqual(verdict(groups), "failed")
                case["passed"] = True
        with self.assertRaises(ValueError):
            verdict({})
