"""Check the frozen TSLA portfolio and common placement-clock diagnostics."""

import hashlib
import json
import unittest
from dataclasses import replace

from lane_z.tsla_depth_data import DepthState
from lane_z.tsla_passive import RestingOrder
from lane_z.tsla_v10 import total
from lane_z.tsla_v10_replay import run
from lane_z.tsla_v10_selection import (
    EntryLog, REGULAR, REGULAR_SHA256, describe, midpoint, observations, verify,
)
from test_tsla_v10_replay import Q, START, setup


def state(offset, price):
    t = START + offset
    return DepthState(t, t + 300_000, ((price - 1, 200),), ((price + 1, 200),))


class SelectionTests(unittest.TestCase):
    def test_orders_logged_once_despite_pending_signals_and_passive_close(self):
        sim, quotes = setup([(1_300_000, -1, 250, 50), (3_000_000, 1, 250.08, 70)])
        log = EntryLog(sim.states, sim.prints, sim.blocks, outbound_ms=250)
        result = run(log, quotes, [Q, replace(Q, time=START + 3_000_000)])
        self.assertEqual(len(log.attempts), 1)
        self.assertEqual(result["counts"]["exit_orders"], 1)
        prior = {**total([result]), "trades": result["trades"]}
        verify(result, prior)
        for key, changed in (("counts", {}), ("trades", []), ("net_usd", 0)):
            with self.assertRaises(ValueError):
                verify(result, {**prior, key: changed})

    def test_same_placement_horizon_partial_and_short_sign(self):
        states = [state(0, 100), state(1_000_000, 99), state(1_000_001, 101), state(5_000_000, 103)]
        order = RestingOrder(START - 250_000, 1, 99.5, 50, START, START + 1_500_000)
        partial = replace(order, status="partial", through_lots=1, first_fill=START + 1_001_000,
                          last_fill=START + 1_001_000)
        unfilled = replace(order, side=-1, limit=100.5)
        rejected = replace(order, status="post_only_reject")
        report = describe(observations(states, [partial, unfilled, rejected]))
        yes, no = report["filled"], report["expired"]
        self.assertEqual((yes["orders"], yes["partial"], yes["fills_during_cancel"], no["orders"]), (1, 1, 1, 1))
        self.assertEqual((yes["1s"]["first_fill_later"], yes["5s"]["first_fill_later"]), (1, 0))
        self.assertAlmostEqual(yes["1s"]["mean_from_limit_bps"], -5000 / 99.5)
        self.assertAlmostEqual(no["1s"]["mean_from_limit_bps"], 15000 / 100.5)
        self.assertAlmostEqual(no["5s"]["mean_from_placement_mid_bps"], -300)
        with self.assertRaises(ValueError):
            observations(states, [replace(order, status="unknown_book")])

    def test_unobservable_midpoints_are_never_flat_or_carried_forward(self):
        states = [state(0, 250), state(5_000_001, 255)]
        self.assertEqual(midpoint(states, START + 2_000_000), 250)
        for offset in (-1, 2_000_001, 5_000_002):
            self.assertIsNone(midpoint(states, START + offset))
        states.insert(1, DepthState(START + 1_000_000, START + 1_000_010, (), ()))
        order = RestingOrder(START - 250_000, 1, 249.5, 50, START, START + 1_500_000)
        report = describe(observations(states, [order]))
        for horizon in ("1s", "5s"):
            self.assertIsNone(report["expired"][horizon]["mean_from_limit_bps"])
            self.assertEqual(report["expired"][horizon]["unpriced"], 1)
        json.dumps(report, allow_nan=False)

    def test_committed_results_match_all_original_counts_and_pooled_means(self):
        raw = REGULAR.read_bytes()
        prior = json.loads(raw)
        report = json.loads(REGULAR.with_name("tsla-v10-selection.json").read_bytes())
        self.assertEqual(hashlib.sha256(raw).hexdigest(), REGULAR_SHA256)
        self.assertEqual(report["v10_regular_sha256"], REGULAR_SHA256)
        self.assertTrue(report["original_runs_verified"])
        self.assertEqual(prior["by_day"].keys(), report["by_day"].keys())
        self.assertEqual(set(report["summary"]), {"250", "500"})
        for delay, pooled in report["summary"].items():
            key = f"v10_{delay}_base"
            pairs = [(pooled, prior["summary"]["regular"][key])]
            pairs.extend((r[delay], prior["by_day"][d]["regular"]["runs"][key])
                         for d, r in report["by_day"].items())
            for row, original in pairs:
                counts = original["counts"]
                self.assertEqual(row["filled"]["orders"], original["round_trips"])
                self.assertEqual(row["filled"]["partial"], counts.get("entry_partial", 0))
                self.assertEqual(row["filled"]["fills_during_cancel"], counts.get("entry_fills_during_cancel", 0))
                self.assertEqual(row["expired"]["orders"], counts["entry_expired"])
                self.assertEqual(row["filled"]["orders"] + row["expired"]["orders"],
                                 counts["entry_orders"] - counts["entry_post_only_reject"])
            for group in ("filled", "expired"):
                for h in ("1s", "5s"):
                    part = pooled[group][h]
                    daily = [d[delay][group][h] for d in report["by_day"].values()]
                    self.assertEqual(part["priced"] + part["unpriced"], pooled[group]["orders"])
                    self.assertEqual(part["priced"], sum(d["priced"] for d in daily))
                    for metric in ("mean_from_limit_bps", "mean_from_placement_mid_bps"):
                        weighted = sum(d[metric] * d["priced"] for d in daily if d["priced"])
                        self.assertAlmostEqual(part[metric], weighted / part["priced"])


if __name__ == "__main__":
    unittest.main()
