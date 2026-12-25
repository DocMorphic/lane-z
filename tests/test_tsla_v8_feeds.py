"""Local receipt trace timing, independent of the recorded prices."""

import json
import unittest
from dataclasses import asdict

import numpy as np

from lane_z.data import QUOTE_DTYPE
from lane_z.tsla_v6 import REPORTS
from lane_z.tsla_v7_windows import WINDOWS
from lane_z.tsla_v8 import SEEDS, aggregate, recorded_cases
from lane_z.tsla_v8_feeds import FeedClock, Recording
from test_replay import START, quote


def quotes(*pairs):
    return np.array([quote(START + v, START + r) for v, r in pairs], dtype=QUOTE_DTYPE)


class LocalTraceTests(unittest.TestCase):
    def test_round_interpolation_up_and_collapse_to_last_receipt(self):
        rows = quotes((-1, 0), (0, 3), (0, 5), (10, 16), (20, 23))
        clock = FeedClock.from_quotes(rows, START, START + 20)
        delays = clock.delays(np.array([0, 1, 5, 10, 11, 19, 20]))
        np.testing.assert_array_equal(delays, [5, 6, 6, 6, 6, 4, 3])
        self.assertEqual(clock.median_age, 3)
        rows["ask"] *= 7
        rows["bid_size"] *= 12
        changed = FeedClock.from_quotes(rows, START, START + 20)
        np.testing.assert_array_equal(changed.delays(np.arange(20)), clock.delays(np.arange(20)))

    def test_hold_quotes_in_long_interval_until_next_receipt(self):
        rows = quotes((0, 40), (2_000_000, 2_000_040), (4_000_001, 4_000_041))
        clock = FeedClock.from_quotes(rows, START, START + 4_000_001)
        phase = np.array([1, 2_000_000, 2_000_001, 4_000_000, 4_000_001])
        releases = phase + clock.delays(phase)
        np.testing.assert_array_equal(releases, [41, 2_000_040, 4_000_041, 4_000_041, 4_000_041])

    def test_stalled_local_clock_does_not_invent_receipts_within_an_outage(self):
        rows = quotes((0, 100), (3_000, 4_000_100), (4_000, 4_000_102))
        clock = FeedClock.from_quotes(rows, START, START + 4_000)
        phase = np.array([0, 1, 2000, 3000, 3500])
        np.testing.assert_array_equal(phase + clock.delays(phase),
                                      [100, 4_000_100, 4_000_100, 4_000_100, 4_000_101])

    def test_wrap_and_slow_original_receipts_hold_back_later_messages(self):
        observed = quotes((0, 1), (32, 63))
        clock = FeedClock.from_quotes(observed, START, START + 32)
        recording = Recording(32, {"AAPL": clock, "TSLA": clock}, {})
        source = quotes((31, 31), (32, 32), (33, 87), (65, 87))
        simulated = recording.receipts({"AAPL": source, "TSLA": source}, START, 0, "trace")
        np.testing.assert_array_equal(simulated["TSLA"]["receive"] - START, [62, 62, 87, 87])
        np.testing.assert_array_equal(simulated["AAPL"], simulated["TSLA"])
        shifted = recording.receipts({"TSLA": source}, START, 1, "trace")
        self.assertEqual(shifted["TSLA"]["receive"][0] - START, 32)
        fixed = recording.receipts({"TSLA": source}, START, 1, "median")
        np.testing.assert_array_equal(fixed["TSLA"]["receive"] - START, [47, 48, 87, 87])
        np.testing.assert_array_equal(source["receive"] - START, [31, 32, 87, 87])
        np.testing.assert_array_equal(source["venue"], simulated["TSLA"]["venue"])

    def test_reject_incomplete_or_reversed_clocks(self):
        for pairs in (((0, 5), (9, 12)), ((1, 1), (10, 12)), ((0, 9), (10, 7)),
                      ((0, 20), (10, 12)), ((0, 1), (3, 5), (2, 6), (10, 12))):
            with self.assertRaises(ValueError):
                FeedClock.from_quotes(quotes(*pairs), START, START + 10)

    def test_archived_recording_digests_and_aggregate_totals(self):
        result = json.loads((REPORTS / "tsla-v8-feeds.json").read_bytes())
        prior = json.loads((REPORTS / "tsla-v7-windows.json").read_bytes())
        route = json.loads((REPORTS / "tsla-v8-check.json").read_bytes())
        for key in ("route_sha256", "v1_sha256", "execution", "ack_ms", "bin_ms", "seeds"):
            self.assertEqual(result[key], route[key])
        self.assertEqual(tuple(result["recordings"]), tuple(WINDOWS))
        for day, obs in result["recordings"].items():
            window = prior["by_day"][day]["inputs"]
            self.assertEqual(obs["quote_sha256"], window["quote_sha256"])
            self.assertEqual(obs["cycle_us"], window["utc_us"]["stop"] - window["utc_us"]["warm"])
        cases = recorded_cases(WINDOWS)
        self.assertEqual({name: asdict(case) for name, case in cases.items()}, result["cases"])
        self.assertEqual(aggregate(result["by_day"], cases), result["summary"])
        for d, day in result["by_day"].items():
            self.assertEqual(day["inputs"], route["by_day"][d]["inputs"])
            for name, paths in day["runs"].items():
                self.assertEqual(len(paths), SEEDS)
                if name.endswith("_median_fixed_500"):
                    self.assertTrue(all(path == paths[0] for path in paths))
                for path in paths:
                    if path["scoreable"]:
                        self.assertAlmostEqual(path["gross_before_fees_usd"] - path["fees_usd"] -
                                               path["slippage_reserve_usd"], path["net_usd"], places=12)
                    else:
                        self.assertNotIn("net_usd", path)


if __name__ == "__main__":
    unittest.main()
