"""Verify the six extended-hour clocks and replay boundaries without network access."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z import tsla_v10_windows as windows
from lane_z.data import QUOTE_DTYPE, US_PER_HOUR, timestamp
from lane_z.tsla_depth_data import AggressiveTrade, DepthState


class ExtendedClockTests(unittest.TestCase):
    def test_reserved_market_hours_follow_new_york_time(self):
        files = set()
        for day, offset in (("2026-09-01", 4), ("2026-10-01", 4), ("2026-12-01", 5)):
            for name, hour in (("early", 8), ("late", 16)):
                warm, start, stop, flat = windows.bounds(day, name)
                self.assertEqual((start, stop), (timestamp(day, hour, 1), timestamp(day, hour, 59)))
                self.assertEqual((start - warm, flat), (60_000_000, stop))
                self.assertEqual(warm, windows.utc_bounds(day)[0] + (hour + offset) * US_PER_HOUR)
                files.add(f"{day}-{hour + offset:02d}.i64")
        self.assertEqual(files, windows.CLOCK_SHA256.keys())
        with self.assertRaises(ValueError):
            windows.load_windows(Path("data"), "2026-11-01")
        with self.assertRaises(ValueError):
            windows.bounds("2026-10-01", "regular")

    def test_offline_loader_rejects_replaced_clock_and_metadata(self):
        day = "2026-12-01"
        warm = windows.bounds(day, "late")[0]
        times = np.arange(warm, warm + US_PER_HOUR, 500_000, dtype="<i8")
        name, key = f"{day}-21.i64", f"date={day}/node_fills_by_block-21.parquet"
        pins = {name: hashlib.sha256(times.tobytes()).hexdigest()}
        with (tempfile.TemporaryDirectory() as tmp, patch.dict(windows.CLOCK_SHA256, pins),
              patch.object(windows, "_download_hour", return_value=(times, {"key": key})) as fetch):
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                windows._hour(root, day, "late")
            fetch.assert_not_called()
            _, audit = windows._hour(root, day, "late", download=True)
            loaded, offline = windows._hour(root, day, "late")
            fetch.assert_called_once_with(key)
            np.testing.assert_array_equal(times, loaded)
            self.assertEqual(offline, audit)
            path = root / "tsla-next/v10/aws" / name
            manifest = path.with_suffix(".json")
            meta = json.loads(manifest.read_bytes())
            manifest.write_text(json.dumps({**meta, "key": "other"}))
            with self.assertRaisesRegex(ValueError, "metadata"):
                windows._hour(root, day, "late")
            # A matching local manifest still cannot override a frozen digest.
            raw = (times + 1_000).tobytes()
            path.write_bytes(raw)
            manifest.write_text(json.dumps({**meta, "sha256": hashlib.sha256(raw).hexdigest(),
                                            "first_us": int(times[0] + 1_000), "last_us": int(times[-1] + 1_000)}))
            with self.assertRaisesRegex(ValueError, "AWS clock"):
                windows._hour(root, day, "late")


class ExtendedWindowTests(unittest.TestCase):
    def setUp(self):
        self.day = "2026-12-01"
        self.prior = json.loads((windows.REPORTS / "tsla-v6-check.json").read_bytes())["by_day"][self.day]
        self.audit = {"files": [{"file": k, "sha256": v} for k, v in self.prior["sha256"].items()]}
        self.periods = [windows.bounds(self.day, name) for name in windows.WINDOWS]
        times = [t for warm, start, stop, _ in self.periods for t in (warm - 500, start, stop + 500)]
        q = np.array([(t, t + 10, 300.00, 300.01, 1, 2) for t in times], dtype=QUOTE_DTYPE)
        self.rows = {k: q.copy() for k in (*windows.HL_SYMBOLS, windows.BN_SYMBOL)}
        self.rows[windows.BN_SYMBOL]["venue"][1::3] += 5
        self.depth = [DepthState(t + 20, t + 30, ((300., 1000),), ((300.01, 2000),)) for t in times]
        self.trades = [AggressiveTrade(t + 100, t + 101, 1, 300.01, 1) for _, t, _, _ in self.periods]
        self.native = np.array(times) + 60
        self.clocks = [(np.array([warm, start + 75, stop + 90]), {}) for warm, start, stop, _ in self.periods]

    def load(self):
        data = (self.rows, self.depth, self.trades, self.audit)
        with (patch.object(windows, "tardis_inputs", return_value=data),
              patch.object(windows, "native_clock", return_value=(self.native, self.prior["clock_sha256"])),
              patch.object(windows, "_hour", side_effect=self.clocks)):
            return windows.load_windows(Path("data"), self.day)

    def test_disjoint_tapes_exclude_snapshot_and_binance_clocks(self):
        pair = self.load()
        self.assertEqual(tuple(pair), ("early", "late"))
        for (data, limits), expected in zip(pair.values(), self.periods, strict=True):
            rows, states, trades, blocks, audit = data
            self.assertEqual(limits, expected)
            _, start, stop, _ = limits
            self.assertEqual((len(rows["TSLA"]), len(states), len(trades)), (3, 6, 1))
            self.assertEqual(trades[0].venue, start + 100)
            np.testing.assert_array_equal(blocks, [start, start + 60, start + 75, start + 100, stop + 90])
            self.assertEqual(audit["decision_window_prints"], 1)
            self.assertEqual(audit["combined_gaps_over_500ms"], 1)
            self.assertEqual(audit["sha256"], self.prior["sha256"])
            json.dumps(audit, allow_nan=False)

    def test_require_the_original_v6_daily_inputs(self):
        with self.assertRaisesRegex(ValueError, "changed V6"):
            windows._sources(self.day, self.audit, {})
        self.audit["files"].append(self.audit["files"][0])
        with self.assertRaisesRegex(ValueError, "changed V6"):
            self.load()

    def test_incomplete_windows_are_invalid(self):
        self.clocks[-1][0][-1] -= 200
        with self.assertRaisesRegex(ValueError, "bracket"):
            self.load()
        self.clocks[-1][0][-1] += 200
        self.rows[windows.BN_SYMBOL] = self.rows[windows.BN_SYMBOL][:-1]
        with self.assertRaisesRegex(ValueError, "quote coverage"):
            self.load()
        self.rows[windows.BN_SYMBOL] = self.rows["TSLA"]
        self.trades.pop()
        with self.assertRaisesRegex(ValueError, "trade coverage"):
            self.load()


if __name__ == "__main__":
    unittest.main()
