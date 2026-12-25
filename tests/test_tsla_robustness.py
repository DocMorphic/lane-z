import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

from lane_z.replay import ReplayResult
from lane_z.tsla_depth import top_quote
from lane_z.tsla_execution import EXECUTION, REPLAY_FEATURES
from lane_z.tsla_robustness import LEADER, ReversalExit, study, summarize_period
from test_replay import START, STEP, make_session
from test_tsla_depth import depth


class TslaRobustnessTest(unittest.TestCase):
    def simulate(self, side, change):
        grid = START + np.arange(180) * STEP
        states = [depth(i * STEP, [(250.00, 500)], [(250.01, 500)]) for i in range(len(grid))]
        session = make_session([top_quote(state) for state in states], grid)
        cross = np.zeros((len(grid), len(REPLAY_FEATURES)))
        cross[22, LEADER] = change  # decision + 500 ms latency + 5 seconds
        cross[23:, LEADER] = -side  # a later update must not change this decision
        session = replace(session, features=replace(session.features, cross=cross))
        sim = ReversalExit(session, replace(EXECUTION, hold_ms=30_000), states)
        direction = np.zeros(len(grid), dtype=np.int8)
        direction[0] = side
        return sim.run(direction)

    def test_check_from_fill_with_two_order_delays_and_no_lookahead(self):
        for side in (-1, 1):
            for move, exit_offset in ((-side, 6), (0, 31), (side, 31), (np.nan, 31)):
                result = self.simulate(side, move)
                self.assertEqual(len(result.trades), 1)
                self.assertEqual(result.trades[0].entry_time, START + 500_000)
                self.assertEqual(result.trades[0].exit_time, START + exit_offset * 1_000_000)
                self.assertEqual(result.delayed_exits, 0)

    def test_cost_stress_uses_executed_turnover_without_changing_trades(self):
        days = [self.simulate(1, -1), self.simulate(-1, 0), ReplayResult([])]
        stats = summarize_period(days, EXECUTION)
        self.assertEqual(stats["early_closes"], 1)
        self.assertEqual(stats["zero_fill_days"], 1)
        turnover = (.399 + .4) * (250 + 250.01)
        self.assertAlmostEqual(stats["turnover_usd"], turnover)
        self.assertAlmostEqual(stats["net_at_1bp_slippage_per_leg_usd"], stats["net_usd"] - .5e-4 * turnover)
        self.assertAlmostEqual(stats["net_at_9bp_fee_per_leg_usd"], stats["net_usd"] - 8.1e-4 * turnover)
        self.assertAlmostEqual(stats["net_usd"], (stats["break_even_slippage_bps_per_leg"] - .5) * turnover / 1e4)

    def test_any_unscored_day_blocks_period_pnl(self):
        for field in ("unknown_entries", "unresolved_positions", "funding_crossings"):
            days = [self.simulate(1, 0), ReplayResult([], **{field: 1})]
            summary = summarize_period(days, EXECUTION)
            self.assertFalse(summary["scoreable"])
            self.assertNotIn("net_usd", summary)

    def test_duplicate_dates_cannot_be_counted_twice(self):
        model = Path("results/tsla-execution-500ms.json").read_bytes()
        with self.assertRaises(ValueError):
            study(None, model, ["2026-12-03", "2026-12-03"])


if __name__ == "__main__":
    unittest.main()
