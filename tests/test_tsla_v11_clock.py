"""Synthetic V11 clock gaps, observed out-of-source endpoints and genuine delays."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z.tsla_v11_clock import CACHE, resolve


def timestamps(*heights):
    return np.array(heights, dtype=np.int64) * 100_000


def sources(*groups):
    return {"sources": [
        {"first_us": part[0] * 100_000, "last_us": part[-1] * 100_000, "heights": list(part)}
        for part in groups
    ]}


def hour(directory, source, download):
    values = source["heights"]
    return np.column_stack((timestamps(*values), values)), {"source": source, "sha256": "fixture"}


def shard(root, last, *, download=False):
    return [h * 100_000 for h in range(last - 99, last + 1)], {"last_height": last, "sha256": "fixture"}


class ClockTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("data")
        self.hour = self.enterContext(patch("lane_z.tsla_v11_clock._hour", side_effect=hour))
        self.shard = self.enterContext(patch("lane_z.tsla_v10_gaps.shard", side_effect=shard))

    def test_only_requested_native_gap_inserted_and_repeated_order_deduplicated(self):
        aws = sources([1, 5], [8, 24, 30], [31, 44])
        clock = timestamps(1, 5, 8, 10, 21, 24, 30, 31, 44)
        missing = {"250": (np.int64(1_101_000), 0), "500": (1_500_000, 0)}
        result, audit = resolve(self.root, clock, aws, missing)
        self.assertEqual(result.tolist(), timestamps(1, 5, 8, *range(10, 22), 24, 30, 31, 44).tolist())
        self.assertEqual(audit["added_blocks"], 10)
        self.assertEqual(audit["brackets"][0]["added"], [[h, h * 100_000] for h in range(11, 21)])
        self.assertEqual(audit, json.loads(json.dumps(audit)))
        self.assertNotEqual(audit["before_sha256"], audit["after_sha256"])
        self.assertEqual(len(audit["shards"]), 1)
        self.hour.assert_called_once_with(self.root / CACHE, aws["sources"][1], False)
        self.shard.assert_called_once_with(self.root, 100, download=False)
        again, prior = resolve(self.root, result, aws, missing)
        self.assertEqual(prior["added_blocks"], 0)
        np.testing.assert_array_equal(again, result)

    def test_skip_covers_both_gaps_even_when_first_block_is_timely(self):
        clock = timestamps(1, 4, 12)
        missing = {"slow": (380_000, 1), "ordinary": (400_001, 0)}
        result, audit = resolve(self.root, clock, sources([1, 4, 12]), missing)
        np.testing.assert_array_equal(result, timestamps(*range(1, 13)))
        self.assertEqual([len(r["added"]) for r in audit["brackets"]], [2, 7])
        self.assertEqual(self.shard.call_count, 1)

    def test_cross_hour_gap_only_reads_matching_hours(self):
        aws = sources([1, 2], [4, 9], [19, 20], [21, 22])
        result, audit = resolve(self.root, timestamps(9, 19), aws, {"a": (1_001_000, 0)})
        np.testing.assert_array_equal(result, timestamps(*range(9, 20)))
        self.assertEqual([r["source"] for r in audit["columns"]], aws["sources"][1:3])

    def test_adjacent_heights_with_real_gap_do_not_manufacture_blocks(self):
        self.hour.side_effect = None
        clock = timestamps(2, 10)
        self.hour.return_value = (np.column_stack((clock, [20, 21])), {})
        result, audit = resolve(self.root, clock, sources([2, 10]), {"a": (220_000, 0)})
        np.testing.assert_array_equal(result, clock)
        self.assertEqual(result.dtype, np.int64)
        self.assertEqual(audit["added_blocks"], 0)
        self.assertEqual(audit["before_sha256"], audit["after_sha256"])
        self.shard.assert_not_called()

    def test_invalid_or_unbracketed_cases_do_not_read_shards(self):
        for bad in ([2, 2], [3, 1], [1.5, 2], [], [-1, 2]):
            with self.assertRaises(ValueError):
                resolve(self.root, bad, {}, {})
        aws = sources([1, 4, 13])
        for failure in ((1, 0), (200_000, 2), (400_001, 1), (200_000, True), (2_000_000, 0)):
            with self.assertRaises(ValueError):
                resolve(self.root, timestamps(1, 4, 13), aws, {"a": failure})
        for clock in (timestamps(1, 13), timestamps(1, 14), np.array([10, 900_000])):
            with self.assertRaises(ValueError):
                resolve(self.root, clock, aws, {"b": (200_000, 0)})
        self.shard.assert_not_called()

    def test_native_clock_must_match_header_and_empty_requests_do_not_read_files(self):
        empty, audit = resolve(self.root, timestamps(1, 9), {}, {})
        self.hour.assert_not_called()
        self.assertEqual(audit["added_blocks"], 0)
        self.assertEqual(empty.tolist(), timestamps(1, 9).tolist())
        with self.assertRaisesRegex(ValueError, "contradicts"):
            resolve(self.root, [150_001, 900_000], sources([1, 9]), {"missing": (200_000, 0)})


if __name__ == "__main__":
    unittest.main()
