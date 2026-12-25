import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE
from lane_z.replay import EXIT_LIMIT_BPS
from lane_z.tsla_cadence import window_bounds
from lane_z.tsla_events import Signals
from lane_z.tsla_open import (
    EXEC, SEEDS, FixedReplay, MixedReplay, audit_original, delay_summary, policies,
)
from lane_z.tsla_open_data import EARLY, opening_inputs
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_value import Orders, adjusted_quotes, matched, opening_breakout
from lane_z.tsla_depth_data import DepthState
from test_replay import quote


DAY = EARLY[0]
_, START, STOP, _ = window_bounds(DAY, "open")
BREAK = START + 60_000_000


def inputs():
    times = np.arange(START - 1_000_000, STOP + 1_000_000, 50_000)
    rows = np.array([quote(t, t) for t in times], dtype=QUOTE_DTYPE)
    high = times >= BREAK
    rows["bid"][high] += 1
    rows["ask"][high] += 1
    return rows


def breakout(hl, bn, bb, **kwargs):
    rows = {"TSLA": hl, "TSLAUSDT": bn}
    books = {k: Book.observed(v) for k, v in rows.items()}
    return opening_breakout(DAY, rows, books, Book.observed(bb), EXEC, **kwargs)


class OpeningRuleTests(unittest.TestCase):
    def test_requires_full_five_seconds_outside_on_all_three_tapes(self):
        rows = inputs()
        self.assertEqual(breakout(rows, rows, rows).signals.times.tolist(), [BREAK])
        orders = breakout(rows, rows, rows, persistent=True)
        self.assertEqual(orders.signals.times.tolist(), [BREAK + 5_000_000])
        self.assertEqual(orders.cushion_bps.tolist(), [EXIT_LIMIT_BPS])
        bybit = rows.copy()
        changed = bybit["venue"] == BREAK + 4_950_000
        for field in ("bid", "ask"):
            bybit[field][changed] -= 1
        self.assertEqual(breakout(rows, rows, bybit, persistent=True).signals.times.tolist(),
                         [BREAK + 10_000_000])

    def test_delayed_receipt_and_prefix_invariance(self):
        rows = inputs()
        bybit = rows.copy()
        bybit["receive"][bybit["venue"] >= BREAK] += 1
        signal = BREAK + 5_050_000
        for data in (bybit, bybit[bybit["receive"] <= signal]):
            order = breakout(rows, rows, data, persistent=True)
            self.assertEqual(order.signals.times.tolist(), [signal])

    def test_rejects_bad_range_flat_venues_and_thin_touch(self):
        rows = inputs()
        for bybit in (rows[rows["receive"] >= BREAK - 30_000_000], rows[rows["receive"] < BREAK]):
            self.assertFalse(len(breakout(rows, rows, bybit, persistent=True).signals.times))
        thin = rows.copy()
        thin["ask_size"] = 0.1
        self.assertFalse(len(breakout(thin, rows, rows, persistent=True).signals.times))

    def test_one_opportunity_per_side_and_no_reentry_on_same_breakout(self):
        rows = inputs()
        for name in ("bid", "ask"):
            rows[name][(rows["venue"] >= BREAK + 10_000_000) & (rows["venue"] < BREAK + 20_000_000)] -= 2
        order = breakout(rows, rows, rows, persistent=True)
        np.testing.assert_array_equal(order.signals.direction, [1, -1])
        np.testing.assert_array_equal(order.signals.times, [BREAK + 5_000_000, BREAK + 15_000_000])
        fade = breakout(rows, rows, rows, persistent=True, fade=True)
        np.testing.assert_array_equal(fade.signals.direction, [-1, 1])

    def test_earlier_sample_does_not_invoke_forecast_or_development_rules(self):
        quotes = inputs()
        rows = {"TSLA": quotes, "TSLAUSDT": quotes}
        books = {k: Book.observed(v) for k, v in rows.items()}
        with patch("lane_z.tsla_open.control", side_effect=AssertionError):
            result = policies(DAY, rows, books, books["TSLA"], None, False)
        self.assertEqual(list(result), ["v3", "v3_tight"])
        np.testing.assert_array_equal(result["v3_tight"][0].cushion_bps, [2])
        self.assertTrue(result["v3"][1])

    def test_late_venue_updates_survive_clipping_and_padded_prints_are_insufficient(self):
        rows = inputs()
        rows["receive"][-1] = STOP + 8_000_000
        rows["venue"][-1] = STOP + 1_000_000
        prints = [AggressiveTrade(START - 1, START, 1, 100, 1)]
        archive = {"TSLA": rows}, [], prints, {}, Book.observed(rows)
        with patch("lane_z.tsla_open_data.early_inputs", return_value=archive):
            with self.assertRaises(ValueError):
                opening_inputs(None, DAY, "tardis")
            prints.append(AggressiveTrade(START, START, 1, 100, 1))
            sliced = opening_inputs(None, DAY, "tardis")
        self.assertEqual(sliced[0]["TSLA"][-1]["receive"], STOP + 8_000_000)
        self.assertLess(sliced[-1].clock[-1], STOP + 5_000_000)

    def test_basis_adjustment_uses_only_previous_minutes_premium(self):
        q = inputs()
        q = q[(q["receive"] >= START) & (q["receive"] <= BREAK)]
        q["bid"] += 1
        q["ask"] += 1
        _, valid, adjustment = adjusted_quotes(np.full(len(q), 100.), Book.observed(q), q["receive"])
        self.assertTrue(valid.all())
        self.assertTrue(np.isnan(adjustment[:-1]).all())
        self.assertAlmostEqual(adjustment[-1], 100 / 101)

    def test_matching_needs_same_time_and_side(self):
        def orders(times, sides):
            x = np.ones(2)
            return Orders(Signals(np.array(times), np.array(sides), x, x.astype(bool), 2, 2), x)
        a = orders([1, 2], [1, 1])
        self.assertFalse(matched(a, orders([2, 3], [-1, 1])).signals.times.size)
        np.testing.assert_array_equal(matched(a, orders([2, 3], [1, -1])).signals.times, [2])
        with self.assertRaises(ValueError):
            replace(a, cushion_bps=np.array([1., np.nan]))


