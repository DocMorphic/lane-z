"""Offline checks for weekend timing, non-contiguous weekday hours and archive integrity."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z import tsla_v12_windows as windows
from lane_z.data import QUOTE_DTYPE, US_PER_HOUR, timestamp
from lane_z.tsla_cryptohft import BN_SYMBOL
from lane_z.tsla_depth_data import AggressiveTrade, DepthState
from lane_z.tsla_v6_clock import _hours, _key


class ClockTests(unittest.TestCase):
    def test_exact_windows_and_daylight_saving_transition(self):
        pairs, count = set(), 0
        for day in windows.DAYS:
            weekend = day in ("2026-08-01", "2026-11-01")
            offset = 4 if day < "2026-11-01" else 5
            expected = {"weekend": (9, 35, 15, 55)} if weekend else {
                "pre": (4, 1, 7, 59), "post": (18, 1, 18, 59)}
            self.assertEqual(tuple(expected), windows.windows(day))
            for name, (h, m, end_h, end_m) in expected.items():
                pairs.add((day, name))
                warm, start, stop, flat = windows.bounds(day, name)
                self.assertEqual((start, stop), (timestamp(day, h, m), timestamp(day, end_h, end_m)))
                self.assertEqual((start - warm, flat), (0 if weekend else 60_000_000, stop))
                folder, hours = windows._clock(Path("data"), day, name)
                if weekend:
                    self.assertIsNone(hours)
                    hours = _hours(day)
                else:
                    self.assertEqual(folder.name, name)
                self.assertEqual(tuple(hours), tuple(range(h + offset, end_h + offset + 1)))
                count += len(hours)
        self.assertEqual(count, 29)
        self.assertEqual(pairs, set(windows.CLOCK_SHA256))
        with self.assertRaises(ValueError):
            windows.bounds("2026-09-01", "weekend")
        with self.assertRaises(ValueError):
            windows.load_windows(Path("data"), "2026-07-01")

    def test_custom_aws_hours_are_checked_against_the_frozen_clock(self):
        day, name = "2026-12-01", "post"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder, hours = windows._clock(root, day, name)
            folder.mkdir(parents=True)
            start = hours[23]
            ticks = np.arange(start, start + US_PER_HOUR, 500_000, dtype="<i8")
            key = _key(day, 23)
            with patch("lane_z.tsla_v6_clock._download_hour", return_value=(ticks, {"key": key})) as fetch:
                with self.assertRaises(FileNotFoundError):
                    windows._verified_clock(root, day, name)
                fetch.assert_not_called()
                windows._download_day(folder, day, hours=hours)
                fetch.assert_called_once_with(key)
            with self.assertRaisesRegex(ValueError, "digest"):
                windows._verified_clock(root, day, name)
            digest = hashlib.sha256(ticks.tobytes()).hexdigest()
            with patch.dict(windows.CLOCK_SHA256, {(day, name): digest}):
                clock, audit = windows._verified_clock(root, day, name)
                np.testing.assert_array_equal(clock, ticks)
                self.assertEqual(audit["sources"][0]["key"], key)
                (folder / f"{day}-23.i64").write_bytes((ticks + 1_000).tobytes())
                with self.assertRaisesRegex(ValueError, "wrong clock hash"):
                    windows._verified_clock(root, day, name)


class MarketTests(unittest.TestCase):
    def test_changed_market_files_rejected_on_weekdays_and_weekends(self):
        day = "2026-09-01"
        data = json.loads((windows.REPORTS / "tsla-v6-check.json").read_bytes())["by_day"][day]
        audit = {"files": [{"file": k, "sha256": v} for k, v in data["sha256"].items()]}
        self.assertEqual(windows._sources(day, audit)["sha256"], data["sha256"])
        with self.assertRaisesRegex(ValueError, "weekend"):
            windows._sources("2026-08-01", audit)
        audit["files"][0]["sha256"] = "changed"
        with self.assertRaisesRegex(ValueError, "V6"):
            windows._sources(day, audit)
        audit["files"].append(audit["files"][0])
        with self.assertRaisesRegex(ValueError, "distinct"):
            windows._sources(day, audit)

    def test_clock_only_contains_hyperliquid_events_and_aws(self):
        day = "2026-08-01"
        warm, start, stop, _ = windows.bounds(day, "weekend")
        times = [warm - 500, start, stop + 500]
        q = np.array([(t, t + 10, 300.00, 300.01, 1, 2) for t in times], dtype=QUOTE_DTYPE)
        rows = {k: q.copy() for k in (*windows.HL_SYMBOLS, BN_SYMBOL)}
        rows[BN_SYMBOL]["venue"][1] += 5
        depth = [DepthState(t + 20, t + 30, ((300., 1000),), ((300.01, 2000),)) for t in times]
        trades = [AggressiveTrade(start + 100, start + 101, 1, 300.01, 1)]
        aws = np.array([start - 100, start + 75, stop + 90]), {"sources": []}
        with (patch.object(windows, "tardis_inputs", return_value=(rows, depth, trades, {})),
              patch.object(windows, "_verified_clock", return_value=aws),
              patch.object(windows, "_sources", return_value={})):
            data, limits = windows.load_windows(Path("data"), day)["weekend"]
            self.assertEqual(limits, windows.bounds(day, "weekend"))
            np.testing.assert_array_equal(data[3], [start, start + 75, start + 100, stop + 90])
            self.assertEqual(data[-1]["decision_window_prints"], 1)
            self.assertEqual(data[-1]["aws"], aws[1])
            trades.clear()
            with self.assertRaisesRegex(ValueError, "trade coverage"):
                windows.load_windows(Path("data"), day)


if __name__ == "__main__":
    unittest.main()
