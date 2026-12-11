import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np

from lane_z.equity_fast import published
from lane_z.replay import Execution, IocReplay, replay
from lane_z.tsla_execution import labels
from test_replay import START, STEP, make_session, quote


class TslaExecutionTest(unittest.TestCase):
    def setUp(self):
        self.execution = Execution(hold_ms=5000, delay_ms=500, fee_bps=0.9, slippage_bps=0.5)
        self.grid = START + np.arange(81) * STEP
        self.direction = np.zeros(len(self.grid), dtype=np.int8)
        self.direction[0] = 1

    def simulator(self, *rows):
        session = replace(make_session(list(rows), self.grid), symbol="TSLA")
        return IocReplay(session, self.execution, exit_retry_ms=10_000, require_capture=True)

    def test_receipt_limits_decisions_and_venue_time_controls_500_ms_match(self):
        sim = self.simulator(
            quote(START, START, bid=249.90, ask=250.00),
            quote(START + 500_000, START + 700_000, bid=249.91, ask=250.02, ask_size=0.25),
            quote(START + 500_001, START + 700_001, bid=251.90, ask=252.00),
        )
        self.assertAlmostEqual(sim.session.features.quote["ask"][0], 250.00)
        self.assertAlmostEqual(sim.session.features.quote["ask"][2], 250.00)
        self.assertAlmostEqual(sim.session.features.quote["ask"][3], 252.00)
        self.assertEqual(sim.arrival[0], START + 500_000)
        self.assertEqual(sim.enter(0, 1), (400, 250, 250.02))

    def test_independent_label_matches_partial_round_trip_and_both_leg_costs(self):
        sim = self.simulator(
            quote(START, START, bid=249.90, ask=250.00),
            quote(START + 500_000, START + 600_000, bid=249.91, ask=250.02, ask_size=0.25),
            quote(START + 5_250_000, START + 5_250_000, bid=250.20, ask=250.23),
            quote(START + 6_000_000, START + 6_000_000, bid=250.18, ask=250.22, bid_size=0.10),
            quote(START + 7_000_000, START + 7_000_000, bid=250.22, ask=250.26),
        )
        filled, net = labels(sim, np.array([0]), self.direction)
        result = sim.run(self.direction)
        self.assertEqual(result.partial_entries, 1)
        self.assertEqual(result.delayed_exits, 1)
        self.assertEqual(len(result.trades), 1)
        trade = result.trades[0]
        self.assertEqual(trade.entry_time, START + 500_000)
        self.assertEqual(trade.exit_time, START + 7_000_000)
        self.assertAlmostEqual(trade.size, 0.25)
        entry_usd = 0.25 * 250.02
        exit_usd = 0.10 * 250.18 + 0.15 * 250.22
        self.assertAlmostEqual(trade.gross_usd, exit_usd - entry_usd)
        self.assertAlmostEqual(trade.fees_usd, (entry_usd + exit_usd) * 0.9 / 10_000)
        self.assertAlmostEqual(trade.slippage_usd, (entry_usd + exit_usd) * 0.5 / 10_000)
        self.assertEqual(filled[0], 1)
        self.assertAlmostEqual(net[0], trade.net_usd)

    def test_known_miss_and_arrival_past_capture_have_distinct_labels(self):
        initial = quote(START, START, bid=249.90, ask=250.00)
        known_miss = quote(START + 500_000, START + 500_000, bid=250.90, ask=251.00)
        sim = self.simulator(initial, known_miss)
        filled, net = labels(sim, np.array([0]), self.direction)
        np.testing.assert_array_equal(filled, [0.0])
        np.testing.assert_array_equal(net, [0.0])
        result = sim.run(self.direction)
        self.assertEqual(result.missed_entries, 1)
        self.assertEqual(result.unknown_entries, 0)

        capture_end = quote(START + STEP, START + STEP, bid=249.90, ask=250.00)
        sim = self.simulator(initial, capture_end)
        filled, net = labels(sim, np.array([0]), self.direction)
        self.assertTrue(np.isnan(filled[0]))
        self.assertTrue(np.isnan(net[0]))
        result = sim.run(self.direction)
        self.assertEqual(result.missed_entries, 1)
        self.assertEqual(result.unknown_entries, 1)

    def test_entry_fill_with_exit_outside_retry_budget_is_unresolved(self):
        sim = self.simulator(
            quote(START, START, bid=249.90, ask=250.00),
            quote(START + 500_000, START + 500_000, bid=249.91, ask=250.02),
            quote(START + 17_000_000, START + 17_000_000, bid=250.20, ask=250.23),
            quote(START + 18_000_000, START + 18_000_000, bid=250.22, ask=250.26),
        )
        filled, net = labels(sim, np.array([0]), self.direction)
        self.assertEqual(filled[0], 1)
        self.assertTrue(np.isnan(net[0]))
        result = sim.run(self.direction)
        self.assertEqual(result.unresolved_positions, 1)
        self.assertFalse(result.trades)

        legacy = replay(sim.session, self.direction, self.execution)
        self.assertEqual(legacy.unresolved_positions, 0)
        self.assertEqual(legacy.delayed_exits, 1)
        self.assertEqual(len(legacy.trades), 1)
        self.assertEqual(legacy.trades[0].exit_time, START + 18_000_000)

    def test_published_defaults_to_replay_costs_and_can_reproduce_legacy_gate(self):
        sim = self.simulator(quote(START, START, bid=249.975, ask=250.025))
        key = (sim.session.day, sim.session.symbol)
        prediction = np.full(len(self.grid), np.nan)
        prediction[0] = 4.5  # A 2 bp spread gives 4.3 bp legacy and 4.8 bp matched gates.
        report = {"execution_assumptions": {"cross_base": {"hold_ms": 5000}},
                  "reference_policy": {"margin_bps": 0.0}}
        with (
            patch("lane_z.equity_fast.load_sessions", return_value=({key: sim.session}, [])),
            patch("lane_z.equity_fast.frozen_models"),
            patch("lane_z.equity_fast.predictions", return_value={key: {"cross": prediction}}),
        ):
            matched = published(None, None, None, report, 500, 0, sim.session.day)
            legacy = published(None, None, None, report, 500, 0, sim.session.day, legacy_gate=True)

        self.assertEqual(matched["performance"]["all"]["attempts"], 0)
        self.assertEqual(legacy["performance"]["all"]["attempts"], 1)
        self.assertEqual(legacy["coverage"]["TSLA"]["entries_clearing_actual_cost_gate"], 0)


if __name__ == "__main__":
    unittest.main()
