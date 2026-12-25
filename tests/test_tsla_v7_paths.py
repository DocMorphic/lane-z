"""Recompute the jitter and heartbeat sensitivities from the daily paper reports."""

import hashlib
import json
import unittest

import numpy as np

from lane_z.tsla_cadence import TARDIS_CHECK
from lane_z.tsla_v7_jitter import CASES, SEEDS, heartbeat_delays
from test_tsla_v2_reports import REPORTS
from test_tsla_v7_reports import read


class TimingPathTests(unittest.TestCase):
    def test_round_trip_samples_only_support_explicit_proxies(self):
        raw = (REPORTS / "tsla-v7-heartbeat.json").read_bytes()
        probe = json.loads(raw)
        times = probe["round_trip_ms"]
        self.assertAlmostEqual(probe["median_ms"], np.median(times))
        self.assertEqual(probe["nearest_rank_p95_ms"], sorted(times)[22])
        for divisor in (1, 2):
            r = read(f"v7-rtt-{divisor}")
            self.assertEqual(r["heartbeat_sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(r["rtt_divisor"], divisor)
            self.assertEqual(heartbeat_delays(raw, divisor), r["outbound_ms"])
            np.testing.assert_array_equal(r["outbound_ms"], np.ceil(np.asarray(times) / divisor))
        with self.assertRaises(ValueError):
            heartbeat_delays(raw, 4)
        for values in ([20], [0] * 24, [510] * 24):
            with self.assertRaises(ValueError):
                heartbeat_delays(json.dumps({**probe, "round_trip_ms": values}), 1)

    def test_every_day_is_used_once_per_seed_and_scenario(self):
        control = read("v7-check")
        for group in ("jitter", "rtt-1", "rtt-2"):
            report = read("v7-" + group)
            self.assertEqual(report["seeds"], SEEDS)
            self.assertEqual(report["ack_ms"], 500)
            self.assertEqual(tuple(report["by_day"]), TARDIS_CHECK)
            for day, obs in report["by_day"].items():
                self.assertEqual(obs["inputs"], control["by_day"][day]["inputs"])
            for name, (lag, skip) in CASES.items():
                self.assertEqual(report["cases"][name], {"binance_lag_ms": lag, "extra_blocks": skip})
                paths = [d["runs"][name] for d in report["by_day"].values()]
                self.assertTrue(all(len(p) == SEEDS for p in paths))
                summary = report["summary"][name]
                self.assertEqual(summary["paths"], SEEDS)
                count = sum(all(row["scoreable"] for row in day_rows) for day_rows in zip(*paths, strict=True))
                self.assertEqual(summary["scoreable"], count)
                if count < SEEDS:
                    self.assertNotIn("net_usd", summary)
                    continue
                def values(key):
                    return np.asarray([[row[key] for row in p] for p in paths])
                net = values("net_usd")
                high_cost = values("net_at_1bp_slippage_usd")
                np.testing.assert_allclose(net, values("gross_before_fees_usd") - values("fees_usd") * (1.4 / .9),
                                           rtol=0, atol=1e-10)
                self.assertEqual(summary["positive"], (net.sum(axis=0) > 0).sum())
                self.assertEqual(summary["all_dates_positive"], (net > 0).all(axis=0).sum())
                self.assertEqual(summary["positive_at_1bp_slippage"], (high_cost.sum(axis=0) > 0).sum())
                for key, totals in (("net_usd", net.sum(axis=0)), ("round_trips", values("round_trips").sum(axis=0)),
                                    ("net_at_1bp_slippage_usd", high_cost.sum(axis=0)),
                                    ("net_without_best_day_usd", net.sum(axis=0) - net.max(axis=0))):
                    np.testing.assert_allclose([summary[key][k] for k in ("min", "median", "max")],
                                               [totals.min(), np.median(totals), totals.max()], atol=1e-10, rtol=0)


if __name__ == "__main__":
    unittest.main()
