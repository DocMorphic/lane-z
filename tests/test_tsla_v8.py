"""Causality, acknowledgment, sampling and accounting for paired public timing probes."""

import hashlib
import json
import unittest
from dataclasses import asdict

import numpy as np

from lane_z.data import Book, QUOTE_DTYPE, US_PER_HOUR
from lane_z.tsla_cadence import TARDIS_CHECK
from lane_z.tsla_cryptohft import BN_SYMBOL
from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v8 import BIN_US, CASES, PAIRS, SEEDS, PathTiming, RouteReplay, aggregate, measure, samples
from test_replay import START, quote
from test_tsla_blocks import replay, run
from test_tsla_events import FIRST, candidates


ROUTE = REPORTS / "tsla-v8-route.json"


def timing():
    # The synthetic test quotes use the first UTC day in the Unix epoch.
    return PathTiming("1970-01-01", 3, samples(ROUTE.read_bytes()))


class TimingTests(unittest.TestCase):
    def test_validate_clock_correction_and_measurement_horizon(self):
        raw = ROUTE.read_bytes()
        result = samples(raw)
        report = json.loads(raw)
        observations = report["samples"]
        hl = [o["hl_rtt_ms"] for o in observations]
        bn = [o["binance_age_ms"] for o in observations]
        self.assertEqual(len(hl), PAIRS)
        np.testing.assert_array_equal(result["half"], 1000 * np.ceil(np.array(hl) / 2))
        np.testing.assert_array_equal(result["adjusted"], 1000 * np.ceil(bn))
        np.testing.assert_array_equal(result["uncertain"],
                                      1000 * np.ceil(np.array(bn) + report["clock"]["uncertainty_ms"]))
        for key, bad in (("hl_rtt_ms", 500.1), ("hl_rtt_ms", -2), ("binance_age_ms", float("nan")),
                         ("binance_age_ms", 501), ("hl_book_age_ms", -1)):
            data = json.loads(raw)
            data["samples"][0][key] = bad
            with self.assertRaises(ValueError):
                samples(json.dumps(data))
        report["clock"]["before"]["apple"]["offset_ms"] += 11
        with self.assertRaises(ValueError):
            samples(json.dumps(report))
        report["samples"].pop()
        with self.assertRaises(ValueError):
            samples(json.dumps(report))

    def test_pair_index_uses_absolute_time_not_order_number_or_scenario(self):
        t = timing()
        points = np.arange(60) * BIN_US + START
        for key in ("adjusted", "half", "uncertain", "full"):
            expected = t.timings[key][t.draws[points // BIN_US]]
            np.testing.assert_array_equal(t.delay(points, key), expected)
            np.testing.assert_array_equal(timing().delay(points[::2] + BIN_US - 1, key), expected[::2])
        for bad in (-1, 24 * US_PER_HOUR):
            with self.assertRaises(ValueError):
                t.delay(np.array([bad]), "half")

    def test_receipt_floor_never_advances_or_reorders_updates(self):
        t = timing()
        t.timings["adjusted"][:2] = 170_000, 110_000
        t.timings["half"][:2] = 130_000, 125_000
        t.draws[:3] = 0, 1, 1
        q = np.array([quote(490_000, 492_000), quote(500_000, 503_000, 101, 102),
                      quote(550_000, 830_000, 102, 103)], dtype=QUOTE_DTYPE)
        rows = {k: q for k in ("TSLA", "AAPL", "MSFT", "XYZ100", BN_SYMBOL)}
        local = t.receipts(rows, "adjusted")
        np.testing.assert_array_equal(q["receive"], [492_000, 503_000, 830_000])
        for key, changed in local.items():
            np.testing.assert_array_equal(changed["venue"], q["venue"])
            expected = [660_000, 660_000, 830_000] if key == BN_SYMBOL else [620_000, 625_000, 830_000]
            np.testing.assert_array_equal(changed["receive"], expected)
            prefix = t.receipts({key: q[:2]}, "adjusted")[key]
            np.testing.assert_array_equal(prefix, changed[:2])
        visible, valid = Book.observed(local[BN_SYMBOL]).asof(np.array([659_999, 660_000]), 1_000_000)
        self.assertEqual(valid.tolist(), [False, True])
        self.assertEqual(visible["bid"][1], 101)
        self.assertIs(t.receipts(rows, "original"), rows)

    def test_delays_apply_to_both_legs_and_retries_wait_for_ack(self):
        t = timing()
        t.timings["half"][:] = 120_000
        tape = candidates([0])
        blocks = [0, 115_000, 131_000, 206_000, 30_320_000, 30_412_000, 30_501_000]
        for case, entry, exit_ in (("fixed_100", 115_000, 30_320_000), ("half", 131_000, 30_320_000),
                                   ("half_extra", 206_000, 30_501_000)):
            sim = replay(tape, cls=RouteReplay, timing=t, case=CASES[case], offsets=blocks)
            trade = run(sim, tape).trades[0]
            self.assertEqual((trade.entry_time, trade.exit_time), (FIRST + entry, FIRST + exit_))
            exit_index = sim.exit_send_index(sim.entries[0], 1)
            _, retry, *_ = sim.exit_attempts(exit_index)
            self.assertEqual(sim.session.grid[retry], trade.exit_time + 500_000)
            self.assertEqual(measure(sim, tape)["median_send_to_block_ms"], entry / 1000)
        sim = replay(tape, cls=RouteReplay, timing=t, case=CASES["half"], offsets=[0, 621_000])
        self.assertFalse(measure(sim, tape)["scoreable"])

    def test_unknown_path_cannot_be_removed_from_score(self):
        good = {"scoreable": True, "round_trips": 2, "net_usd": 1.0, "net_at_1bp_slippage_usd": .7}
        days = {d: {"runs": {case: [good] * SEEDS for case in CASES}} for d in TARDIS_CHECK}
        days[TARDIS_CHECK[1]]["runs"]["half"][0] = {"scoreable": False}
        result = aggregate(days)
        self.assertEqual(result["half"], {"scoreable": SEEDS - 1, "paths": SEEDS})
        self.assertEqual(result["full"]["net_without_best_day_usd"]["median"], 2)
        days[TARDIS_CHECK[0]]["runs"]["half"].pop()
        with self.assertRaises(ValueError):
            aggregate(days)


class PublishedTests(unittest.TestCase):
    def test_public_report_preserves_v7_inputs_and_rebuilds_every_summary(self):
        report = json.loads((REPORTS / "tsla-v8-check.json").read_bytes())
        v7 = json.loads((REPORTS / "tsla-v7-check.json").read_bytes())
        self.assertEqual(report["route_sha256"], hashlib.sha256(ROUTE.read_bytes()).hexdigest())
        self.assertEqual(report["cases"], {name: asdict(case) for name, case in CASES.items()})
        self.assertEqual(report["v1_sha256"], v7["v1_sha256"])
        self.assertEqual(report["execution"], v7["baseline_execution"])
        self.assertEqual(report["ack_ms"], 500)
        self.assertEqual(aggregate(report["by_day"]), report["summary"])
        for day, daily in report["by_day"].items():
            self.assertEqual(daily["inputs"], v7["by_day"][day]["inputs"])
            for name, rows in daily["runs"].items():
                self.assertEqual(len(rows), SEEDS)
                for r in rows:
                    if not r["scoreable"]:
                        self.assertNotIn("net_usd", r)
                        continue
                    self.assertLessEqual(r["round_trips"], r["attempts"])
                    self.assertLessEqual(r["attempts"], r["signals"])
                    self.assertAlmostEqual(r["gross_before_fees_usd"] - r["fees_usd"] - r["slippage_reserve_usd"],
                                           r["net_usd"], places=12)
                    self.assertAlmostEqual(r["net_usd"] - r["slippage_reserve_usd"],
                                           r["net_at_1bp_slippage_usd"], places=12)
                    if r["attempts"] and name != "original":
                        self.assertGreaterEqual(r["median_binance_age_at_send_ms"],
                                                min(samples(ROUTE.read_bytes())["adjusted"]) / 1000)


if __name__ == "__main__":
    unittest.main()
