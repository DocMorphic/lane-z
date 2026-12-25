import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from lane_z.data import QUOTE_DTYPE
from lane_z.tsla_arrival import event_priority_stress, stale_liquidity_stress
from lane_z.tsla_cadence import main
from lane_z.tsla_depth import DepthReplay, top_quote
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_execution import EXECUTION, execution_summary
from test_replay import START, STEP, make_session
from test_tsla_depth import depth


def snapshot(offset, lots=500):
    return depth(offset, [(249.99, lots)], [(250.00, lots)])


def trade(offset, side, price, lots):
    return AggressiveTrade(START + offset, START + offset + 100_000, side, price, lots)


class ArrivalTests(unittest.TestCase):
    def setUp(self):
        self.grid = START + np.arange(100) * STEP
        self.direction = np.zeros(len(self.grid), dtype=np.int8)
        self.direction[0] = 1

    def simulator(self, states, trades=()):
        session = make_session([top_quote(state) for state in states], self.grid)
        return DepthReplay(session, EXECUTION, states, trades)

    def test_expiry_uses_arrival_age_and_keeps_attempts_on_both_sides(self):
        for side in (-1, 1):
            for offset, filled in ((249_999, 0), (250_000, 1)):
                sim = self.simulator([snapshot(0), snapshot(offset), snapshot(5_500_000), snapshot(6_000_000)])
                stressed = stale_liquidity_stress(sim)
                result = stressed.run(side * self.direction)
                self.assertEqual(result.attempts, 1)
                self.assertEqual(result.unknown_entries, 0)
                self.assertEqual(result.missed_entries, 1 - filled)
                self.assertEqual(len(result.trades), filled)
                self.assertEqual(len(sim.run(side * self.direction).trades), 1)

    def test_coverage_gap_remains_unknown_under_either_stress(self):
        sim = self.simulator([snapshot(0)])
        for stress in (stale_liquidity_stress, event_priority_stress):
            result = stress(sim).run(self.direction)
            self.assertEqual(result.unknown_entries, 1)
            self.assertFalse(execution_summary([result])["scoreable"])

    def test_expired_exit_retries_and_can_remain_unresolved(self):
        states = [snapshot(0), snapshot(500_000), snapshot(5_500_000)]
        sim = self.simulator([*states, snapshot(7_000_000)])
        result = stale_liquidity_stress(sim).run(self.direction)
        self.assertEqual(result.delayed_exits, 1)
        self.assertEqual(result.trades[0].exit_time, START + 7_000_000)
        self.assertEqual(sim.run(self.direction).trades[0].exit_time, START + 6_000_000)
        sim = self.simulator([*states, snapshot(17_000_000)])
        result = stale_liquidity_stress(sim).run(self.direction)
        self.assertEqual(result.unresolved_positions, 1)
        self.assertFalse(execution_summary([result])["scoreable"])

    def test_only_first_event_competes_and_all_its_prints_count(self):
        states = [snapshot(0), snapshot(300_000), snapshot(900_000)]
        prints = [
            trade(300_000, 1, 250, 500),  # already reflected in the snapshot
            trade(450_000, 1, 250, 50),
            trade(570_000, 1, 250, 100),
            trade(570_000, 1, 250, 150),
            trade(570_001, 1, 250.01, 1),
        ]
        sim = self.simulator(states, prints)
        stressed = event_priority_stress(sim)
        self.assertEqual(stressed.enter(0, 1), (400, 200, 250.0))
        self.assertEqual(sim.enter(0, 1), (400, 400, 250.0))
        self.assertIs(stressed.session, sim.session)
        self.assertEqual(stressed.arrival[0], START + 500_000)

    def test_exact_arrival_event_stops_priority_and_never_credits_new_depth(self):
        states = [snapshot(0), snapshot(300_000, 100), snapshot(600_000)]
        for prints, expected in (
            ([trade(500_000, 1, 250, 50), trade(550_000, 1, 250.01, 1)], 50),
            ([trade(600_001, 1, 250.01, 1)], 100),
            ([trade(600_000, 1, 250.01, 1)], 0),
        ):
            stressed = event_priority_stress(self.simulator(states, prints))
            self.assertEqual(stressed.enter(0, 1)[1], expected)

    def test_priority_horizon_and_exit_retries(self):
        states = [snapshot(0), snapshot(450_000), snapshot(5_500_000), snapshot(7_000_000)]
        for offset, expected in ((6_250_000, 7_000_000), (6_250_001, 6_000_000)):
            sim = self.simulator(states, [trade(offset, -1, 249.98, 1)])
            result = event_priority_stress(sim).run(self.direction)
            self.assertEqual(result.trades[0].exit_time, START + expected)
            self.assertEqual(sim.run(self.direction).trades[0].exit_time, START + 6_000_000)

    def test_invalid_stress_parameters(self):
        sim = self.simulator([snapshot(0)])
        for age in (-1, EXECUTION.max_venue_age_ms + 1):
            with self.assertRaises(ValueError):
                stale_liquidity_stress(sim, age)
        for horizon in (-1, EXECUTION.delay_ms):
            with self.assertRaises(ValueError):
                event_priority_stress(sim, horizon)

    def test_cli_stress_is_opt_in_for_primary_regular_and_open_only(self):
        states = [snapshot(i * STEP) for i in range(760)]
        quotes = np.array([top_quote(state) for state in states], dtype=QUOTE_DTYPE)
        rows = {name: quotes for name in ("TSLA", "AAPL", "MSFT", "XYZ100", "TSLAUSDT")}
        archive = rows, states, [], {"files": []}
        day = "2026-12-03"
        keys = {"50ms_stale_liquidity", "50ms_event_priority"}
        bounds = START, START, START + 65_000_000, None
        with TemporaryDirectory() as temporary, patch("lane_z.tsla_cadence.window_bounds", return_value=bounds):
            for source, loader in (("tardis", "tardis_inputs"), ("cryptohft", "load_archive")):
                reports = []
                for flag in ([], ["--arrival-stress"]):
                    output = Path(temporary) / f"{source}-{len(flag)}.json"
                    args = ["tsla_cadence", "--root", temporary, "--source", source,
                            "--days", day, "--output", str(output), *flag]
                    with patch("sys.argv", args), patch(f"lane_z.tsla_cadence.{loader}", return_value=archive):
                        main()
                    reports.append(json.loads(output.read_text()))
                baseline, stressed = reports
                self.assertNotIn("liquidity_age_ms", baseline["exploratory_checks"])
                self.assertEqual(stressed["exploratory_checks"]["liquidity_age_ms"], 250)
                self.assertEqual(stressed["exploratory_checks"]["event_priority_ms"], 250)
                for name, rules in stressed["by_day"][day]["scenarios"].items():
                    original = baseline["by_day"][day]["scenarios"][name]
                    expected = keys if name in ("regular", "open") else set()
                    self.assertEqual(set(rules) - set(original), expected)
                    self.assertEqual({k: v for k, v in rules.items() if k not in keys}, original)
                    for key in expected:
                        self.assertIn("trades", rules[key])
                        self.assertIn(key, stressed["summary"][name])


if __name__ == "__main__":
    unittest.main()
