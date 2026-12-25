import unittest
from dataclasses import replace
from pathlib import Path

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE, timestamp
from lane_z.replay import run_interleaved
from lane_z.tsla_cadence import (
    CADENCE_MS, compare, competing_prints_first, eligible_for_window, ledger, study, window_bounds,
)
from lane_z.tsla_depth import top_quote
from lane_z.tsla_depth_data import AggressiveTrade
from lane_z.tsla_execution import EXECUTION, REPLAY_FEATURES
from lane_z.tsla_robustness import LEADER, ReversalExit
from test_replay import START, STEP, make_session
from test_tsla_depth import depth


EXEC = replace(EXECUTION, hold_ms=30_000)


def schedule(offset_ms, signals, states, *, reversal=False):
    grid = START + offset_ms * 1000 + np.arange(270) * STEP
    session = make_session([top_quote(state) for state in states], grid)
    cross = np.zeros((len(grid), len(REPLAY_FEATURES)))
    if reversal:
        cross[22, LEADER] = -1
    session = replace(session, features=replace(session.features, cross=cross))
    direction = np.zeros(len(grid), dtype=np.int8)
    direction[signals] = 1
    return ReversalExit(session, EXEC, states), direction


class CadenceTests(unittest.TestCase):
    def setUp(self):
        self.states = [depth(i * STEP, [(250.00, 500)], [(250.01, 500)]) for i in range(271)]

    def test_interleaving_keeps_original_grid_for_exit_and_one_global_position(self):
        schedules = [
            schedule(0, [1, 26, 27], self.states),
            schedule(100, [0, 25], self.states),
            schedule(50, [0], self.states, reversal=True),
        ]
        report = run_interleaved(schedules)
        self.assertEqual(report.attempts, 2)
        first, second = report.trades
        self.assertEqual(first.decision, START + 50_000)
        self.assertEqual(first.entry_time, START + 550_000)
        self.assertEqual(first.exit_time, START + 6_050_000)
        self.assertEqual(second.decision, START + 6_750_000)
        self.assertEqual(second.exit_time, second.decision + 31_000_000)

    def test_miss_blocks_other_phases_until_acknowledged(self):
        self.states[2] = depth(2 * STEP, [(251.00, 500)], [(251.01, 500)])
        report = run_interleaved([
            schedule(50, [0, 4], self.states),
            schedule(0, [1, 4], self.states),
        ])
        self.assertEqual(report.attempts, 2)
        self.assertEqual(report.missed_entries, 1)
        self.assertEqual(report.trades[0].decision, START + 1_050_000)

    def test_unresolved_position_halts_every_phase(self):
        report = run_interleaved([
            schedule(50, [0], self.states[:10]),
            schedule(0, [220], self.states),
        ])
        self.assertEqual(report.unresolved_positions, 1)
        self.assertEqual(report.attempts, 1)
        self.assertFalse(report.trades)

    def test_open_and_close_have_warmup_and_space_for_all_retries(self):
        day = "2026-12-03"
        for label in ("open", "close"):
            warm, start, stop, _ = window_bounds(day, label)
            session = schedule(0, [1], self.states)[0].session
            grid = np.arange(warm, stop + 120_000_000, STEP)
            session = replace(session, day=day, grid=grid, signal_end=stop)
            eligible = eligible_for_window(session, EXEC, grid[-1], label)
            self.assertEqual(grid[eligible][0], start)
            self.assertEqual(grid[eligible][-1], stop - 41_000_000 - STEP)

    def test_first_signal_tracks_receipt_and_keeps_five_second_return(self):
        day = "2026-12-03"
        start = timestamp(day, 9, 30)
        grid = np.arange(start - 60_000_000, start + 310_000_000, STEP)
        states = [depth(int(t - START), [(250.00, 500)], [(250.01, 500)]) for t in grid]
        quotes = np.array([top_quote(state) for state in states], dtype=QUOTE_DTYPE)
        rows = {s: quotes for s in ("TSLA", "AAPL", "MSFT", "XYZ100")}
        leader = quotes.copy()
        changed = grid >= start
        leader["receive"][changed] += 51_000
        leader["bid"][changed] += 1
        leader["ask"][changed] += 1
        rows["TSLAUSDT"] = leader

        class Reference:
            def predict(self, features):
                return np.where(features[:, LEADER] > 10, 10.0, 0.0)

        for lag, expected_ms in [(0, 100), (125, 200), (250, 350)]:
            runs = compare(day, rows, states, [], Reference(), EXEC, "open", feed_delay_ms=lag)
            self.assertEqual(runs["50ms"].trades[0].decision, start + expected_ms * 1000)
            self.assertEqual(runs["250ms"].trades[0].decision, start + (2 if lag == 250 else 1) * STEP)
            self.assertEqual(runs["50ms"].trades[0].exit_time, start + expected_ms * 1000 + 31_000_000)
            self.assertEqual(runs["50ms_age_guard"].attempts, int(lag < 250))
        self.assertEqual(int(leader["receive"][changed][0]), start + 51_000)
        self.assertEqual(CADENCE_MS, 50)

    def test_competing_trade_stress_never_overwrites_primary_execution(self):
        sim, direction = schedule(0, [0], self.states)
        for offset, expected in ((550_000, 0), (550_001, 1)):
            stamp = START + offset
            trade = AggressiveTrade(stamp, stamp + 100_000, 1, 250.02, 10)
            base = ReversalExit(sim.session, EXEC, self.states, [trade])
            stress = competing_prints_first(base, np.array([stamp]))
            self.assertEqual(len(stress.run(direction).trades), expected)
            self.assertEqual(len(base.run(direction).trades), 1)
            self.assertEqual(stress.arrival[0], START + 500_000)

    def test_next_snapshot_is_only_an_audit_and_never_a_fill_requirement(self):
        self.states[3] = depth(750_000, [(251.00, 500)], [(251.01, 500)])
        sim, direction = schedule(0, [0], self.states)
        result = sim.run(direction)
        observed = Book.observed(sim.session.venue.rows)
        clocks = np.array([state.venue for state in self.states])
        report = ledger(result, clocks, self.states, observed, EXEC)
        self.assertEqual(report["round_trips"], 1)
        confirmation = report["trades"][0]["next_snapshot_diagnostic"]
        self.assertFalse(confirmation["enough_size_within_original_limit"])
        self.assertEqual(confirmation["lag_ms"], 250)
        self.assertEqual(sim.run(direction), result)

    def test_no_duplicate_sessions(self):
        raw = Path("results/tsla-execution-500ms.json").read_bytes()
        with self.assertRaises(ValueError):
            study(None, raw, "cryptohft", ["2026-12-03"] * 2)


if __name__ == "__main__":
    unittest.main()
