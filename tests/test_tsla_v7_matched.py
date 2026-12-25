"""Fixed order comparisons are independent of later portfolio decisions."""

import unittest
from dataclasses import replace


from lane_z.tsla_depth import top_quote
from lane_z.tsla_v7 import TracedSweep, sequential, subsequent_move
from lane_z.tsla_v7_matched import DELAYS, describe, reprice, starts
from test_replay import START, quote
from test_tsla_blocks import replay
from test_tsla_depth import depth
from test_tsla_events import EXEC, FIRST, candidates, make_book


def sweep(signals, ms, **kwargs):
    return replay(signals, cls=TracedSweep, execution=replace(EXEC, delay_ms=ms), **kwargs)


def books(sim):
    return {"TSLA": make_book([top_quote(q) for q in sim.states]), "TSLAUSDT": sim.leader}


class MatchedTests(unittest.TestCase):
    def test_isolated_price_check_does_not_change_position_or_skip_earlier_orders(self):
        tape = candidates([0, 100_000])
        moves = [depth(FIRST - START + 110_000, [(251., 600)], [(251.01, 600)])]
        blocks = [0, 70_000, 150_000, 250_000, 500_000, 750_000, 1_000_000, 30_150_000]
        rows = None
        for delay in DELAYS:
            sim = sweep(tape, delay, offsets=blocks, extra=moves)
            if rows is None:
                rows = starts([(FIRST, 1), (FIRST + 100_000, 1)], sim.states, books(sim))
            reprice(sim, rows)
            self.assertIsNone(sim.submitted)
            if delay == 50:
                result, submitted = sequential(sim, tape)
                self.assertEqual(submitted, [(FIRST, 1)])
                self.assertEqual(len(result.trades), 1)
        self.assertEqual(rows[0]["delays"]["50"]["outcome"], "filled")
        self.assertEqual(rows[0]["delays"]["100"]["outcome"], "outside_limit")
        self.assertEqual(rows[1]["delays"]["50"]["outcome"], "outside_limit")
        self.assertEqual(describe(rows)["by_delay"]["100"]["lost_from_50"], 1)

    def test_missing_clock_and_funding_are_not_price_misses(self):
        tape = candidates([0])
        sim = sweep(tape, 100, offsets=[0, 601_000, 32_000_000])
        rows = starts([(FIRST, 1)], sim.states, books(sim))
        reprice(sim, rows)
        reprice(sweep(tape, 750, flat_by=FIRST + 41_000_000), rows)
        self.assertEqual(rows[0]["delays"]["100"], {"outcome": "unknown"})
        self.assertEqual(rows[0]["delays"]["750"], {"outcome": "ineligible"})
        self.assertEqual(describe([])["by_delay"]["50"]["median_match_ms"], None)

    def test_retrospective_prices_do_not_set_decision_limit(self):
        tape = candidates([0])
        changed = depth(FIRST - START, [(251., 500)], [(251.01, 500)])
        sim = sweep(tape, 100)
        history = books(sim)
        rows = starts([(FIRST, 1)], [changed], history)
        self.assertTrue(rows[0]["already_outside_limit"])
        self.assertGreater(rows[0]["venue_move_at_send_bps"], 2)
        with self.assertRaises(ValueError):
            starts([(FIRST, 1), (FIRST, -1)], sim.states, history)

    def test_after_signal_check_respects_receipt_and_side(self):
        signals = candidates([0, 1_000_000])
        signals.direction[1] = -1
        leader = make_book([quote(FIRST, FIRST), quote(FIRST + 40_000, FIRST + 500_001, 101, 101.01),
                            quote(FIRST + 1_100_000, FIRST + 1_200_000, 100, 100.01)])
        stats = subsequent_move(leader, signals)
        self.assertEqual((stats["same_direction"], stats["unchanged"]), (1, 1))
        self.assertEqual((stats["unknown"], stats["opposite"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
