"""Verify the short TSLA replay inputs without network access or private tapes."""

import json
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z import tsla_v7_windows as windows
from lane_z.data import QUOTE_DTYPE, US_PER_HOUR
from lane_z.tsla_depth_data import AggressiveTrade


class WindowDataTest(unittest.TestCase):
    def setUp(self):
        self.day = "2026-11-25"
        self.root = Path("/private/path/never/published")
        self.warm, self.start, self.stop, self.flat, self.end = windows._bounds(self.day)
        self.rows = np.array([(t, t + 10, 300.00, 300.01, 1, 2)
                              for t in (self.warm - 1_000, self.start, self.stop, self.flat, self.end + 1_000)],
                             dtype=QUOTE_DTYPE)
        source = Path(windows.__file__).resolve().parents[1] / "results/follow-up/hip3-regular-2026-11-25.json"
        files = json.loads(source.read_text())["clock_checked"]["replay"]["quote_audit"]
        self.hashes = {windows.sample_path(self.root, self.day, row["symbol"], row["exchange"]).name:
                       row["sha256"] for row in files}

    def test_only_checked_windows_and_exact_headroom(self):
        self.assertEqual(set(windows.WINDOWS), {"2026-11-24", "2026-11-25"})
        for day in windows.WINDOWS:
            warm, start, stop, flat, end = windows._bounds(day)
            self.assertEqual(start - warm, 60_000_000)
            self.assertGreater(stop, start)
            self.assertEqual(flat - stop, 42_500_000)
            self.assertLess(flat, end)
        with self.assertRaises(ValueError):
            windows._bounds("2026-11-23")

    def test_reject_wrong_source_and_bad_quote_clocks(self):
        args = self.root, self.day, self.warm, self.stop, self.flat, self.end
        with patch.object(windows, "file_hash", return_value="not-the-checked-stream"):
            with self.assertRaisesRegex(ValueError, "original capture"):
                windows._quotes(*args)
        negative_age = self.rows.copy()
        negative_age["receive"][1] = self.start - 1
        with patch.object(windows, "file_hash", side_effect=lambda p: self.hashes[p.name]):
            for bad in (negative_age, self.rows[1:], self.rows[:3]):
                with patch.object(windows, "read_quotes", return_value=bad):
                    with self.assertRaisesRegex(ValueError, "quote clocks"):
                        windows._quotes(*args)

    def test_bbo_only_clock_uses_trades_and_aws_but_never_binance(self):
        def read(path, symbol, exchange):
            q = self.rows.copy()
            if exchange == windows.BINANCE:
                q["venue"][1] -= 50
            return q

        def load(path, hour, prints, *, ceil_receipts):
            self.assertTrue(ceil_receipts)
            self.assertEqual(path.name, "xyz:TSLA_trades.parquet")
            t = max(hour, self.start + 17)
            prints[t] = AggressiveTrade(t, t + 10, 1, 300.01, 10)

        times = np.array([self.warm - 5, self.start + 41, self.flat + 5])
        with (patch.object(windows, "file_hash", side_effect=lambda p: self.hashes.get(p.name, "digest")),
              patch.object(windows, "read_quotes", side_effect=read),
              patch.object(windows, "_trade_hour", side_effect=load) as trade,
              patch.object(windows, "aws_clock", return_value=(times, {}))):
            data, bounds = windows.window_data(self.root, self.root, self.root, self.day)
        rows, states, prints, blocks, source = data
        self.assertEqual(bounds, (self.warm, self.start, self.stop, self.flat))
        self.assertEqual(len(rows), 5)
        self.assertEqual(len(states), 4)
        self.assertTrue(all(len(s.asks) == len(s.bids) == 1 for s in states))
        self.assertEqual(trade.call_count, 2)
        self.assertEqual(prints[1].venue % US_PER_HOUR, 0)
        self.assertIn(self.start + 17, blocks)
        self.assertIn(self.start + 41, blocks)
        self.assertNotIn(self.start - 50, blocks)
        self.assertNotIn(str(self.root), json.dumps(source, allow_nan=False))


if __name__ == "__main__":
    unittest.main()
