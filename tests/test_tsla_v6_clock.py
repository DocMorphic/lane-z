"""Exercise the local AWS clock and byte-range reader without using a network."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z import tsla_v6_clock as clocks
from lane_z.data import US_PER_HOUR, timestamp


class ClockTests(unittest.TestCase):
    def test_hours_cover_daylight_and_standard_sessions(self):
        for day, expected in (("2026-04-01", 13), ("2026-12-01", 14)):
            hours = clocks._hours(day)
            self.assertEqual(list(hours), list(range(expected, expected + 7)))
            self.assertLess(min(hours.values()), timestamp(day, 9, 35))
            self.assertGreater(max(hours.values()) + US_PER_HOUR, timestamp(day, 15, 55) + 70_000_000)
        with self.assertRaises(ValueError):
            clocks._hours("20261201")

    def test_load_offline_and_validate_coverage_and_hash(self):
        day = "2026-05-01"
        hours = clocks._hours(day)

        def fake_hour(key):
            hour = int(key[-10:-8])
            start = hours[hour]
            # One overlapping timestamp across hours. Merge it exactly once.
            return np.arange(start, start + US_PER_HOUR + 1, 200_000), {"key": key}

        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                clocks.aws_clock(root, day)
            with patch.object(clocks, "_download_hour", side_effect=fake_hour):
                clocks._download_day(root, day)
            times, info = clocks.aws_clock(root, day)
            self.assertEqual(len(times), 7 * 18_000 + 1)
            self.assertTrue(np.all(np.diff(times) == 200_000))
            self.assertEqual(info["max_gap_ms"], 200)
            self.assertEqual(info["gaps_above_500ms"], 0)
            self.assertEqual(json.loads(json.dumps(info)), info)
            first = root / info["sources"][0]["file"]
            first.write_bytes(first.read_bytes()[8:])
            with self.assertRaisesRegex(ValueError, "hash"):
                clocks.aws_clock(root, day)
            (root / info["manifest"]).write_text(json.dumps({**info, "day": "2026-05-02"}))
            with self.assertRaisesRegex(ValueError, "manifest"):
                clocks.aws_clock(root, day)

    def test_quality_rejects_bad_clock_but_reports_short_gaps(self):
        start = clocks._hours("2026-10-01")[13]
        times = np.arange(start, start + US_PER_HOUR, 500_000)
        for bad in (times[::-1], times[:-60], times + US_PER_HOUR, times + 1,
                    np.delete(times, range(1, 25)), np.insert(times, 0, times[0])):
            with self.assertRaises(ValueError):
                clocks._quality(bad, start)
        self.assertEqual(clocks._quality(np.delete(times, [2]), start)["gaps_above_500ms"], 1)

    def test_range_rejects_whole_objects_and_inconsistent_headers(self):
        for status, bounds, etag in ((200, "bytes 8-11/16", "v1"), (206, "bytes 8-10/16", "v1"),
                                     (206, "bytes 8-11/16", "v2")):
            response = io.BytesIO(b"data")
            response.status = status
            response.headers = {"ETag": etag, "Content-Range": bounds}
            with patch.object(clocks, "urlopen", return_value=response):
                with self.assertRaises(ValueError):
                    clocks._range("https://example.org", 8, 4, "v1")

    def test_reads_only_footer_and_timestamp_chunks(self):
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ModuleNotFoundError:
            self.skipTest("requires the research dependencies")
        buf = io.BytesIO()
        data = pa.table({"unused": [9, 8, 7, 6],
                         "block_time": pa.array([110, 110, 130, 120], type=pa.timestamp("ms", tz="UTC")),
                         "more": [4, 3, 2, 1]})
        pq.write_table(data, buf, row_group_size=2)
        raw = buf.getvalue()
        requested = []

        def read(url, pos, count, tag=None):
            requested.append((pos, count))
            start = len(raw) - count if pos is None else pos
            return raw[start:start + count], "test", len(raw)

        with patch.object(clocks, "_range", side_effect=read):
            times, source = clocks._download_hour("fixture.parquet")
        self.assertEqual(times.tolist(), [110_000, 120_000, 130_000])
        self.assertEqual(requested[0], (None, 8))
        self.assertEqual(sum(requested[1]), len(raw) - 8)
        pf = pq.ParquetFile(buf)
        expected = []
        for i in range(2):
            col = pf.metadata.row_group(i).column(1)
            expected.append((col.dictionary_page_offset, col.total_compressed_size))
        self.assertEqual(requested[2:], expected)
        self.assertEqual(source["column_bytes"], sum(n for _, n in expected))


if __name__ == "__main__":
    unittest.main()
