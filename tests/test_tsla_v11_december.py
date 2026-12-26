"""Offline checks for the three reused weeks of V1 market and block data."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z import tsla_v11_december as dec
from lane_z.data import QUOTE_DTYPE
from lane_z.tsla_depth_data import AggressiveTrade, DepthState


DAY = "2026-12-01"


class DecemberTests(unittest.TestCase):
    def setUp(self):
        _, self.start, self.stop, _ = dec.window_bounds(DAY, "regular")
        self.grid = np.arange(self.start - 1_000_000, self.stop + 70_000_000, 500_000)
        q = np.zeros(len(self.grid), dtype=QUOTE_DTYPE)
        q["venue"], q["receive"] = self.grid - 30_000, self.grid
        q["bid"], q["ask"], q["bid_size"], q["ask_size"] = 200, 200.01, 1, 2
        self.rows = {k: q for k in (*dec.HL_SYMBOLS, dec.BN_SYMBOL)}
        self.states = [DepthState(int(t) - 30_000, int(t), ((200, 1000),), ((200.01, 2000),))
                       for t in self.grid[[0, 3, -1]]]
        self.trade = AggressiveTrade(self.start + 10_000, self.start + 60_000, 1, 200, 10)
        hashes = dec._reference(DAY)[1]
        self.archive = {"files": [{"file": name, "sha256": value} for name, value in hashes.items()],
                        "receipt_rounding": "ceil_us", "day": DAY}

    def test_exact_v4_references_and_dates(self):
        self.assertEqual(dec.DAYS, ("2026-11-30",) + tuple(f"2026-12-{n:02d}" for n in
                                                         (1, 2, 3, 4, 7, 8, 9, 10, 11, 14, 15, 16, 17, 18)))
        for week, name in zip(dec.WEEKS, dec.V4, strict=True):
            for d in week:
                group, hashes = dec._reference(d)
                self.assertEqual(name, group)
                self.assertEqual(len(hashes), 42)
                self.assertTrue(all(f"/{d}/" in filename for filename in hashes))
        for d in ("2026-12-21", "2026-12-12", "2026-10-01"):
            with self.assertRaises(ValueError):
                dec.load_day(Path("unused"), d)
        with patch.object(Path, "read_bytes", return_value=b"{}"):
            with self.assertRaisesRegex(ValueError, "V4 reference"):
                dec._reference(DAY)

    def test_ceil_receipts_and_complete_decision_feeds(self):
        market = (self.rows, self.states, [self.trade], self.archive)
        base = Path("example")
        with (patch.object(dec, "load_archive", return_value=market) as read,
              patch.object(dec, "aws_clock", return_value=(self.grid, {"clock": DAY})) as aws):
            rows, _, prints, clock, audit = dec.load_day(base, DAY)
        read.assert_called_once_with(base / "tsla-fresh-cryptohft", DAY, ceil_receipts=True)
        aws.assert_called_once_with(base / "tsla-next/v11/december/aws", DAY)
        self.assertIs(rows, self.rows)
        self.assertEqual(prints, [self.trade])
        self.assertTrue(np.array_equal(clock, np.union1d(self.grid, [self.trade.venue])))
        self.assertNotIn(self.states[1].venue, clock)
        self.assertEqual(audit["aws"], {"clock": DAY})
        self.assertEqual(audit["regular_trades"]["aggressive_buys"], 1)
        self.assertEqual(audit["feed_valid_fraction_500ms"], dict.fromkeys(self.rows, 1.0))
        self.assertEqual(json.loads(json.dumps(audit, allow_nan=False)), audit)

    def test_reject_different_or_duplicate_files(self):
        market = (self.rows, self.states, [self.trade], self.archive)
        with patch.object(dec, "load_archive", return_value=market), patch.object(dec, "aws_clock") as aws:
            self.archive["files"].append(self.archive["files"][0])
            with self.assertRaisesRegex(ValueError, "market inputs"):
                dec.load_day(Path("unused"), DAY)
            self.archive["files"].pop()
            self.archive["files"][0]["sha256"] = "0" * 64
            with self.assertRaisesRegex(ValueError, "market inputs"):
                dec.load_day(Path("unused"), DAY)
            aws.assert_not_called()

    def test_missing_late_or_future_auxiliary_feed(self):
        original = self.rows.pop(dec.BN_SYMBOL)
        with self.assertRaisesRegex(ValueError, "five"):
            dec._coverage(self.rows, DAY)
        for incomplete in (original[3:], original[:10], original[::-1]):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                dec._coverage({**self.rows, dec.BN_SYMBOL: incomplete}, DAY)
        changed = original.copy()
        changed["venue"][2] = changed["receive"][2] + 1
        with self.assertRaisesRegex(ValueError, "invalid"):
            dec._coverage({**self.rows, dec.BN_SYMBOL: changed}, DAY)

    def test_download_touches_only_fixed_clock_sources(self):
        with (tempfile.TemporaryDirectory() as root,
              patch.object(dec, "_download_day") as get, patch.object(dec, "load_archive") as quotes):
            dec.download(Path(root))
            self.assertCountEqual([c.args for c in get.call_args_list],
                                  [(Path(root) / dec.DIRECTORY, d) for d in dec.DAYS])
            quotes.assert_not_called()


if __name__ == "__main__":
    unittest.main()
