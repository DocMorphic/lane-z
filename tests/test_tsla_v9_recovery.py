"""Reconcile the V8 hold and V9 recovery comparison with synthetic and archived clocks."""

import hashlib
import json
import unittest

from lane_z.tsla_v8 import CASES, RouteReplay, aggregate
from lane_z.tsla_v9_exit import V9Replay
from lane_z.tsla_v9_recovery import PRIOR_SHA256, late_retries, verify
from test_tsla_blocks import replay, run
from test_tsla_events import candidates
from test_tsla_v2_reports import REPORTS
from test_tsla_v8 import timing
from test_tsla_v9_exit import outage
from test_tsla_v9_reports import read


class RecoveryTests(unittest.TestCase):
    def test_control_uses_paired_outbound_delays_for_both_legs(self):
        path = timing()
        tape = candidates([0, 750_000, 10_000_000])
        for skip in (0, 1):
            control = replay(tape, cls=RouteReplay, timing=path, case=CASES["half_extra" if skip else "half"])
            same = replay(tape, cls=V9Replay, timing=path, exit_rule="v1", recovery=False, skip_blocks=skip)
            result = run(same, tape)
            self.assertEqual(result, run(control, tape))
            self.assertGreater(len(result.trades), 0)
            with self.assertRaises(ValueError):
                verify({"scoreable": True, "round_trips": 200}, result)
        for kwargs in ({"exit_rule": "fade"}, {"outbound_ms": 500, "exit_rule": "v1"}):
            with self.assertRaises(ValueError):
                replay(tape, cls=V9Replay, timing=path, **kwargs)

    def test_late_send_measures_retry_not_the_matching_time(self):
        tape = candidates([0])
        for delay, expected in ((10_000_000, 0), (10_000_001, 1), (12_000_000, 1)):
            resumed = 5_250_000 + delay
            sim = outage(tape, [(0, 0, 250.01), (resumed, resumed, 250.01)])
            stats = late_retries(sim, run(sim, tape).trades)
            self.assertEqual(stats["final_send_after_10s"], expected)
            self.assertEqual(stats["max_retry_delay_ms"], delay / 1000)

    def test_recorded_paths_remain_paired(self):
        old = (REPORTS / "tsla-v8-feeds.json").read_bytes()
        new = read("recovery")
        self.assertEqual(new["v8_sha256"], hashlib.sha256(old).hexdigest())
        self.assertEqual(new["v8_sha256"], PRIOR_SHA256)
        self.assertTrue(new["original_runs_verified"])
        self.assertEqual(new["summary"], aggregate(new["by_day"], new["summary"]))
        prior = json.loads(old)
        for date, data in new["by_day"].items():
            for case, paths in data["runs"].items():
                self.assertEqual(len(paths), len(prior["by_day"][date]["runs"][case]))
                for row in paths:
                    self.assertLessEqual(row["final_send_after_10s"], row["round_trips"])
                    if row["round_trips"]:
                        self.assertTrue(0 <= row["max_retry_delay_ms"] <= 30_000)
                        self.assertEqual(row["max_retry_delay_ms"] > 10_000, bool(row["final_send_after_10s"]))
                    else:
                        self.assertIsNone(row["max_retry_delay_ms"])
                    if row["scoreable"]:
                        self.assertAlmostEqual(row["gross_before_fees_usd"] - row["fees_usd"] -
                                               row["slippage_reserve_usd"], row["net_usd"], places=12)
                    else:
                        self.assertNotIn("net_usd", row)


if __name__ == "__main__":
    unittest.main()
