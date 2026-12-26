"""Offline checks for two previously unused weeks of Hyperliquid data."""

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from lane_z import tsla_v10_days as v10
from lane_z import tsla_v11_days as archive
from lane_z.tsla_depth_data import AggressiveTrade


DAY = "2026-05-11"


class MayArchiveTests(unittest.TestCase):
    def test_only_the_two_specified_weeks(self):
        self.assertEqual(archive.WEEKS, (tuple(f"2026-05-{d}" for d in range(11, 16)),
                                         tuple(f"2026-05-{d}" for d in range(18, 23))))
        self.assertEqual(archive.DAYS, sum(archive.WEEKS, ()))
        self.assertFalse(set(archive.DAYS) & set(v10.DAYS))
        self.assertEqual([date.fromisoformat(d).weekday() for d in archive.DAYS], list(range(5)) * 2)
        for day in ("2026-05-16", "2026-05-25", v10.DAYS[0]):
            with self.assertRaises(ValueError):
                archive.load_day(Path("unused"), day)
        with self.assertRaises(ValueError):
            v10.load_day(Path("unused"), DAY)

    def test_offline_loader_never_fetches(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(v10, "urlopen") as get, patch.object(
            v10, "_hl_hour", side_effect=FileNotFoundError
        ):
            with self.assertRaises(FileNotFoundError):
                archive.load_day(Path(tmp), DAY)
            get.assert_not_called()

    def test_week_cache_and_regular_hours(self):
        root = Path("test")
        start = archive.window_bounds(DAY, "regular")[1]
        tape = [AggressiveTrade(start, start + 300_000, 1, 200, 1)]
        with patch.object(archive, "_load_archive", return_value=({}, [], tape, [], {})) as read:
            *_, audit = archive.load_day(root, DAY)
            base, day, files = read.call_args.args
            self.assertEqual(base, root / "tsla-next/v11/days")
            self.assertEqual(day, DAY)
            self.assertEqual([name.as_posix() for _, _, name in files],
                             [f"hyperliquid_futures/{DAY}/{h}/xyz:TSLA_{kind}.parquet"
                              for h in range(13, 20) for kind in ("orderbook", "trades")])
            self.assertEqual(audit["regular_trades"]["median_receipt_delay_ms"], 300)

    def test_trade_receipts_preserved_including_late_delivery(self):
        _, start, stop, _ = archive.window_bounds(DAY, "regular")
        tape = [AggressiveTrade(start - 1, start + 2, 1, 200, 1),
                AggressiveTrade(start, start + 300_000, 1, 200, 1),
                AggressiveTrade(start + 10_000, start + 100_000, -1, 200, 1),
                AggressiveTrade(stop - 50_000, stop, -1, 200, 1),
                AggressiveTrade(stop, stop + 5_000_000, 1, 200, 1)]
        audit = archive._trade_times(DAY, tape)
        self.assertEqual(audit["aggressive_buys"], 1)
        self.assertEqual(audit["aggressive_sells"], 2)
        self.assertEqual(audit["median_receipt_delay_ms"], 90)
        self.assertEqual(audit["max_receipt_delay_ms"], 300)
        self.assertEqual(audit["received_after_stop"], 1)
        self.assertEqual(audit["reordered_receipts"], 1)
        self.assertEqual(json.loads(json.dumps(audit, allow_nan=False)), audit)

    def test_bad_clock_invalid_side_and_empty_window(self):
        start = archive.window_bounds(DAY, "regular")[1]
        first = AggressiveTrade(start, start + 1, 1, 200, 1)
        earlier = AggressiveTrade(start - 1, start - 1, -1, 200, 1)
        for tape in ([], [earlier], [first, earlier], [AggressiveTrade(start, start - 1, 1, 200, 1)],
                     [AggressiveTrade(start, start + 50_000, 0, 200, 1)]):
            with self.assertRaises(ValueError):
                archive._trade_times(DAY, tape)


if __name__ == "__main__":
    unittest.main()