class OpeningExecutionTests(unittest.TestCase):
    def setUp(self):
        rows = inputs()
        self.orders = breakout(rows, rows, rows, persistent=True)
        self.books = {"TSLA": Book.observed(rows), "TSLAUSDT": Book.observed(rows)}
        self.states = [DepthState(int(t), int(t), ((100.99, 1000),), ((101.09, 1000),))
                       for t in rows["venue"]]

    def test_five_second_exit_clock_starts_at_actual_entry_and_cap_is_binding(self):
        for delay in (500, 750):
            ex = replace(EXEC, delay_ms=delay)
            sim = FixedReplay(DAY, self.books, self.orders.signals, STOP, STOP, ex, self.states, [])
            replay, direction = sim.bind(self.orders, True)
            trade = replay.run(direction).trades[0]
            self.assertEqual(trade.exit_time - trade.entry_time, 5_000_000 + delay * 1000)
            self.assertAlmostEqual(trade.entry_usd / trade.size, 101.09)
            replay, direction = sim.bind(replace(self.orders, cushion_bps=np.array([2.])), True)
            self.assertEqual(replay.run(direction).missed_entries, 1)

    def test_random_delays_count_paths_separately_and_disqualify_incomplete_paths(self):
        paths = []
        for seed in SEEDS:
            sim = MixedReplay(DAY, self.books, self.orders.signals, STOP, STOP, EXEC, self.states, [], seed=seed)
            replay, direction = sim.bind(self.orders, True)
            result = replay.run(direction)
            trade = result.trades[0]
            self.assertIn(trade.exit_time - trade.entry_time, (5_500_000, 5_625_000, 5_750_000))
            paths.append(result)
        summary = delay_summary([paths])
        self.assertEqual(len(summary["paths"]), len(SEEDS))
        self.assertTrue(all(path["fills"] == 1 for path in summary["paths"]))
        paths[0].unknown_entries += 1
        self.assertFalse(delay_summary([paths])["scoreable"])
        self.assertIsNone(delay_summary([paths])["paths"][0]["net_usd"])

    def test_audit_checks_order_side_limit_and_stale_arrival_separately(self):
        rows = inputs()
        t = BREAK + 5_000_000
        original = {"decision": t - 500_000, "entry_time": t, "side": 1, "entry_limit": 101.0}
        trades = [original, dict(original, side=-1, entry_limit=100.99), dict(original, entry_time=STOP+5_000_000)]
        self.assertEqual([x["within_limit"] for x in audit_original(trades, rows)], [False, True, None])


if __name__ == "__main__":
    unittest.main()
