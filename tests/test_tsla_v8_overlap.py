"""Verify that the snapshot comparison changes execution and leaves decisions alone."""

import hashlib
import json
import unittest
from dataclasses import replace

import numpy as np

from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_v4 import EXEC
from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v7 import TracedSweep, sequential
from lane_z.tsla_v8_overlap import DAY, DELAYS, V7_SHA256, book_audit, paired, portfolio
from test_replay import START, STEP
from test_tsla_depth import depth
from test_tsla_events import FIRST, candidates
from test_tsla_v7_matched import books, sweep


def simulations(signals, extra, prints=()):
    blocks = np.arange(330) * 100_000
    merged = sweep(signals, 100, offsets=blocks, extra=[extra], prints=prints)
    coarse = [s for s in merged.states if (s.venue - FIRST) % (2 * STEP) == 0]
    alt = TracedSweep("2026-12-03", books(merged), signals, FIRST + 35_000_000, None,
                      replace(EXEC, delay_ms=100), coarse, prints, blocks=FIRST + blocks)
    return merged, alt


class OverlapTests(unittest.TestCase):
    def test_isolated_trials_follow_merged_submissions_even_while_snapshot_portfolio_busy(self):
        signals = candidates([0, 500_000])
        changed = depth(FIRST - START + 100_000, [(250., 500)], [(251., 500)])
        merged, coarse = simulations(signals, changed)
        _, original = sequential(merged, signals)
        _, other = sequential(coarse, signals)
        self.assertEqual(original, [(FIRST, 1), (FIRST + 500_000, 1)])
        self.assertEqual(other, [(FIRST, 1)])
        counts = paired(merged, coarse, original)
        self.assertEqual(counts["v7_rows_snapshot_columns"]["miss"]["full"], 1)
        self.assertEqual(counts["v7_rows_snapshot_columns"]["full"]["full"], 1)
        self.assertEqual(counts["fill_disagreements"], 1)
        self.assertEqual(counts["snapshot_known_lots"], 2 * counts["v7_known_lots"])
        self.assertEqual(book_audit(merged.states, coarse.states)["snapshots"]["median_spacing_ms"], 500)
        with self.assertRaises(ValueError):
            book_audit(merged.states, merged.states)
        coarse.observed["ask"][coarse.entries[0]] += 1
        with self.assertRaises(ValueError):
            paired(merged, coarse, original)

    def test_intervening_print_reduces_snapshot_only_and_is_not_debited_twice(self):
        signals = candidates([0])
        changed = depth(FIRST - START + 100_000, [(250., 500)], [(250.01, 500)])
        trade = AggressiveTrade(FIRST + 50_000, FIRST + 60_000, 1, 250.01, 400)
        merged, coarse = simulations(signals, changed, [trade])
        counts = paired(merged, coarse, [(FIRST, 1)])
        self.assertEqual(counts["v7_rows_snapshot_columns"]["full"]["partial"], 1)
        self.assertEqual(counts["snapshot_lots_both_known"], 100)
        self.assertEqual(counts["v7_lots_both_known"], 399)
        self.assertEqual(counts["fill_disagreements"], 0)
        self.assertEqual(counts["class_disagreements"], 1)
        coarse.arrival[coarse.entries[0]] += 1
        with self.assertRaises(ValueError):
            paired(merged, coarse, [(FIRST, 1)])

    def test_unknowns_are_explicit_and_unscoreable(self):
        signals = candidates([0])
        unknown = DepthState(FIRST + 100_000, FIRST + 100_000, (), ())
        merged, coarse = simulations(signals, unknown)
        run, orders = sequential(merged, signals)
        self.assertNotIn("net_usd", portfolio(run))
        counts = paired(merged, coarse, orders)
        self.assertEqual(counts["v7_rows_snapshot_columns"]["unknown"]["full"], 1)
        self.assertEqual(counts["both_known"], 0)
        self.assertEqual(counts["fill_disagreements"], 0)
        self.assertGreater(counts["snapshot_known_lots"], 0)
        self.assertEqual(counts["snapshot_lots_both_known"], 0)

    def test_published_overlap_reconciles_to_v7_without_archives(self):
        raw = (REPORTS / "tsla-v7-check.json").read_bytes()
        prior = json.loads(raw)["by_day"][DAY]
        report = json.loads((REPORTS / "tsla-v8-overlap.json").read_bytes())
        self.assertEqual(hashlib.sha256(raw).hexdigest(), V7_SHA256)
        self.assertEqual(report["v7_sha256"], V7_SHA256)
        self.assertEqual(report["inputs"], prior["inputs"])
        self.assertLess(report["books"]["snapshots"]["updates"], report["books"]["v7"]["updates"])
        self.assertEqual(tuple(report["runs"]), tuple(map(str, DELAYS)))
        for ms, case in report["runs"].items():
            baseline = prior["runs"]["v1"][ms]
            self.assertEqual(case["sequential"]["v7"], baseline["stats"])
            self.assertEqual(case["execution"]["delay_ms"], int(ms))
            self.assertEqual(case["ack_ms"], int(ms))
            counts = case["paired"]
            matrix = counts["v7_rows_snapshot_columns"]
            self.assertEqual(sum(sum(row.values()) for row in matrix.values()), counts["attempts"])
            self.assertEqual(counts["attempts"], baseline["stats"]["attempts"])
            self.assertEqual(sum(matrix["miss"].values()), baseline["stats"]["missed_entries"])
            self.assertEqual(sum(matrix["partial"].values()), baseline["stats"]["partial_entries"])
            self.assertEqual(counts["v7_known_lots"], sum(round(t["size"] / EXEC.lot_size)
                                                         for t in baseline["trades"]))
            known = [(a, b, n) for a, row in matrix.items() for b, n in row.items() if "unknown" not in (a, b)]
            self.assertEqual(counts["both_known"], sum(n for _, _, n in known))
            self.assertEqual(counts["class_disagreements"], sum(n for a, b, n in known if a != b))
            changed = sum(n for a, b, n in known if (a == "miss") != (b == "miss"))
            self.assertEqual(counts["fill_disagreements"], changed)


if __name__ == "__main__":
    unittest.main()
