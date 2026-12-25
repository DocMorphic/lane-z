import csv
import gzip
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from lane_z.data import US_PER_HOUR
from lane_z.replay import summarize
from lane_z.tsla_depth import DepthReplay, hold_comparison_mask, top_quote
from lane_z.tsla_depth_data import (
    BOOK_FIELDS, CLOCK_FIELDS, SNAPSHOT_FIELDS, TRADE_FIELDS, AggressiveTrade, DepthState, load_tape,
)
from lane_z.tsla_execution import EXECUTION, labels
from test_replay import START, STEP, make_session, quote


def depth(offset, bids, asks):
    time = START + offset
    return DepthState(time, time, tuple(bids), tuple(asks))


class TslaDepthReplayTest(unittest.TestCase):
    def setUp(self):
        self.grid = START + np.arange(81) * STEP
        self.direction = np.zeros(len(self.grid), dtype=np.int8)
        self.direction[0] = 1

    def simulator(self, states, trades=(), execution=EXECUTION, observed_before=(), **kwargs):
        observed = [*observed_before, *(top_quote(state) for state in states)]
        session = replace(make_session(observed, self.grid), symbol="TSLA")
        return DepthReplay(session, execution, states, trades, **kwargs)

    def test_legacy_sweep_only_debits_intervening_prints_on_same_side_and_price(self):
        bids = [(249.90, 600)]
        asks = [(250.00, 120), (250.025, 250), (250.035, 700)]
        states = [depth(0, bids, asks), depth(750_000, bids, asks)]
        trades = [
            AggressiveTrade(START, START, 1, 250.00, 100),
            AggressiveTrade(START + 100_000, START + 100_000, -1, 250.00, 90),
            AggressiveTrade(START + 200_000, START + 200_000, 1, 250.00, 20),
            AggressiveTrade(START + 300_000, START + 300_000, 1, 250.025, 50),
            AggressiveTrade(START + 400_000, START + 400_000, 1, 250.01, 500),
            AggressiveTrade(START + 500_000, START + 600_000, 1, 250.025, 10),
            AggressiveTrade(START + 500_001, START + 600_001, 1, 250.025, 200),
        ]
        sim = self.simulator(states, trades, legacy_exact_prints=True)

        lots, price = sim.cross(0, 1, 250.03, 400)
        self.assertEqual(lots, 290)
        self.assertAlmostEqual(price, (100 * 250 + 190 * 250.025) / 290)

    def test_trade_through_removes_better_prices_and_debits_boundary_on_both_sides(self):
        bids = [(249.99, 150), (249.98, 220), (249.97, 500)]
        asks = [(250.01, 150), (250.02, 220), (250.03, 500)]
        states = [depth(0, bids, asks), depth(750_000, bids, asks)]
        for side, boundary in ((1, 250.02), (-1, 249.98)):
            beyond = boundary + side * .01
            prints = [
                AggressiveTrade(START, START, side, beyond, 1),
                AggressiveTrade(START + 500_000, START + 600_000, side, boundary, 20),
                AggressiveTrade(START + 500_001, START + 600_000, side, beyond, 1),
            ]
            sim = self.simulator(states, prints)
            self.assertEqual(sim.cross(0, side, boundary, 400), (200, boundary))
            self.assertEqual(sim.cross(0, side, 250 + side * .01, 400), (0, 0.0))
            # The next published snapshot may display replenished liquidity.
            self.assertEqual(sim.cross(1, side, boundary, 400)[0], 370)

    def test_trade_at_opposite_touch_invalidates_level_even_on_equal_price(self):
        bids, asks = [(249.99, 200)], [(250.01, 200)]
        states = [depth(0, bids, asks), depth(750_000, bids, asks)]
        for side, price in ((1, 250.01), (-1, 249.99)):
            prints = [AggressiveTrade(START + 100_000, START + 200_000, -side, price, 1)]
            self.assertEqual(self.simulator(states, prints).cross(0, side, price, 200)[0], 0)

    def test_trade_through_at_exit_requires_fresh_liquidity(self):
        bids, asks = [(249.99, 500)], [(250.01, 500)]
        states = [depth(offset, bids, asks) for offset in (0, 500_000, 5_500_000, 7_000_000)]
        prints = [AggressiveTrade(START + 5_900_000, START + 6_100_000, -1, 249.98, 1)]
        result = self.simulator(states, prints).run(self.direction)
        self.assertEqual(result.delayed_exits, 1)
        self.assertEqual(result.trades[0].exit_time, START + 7_000_000)

    def test_exit_retry_does_not_reuse_depth_and_charges_both_legs_on_actual_notional(self):
        states = [
            depth(0, [(249.90, 600)], [(250.00, 400)]),
            depth(500_000, [(249.90, 600)], [(250.01, 150), (250.04, 250)]),
            depth(5_500_000, [(250.20, 200)], [(250.23, 400)]),
            depth(6_000_000, [(250.20, 200)], [(250.23, 400)]),
            depth(7_000_000, [(250.20, 200)], [(250.23, 400)]),
            depth(8_000_000, [(250.20, 200), (250.15, 200)], [(250.23, 400)]),
        ]
        sim = self.simulator(states)
        result = sim.run(self.direction)
        self.assertEqual(result.delayed_exits, 1)
        self.assertEqual(result.unresolved_positions, 0)
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        self.assertEqual(trade.exit_time, START + 8_000_000)
        self.assertAlmostEqual(trade.size, 0.4)

        entry = .15 * 250.01 + .25 * 250.04
        exit_proceeds = .2 * 250.20 + .2 * 250.15
        turnover = entry + exit_proceeds
        result_summary = summarize([result])
        self.assertAlmostEqual(trade.entry_usd, entry)
        self.assertAlmostEqual(result_summary["gross_before_fees_usd"], exit_proceeds - entry)
        self.assertAlmostEqual(result_summary["fees_usd"], turnover * 0.9 / 10_000)
        self.assertAlmostEqual(result_summary["slippage_reserve_usd"], turnover * 0.5 / 10_000)
        filled, net = labels(sim, np.array([0]), self.direction)
        self.assertEqual(filled[0], 1)
        self.assertAlmostEqual(net[0], result_summary["net_usd"])

    def test_uncovered_or_stale_arrivals_are_unknown(self):
        bids, asks = [(249.90, 600)], [(250.00, 400)]
        states = [depth(600_000, bids, asks), depth(3_000_000, bids, asks)]
        execution = replace(EXECUTION, max_venue_age_ms=250)
        observed_before = [quote(START, START, bid=249.90, ask=250.00)]
        sim = self.simulator(states, execution=execution, observed_before=observed_before)

        indices = np.array([0, 3, 10, 11])
        np.testing.assert_array_equal(sim.valid[indices], [False, False, True, False])
        directions = np.ones(len(self.grid), dtype=np.int8)
        filled, net = labels(sim, indices, directions)
        self.assertTrue(np.all(np.isnan(filled[[0, 1, 3]])))
        self.assertTrue(np.all(np.isnan(net[[0, 1, 3]])))
        self.assertEqual(filled[2], 1)
        result = sim.run(self.direction)
        self.assertEqual(result.unknown_entries, 1)
        self.assertEqual(result.missed_entries, 1)

    def test_longer_holds_keep_the_entry_and_move_the_exit(self):
        self.grid = START + np.arange(180) * STEP
        direction = np.zeros(len(self.grid), dtype=np.int8)
        direction[0] = 1
        states = [
            depth(0, [(249.90, 600)], [(250.00, 400)]),
            depth(500_000, [(249.90, 600)], [(250.00, 400)]),
            depth(15_500_000, [(250.10, 600)], [(250.13, 400)]),
            depth(16_000_000, [(250.10, 600)], [(250.13, 400)]),
            depth(30_500_000, [(250.30, 600)], [(250.33, 400)]),
            depth(31_000_000, [(250.30, 600)], [(250.33, 400)]),
        ]
        trades = [
            self.simulator(states, execution=replace(EXECUTION, hold_ms=hold)).run(direction).trades[0]
            for hold in (15_000, 30_000)
        ]
        self.assertEqual([trade.entry_time for trade in trades], [START + 500_000] * 2)
        self.assertEqual([trade.exit_time for trade in trades], [START + 16_000_000, START + 31_000_000])
        self.assertAlmostEqual(trades[1].gross_usd - trades[0].gross_usd, .4 * .2)

    def test_common_window_keeps_final_retry_before_funding_and_inside_depth(self):
        boundary = 3 * US_PER_HOUR
        start = boundary - 42_000_000
        grid = start + np.arange(200) * STEP
        session = make_session([quote(start, start)], grid)
        execution = replace(EXECUTION, hold_ms=30_000)

        funded = hold_comparison_mask(session, execution, int(grid[-1]))
        covered = hold_comparison_mask(session, execution, boundary - 500_000)
        np.testing.assert_array_equal(funded[:5], [True, True, True, True, False])
        np.testing.assert_array_equal(covered[:5], [True, True, True, False, False])


