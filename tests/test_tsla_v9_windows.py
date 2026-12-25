"""Integrity checks for the two reserved windows without private archives."""

import json
import unittest
from unittest.mock import patch

import numpy as np

from lane_z import tsla_v9_windows as windows
from lane_z.data import QUOTE_DTYPE, timestamp
from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_v2 import bounds


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.day = "2026-09-01"
        periods = [bounds(self.day, name) for name in windows.WINDOWS]
        times = [t for warm, start, stop, _ in periods for t in (warm, start, stop + 100_000)]
        q = np.array([(t, t + 10, 300.00, 300.01, 1, 2) for t in times], dtype=QUOTE_DTYPE)
        self.rows = {k: q.copy() for k in (*windows.HL_SYMBOLS, windows.BN_SYMBOL)}
        self.rows[windows.BN_SYMBOL]["venue"][1] += 5
        self.prints = [AggressiveTrade(t + 1000, t + 1010, 1, 300.01, 1) for _, t, _, _ in periods]
        self.depth = [DepthState(t, t + 10, ((300., 1000),), ((300.01, 2000),)) for t in times]
        self.native = np.array(times, dtype=np.int64)
        self.aws = np.array([t for warm, start, stop, _ in periods for t in (warm, start + 555, stop - 300_000)])
        self.prior = json.loads((windows.REPORTS / "tsla-v6-check.json").read_bytes())["by_day"][self.day]
        self.audit = {"files": [{"file": k, "sha256": v} for k, v in self.prior["sha256"].items()]}

    def load(self):
        data = (self.rows, self.depth, self.prints, self.audit)
        with (patch.object(windows, "tardis_inputs", return_value=data),
              patch.object(windows, "native_clock", return_value=(self.native, self.prior["clock_sha256"])),
              patch.object(windows, "aws_clock", return_value=(self.aws, self.prior["aws"]))):
            return windows.load_windows(None, None, None, self.day)

    def test_exact_windows_keep_actual_print_clocks_and_exclude_binance_from_blocks(self):
        self.assertEqual(windows.DAYS, ("2026-09-01", "2026-10-01"))
        cases = self.load()
        self.assertEqual(tuple(cases), ("premarket", "close"))
        for name, hours in (("premarket", ((9, 1), (9, 29))), ("close", ((15, 57), (16, 0)))):
            (quotes, states, trades, blocks, audit), (warm, start, stop, flat) = cases[name]
            self.assertEqual((start, stop), tuple(timestamp(self.day, *hour) for hour in hours))
            self.assertEqual((start - warm, stop), (60_000_000, flat))
            self.assertEqual((len(quotes["TSLA"]), len(states), len(trades)), (3, 3, 1))
            self.assertIn(start + 555, blocks)
            self.assertIn(start + 1000, blocks)
            self.assertNotIn(start + 5, blocks)
            self.assertEqual(blocks[-1], flat + 100_000)
            self.assertEqual(audit["aws_end_shortfall_ms"], 300 if name == "close" else 0)
            for key in ("sha256", "clock_sha256", "aws"):
                self.assertEqual(audit[key], self.prior[key])
            json.dumps(audit, allow_nan=False)
        with self.assertRaises(ValueError):
            windows.load_windows(None, None, None, "2026-12-01")

    def test_hash_changes_and_duplicated_input_names_are_rejected(self):
        args = (self.prior["clock_sha256"], self.prior["aws"])
        for clocks, aws in (({}, args[1]), (args[0], {})):
            with self.assertRaisesRegex(ValueError, "changed V6"):
                windows._inputs(self.day, self.audit, clocks, aws)
        files = self.audit["files"]
        for bad in (files[:-1], files + files[:1], [{**files[0], "sha256": "wrong"}, *files[1:]]):
            with self.assertRaisesRegex(ValueError, "changed V6"):
                windows._inputs(self.day, {"files": bad}, *args)

    def test_missing_coverage_is_not_a_zero_fill_day(self):
        self.aws[-1] -= 200_001
        with self.assertRaisesRegex(ValueError, "AWS clock"):
            self.load()
        self.aws[-1] += 200_001
        self.rows[windows.BN_SYMBOL] = self.rows[windows.BN_SYMBOL][:-1]
        with self.assertRaisesRegex(ValueError, "quote coverage"):
            self.load()
        self.rows[windows.BN_SYMBOL] = self.rows["TSLA"].copy()
        self.prints.pop()
        with self.assertRaisesRegex(ValueError, "trade coverage"):
            self.load()

    def test_no_block_is_inferred_from_the_flat_deadline(self):
        for clock in (np.array([1, 2, 3]), np.array([4, 5, 6])):
            with self.assertRaisesRegex(ValueError, "bracket"):
                windows._span(clock, 3, 4)
        np.testing.assert_array_equal(windows._span(np.array([1, 2, 3, 5, 6]), 3, 4), [3, 5])


if __name__ == "__main__":
    unittest.main()
