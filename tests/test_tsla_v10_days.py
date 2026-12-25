"""Offline checks for the June Hyperliquid-only archive and timing report."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z import tsla_v10_days as days
from lane_z.data import QUOTE_DTYPE
from lane_z.tsla_depth_data import AggressiveTrade, DepthState


DAY = "2026-06-08"


class JuneArchiveTests(unittest.TestCase):
    def test_fixed_market_and_us_session_hours(self):
        self.assertEqual(days.DAYS, tuple(f"2026-06-{i:02}" for i in range(8, 13)))
        names = [name.as_posix() for _, _, name in days._files(DAY)]
        expected = [f"hyperliquid_futures/{DAY}/{hour}/xyz:TSLA_{kind}.parquet"
                    for hour in range(13, 20) for kind in ("orderbook", "trades")]
        self.assertEqual(names, expected)
        with self.assertRaises(ValueError):
            list(days._files("2026-06-13"))

    def test_loader_does_not_fetch_missing_files(self):
        with (patch.object(days, "_hl_hour", side_effect=FileNotFoundError),
              patch.object(days, "urlopen") as get):
            with self.assertRaises(FileNotFoundError):
                days.load_day(Path("unused"), DAY)
            get.assert_not_called()

    def test_parquet_wrapping_size_limits_and_no_clobber(self):
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ModuleNotFoundError:
            self.skipTest("requires the research dependencies")
        output = io.BytesIO()
        pq.write_table(pa.table({"test": [1]}), output)
        raw = output.getvalue()
        packed = pa.compress(raw, codec="zstd").to_pybytes()
        self.assertEqual(days._decode(raw), raw)
        self.assertEqual(days._decode(packed), raw)
        with self.assertRaises(ValueError):
            days._decode(raw[:-4])
        with patch.object(days, "MAX_BYTES", len(raw) - 1):
            for example in (raw, packed):
                with self.assertRaises(ValueError):
                    days._decode(example)
        response = io.BytesIO(packed)
        response.status = 200
        with tempfile.TemporaryDirectory() as tmp, patch.object(days, "urlopen", return_value=response) as get:
            name = next(days._files(DAY))[-1]
            for _ in range(2):
                days._fetch(Path(tmp), name)
            self.assertEqual((Path(tmp) / name).read_bytes(), raw)
            get.assert_called_once_with(days.BASE + f"hyperliquid_futures/{DAY}/13/xyz%3ATSLA_orderbook.parquet",
                                        timeout=30)

    def test_incomplete_download_never_accepted(self):
        try:
            import pyarrow  # noqa: F401
        except ModuleNotFoundError:
            self.skipTest("requires the research dependencies")
        response = io.BytesIO(b"PAR1PAR1")
        response.status = 206
        with tempfile.TemporaryDirectory() as tmp, patch.object(days, "urlopen", return_value=response):
            name = next(days._files(DAY))[-1]
            with self.assertRaisesRegex(ValueError, "complete"):
                days._fetch(Path(tmp), name)
            self.assertFalse((Path(tmp) / name).exists())

    def test_duplicate_trade_id_at_another_time_is_fatal(self):
        def fake_hour(path, start, prints, **kwargs):
            prints[start, 55] = AggressiveTrade(start, start, 1, 100, 1)
            return {}

        with (patch.object(days, "_source", return_value={}),
              patch.object(days, "_trade_hour", side_effect=fake_hour),
              patch.object(days, "_hl_hour", return_value=(np.array([]), [], {}))):
            with self.assertRaisesRegex(ValueError, "trade ID"):
                days.load_day(Path("unused"), DAY)


class SessionTests(unittest.TestCase):
    def setUp(self):
        _, self.start, self.stop, _ = days.window_bounds(DAY, "regular")
        self.grid = np.arange(self.start - 1_000_000, self.stop + 70_000_000, 500_000)
        self.rows = np.zeros(len(self.grid), dtype=QUOTE_DTYPE)
        self.rows["venue"], self.rows["receive"] = self.grid - 30_000, self.grid
        self.rows["bid"], self.rows["ask"] = 100, 100.01
        self.rows["bid_size"], self.rows["ask_size"] = 0.1, 0.3
        self.states = [DepthState(int(t) - 30_000, int(t), ((100, 100),), ((100.01, 300),))
                       for t in self.grid[[0, 3, -1]]]
        self.trade = AggressiveTrade(self.start + 10_000, self.start + 20_000, -1, 100, 25)

    def session(self):
        return days._session(DAY, self.rows, self.states, [self.trade], self.grid, {})

    def test_clock_contains_print_but_never_infers_block_from_snapshot(self):
        self.rows = self.rows[::-1]
        self.states.reverse()
        rows, states, prints, blocks, audit = self.session()
        self.assertEqual(list(rows), ["TSLA"])
        self.assertTrue(np.all(np.diff(rows["TSLA"]["receive"]) > 0))
        self.assertLess(states[0].venue, states[-1].venue)
        self.assertEqual(prints, [self.trade])
        self.assertTrue(np.array_equal(blocks, np.union1d(self.grid, [self.trade.venue])))
        self.assertEqual(audit["trade_times_outside_aws"], 1)
        self.assertTrue(audit["passes_v4_coverage"])
        self.assertEqual(audit["valid_fraction_500ms"], 1)
        self.assertEqual(json.loads(json.dumps(audit)), audit)

    def test_report_slow_receipts_without_hiding_that_day(self):
        self.rows["venue"][:10_000] -= 3_000_000
        audit = self.session()[-1]
        self.assertFalse(audit["passes_v4_coverage"])
        self.assertLess(audit["valid_fraction_500ms"], 0.90)
        self.rows["venue"] -= 3_000_000
        with self.assertRaisesRegex(ValueError, "no usable"):
            self.session()

    def test_reject_short_clock_future_receipt_and_conflicting_depth(self):
        grid = self.grid
        self.grid = grid[grid <= self.stop]
        with self.assertRaisesRegex(ValueError, "possible closes"):
            self.session()
        self.grid = grid
        self.rows["receive"][2] -= 40_000
        with self.assertRaisesRegex(ValueError, "possible closes"):
            self.session()
        self.rows["receive"][2] += 40_000
        self.states.append(DepthState(self.states[0].venue, self.states[0].receipt, ((99, 200),), ((101, 100),)))
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.session()


if __name__ == "__main__":
    unittest.main()