class TslaDepthTapeTest(unittest.TestCase):
    day = "2026-09-01"

    def write(self, root, kind, fields, records):
        path = root / f"{self.day}-XYZ-TSLA-{kind}.csv.gz"
        with gzip.open(path, "wt", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(CLOCK_FIELDS + fields)
            writer.writerows(("hyperliquid", "XYZ:TSLA", *record) for record in records)

    def snapshot(self, venue, receipt, ask):
        return venue, receipt, *ask, 249.90, .60, *(("",) * 16)

    def test_loader_reconciles_verified_snapshots_removes_size_and_deduplicates_trade(self):
        update = START + 100_000
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write(root, "incremental_book_L2", BOOK_FIELDS, [
                (START, START + 10, "true", "bid", 249.90, .60),
                (START, START + 10, "true", "ask", 250, .20),
                (update, update + 10, "false", "ask", 250, 0),
                (update, update + 10, "false", "ask", 250.02, .25),
            ])
            self.write(root, "book_snapshot_5", SNAPSHOT_FIELDS, [
                self.snapshot(START, START + 10, (250, .20)),
                self.snapshot(update, update + 10, (250.02, .25)),
            ])
            self.write(root, "trades", TRADE_FIELDS, [
                (update, update + 11, "a", "buy", 250, .10),
                (update, update + 12, "a", "buy", 250, .10),
                (update, update + 13, "b", "sell", 249.90, .03),
            ])
            states, trades, audit = load_tape(root, self.day)

        self.assertEqual(len(states), 2)
        self.assertEqual(states[1].asks, ((250.02, 250),))
        self.assertEqual(audit["depth"]["snapshots_verified"], 2)
        self.assertEqual(audit["trades"]["duplicate_prints"], 1)
        self.assertEqual(trades, [
            AggressiveTrade(update, update + 11, 1, 250, 100),
            AggressiveTrade(update, update + 13, -1, 249.90, 30),
        ])


if __name__ == "__main__":
    unittest.main()
