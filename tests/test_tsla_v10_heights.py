"""Public clock evidence, pairing integrity and offline cache checks."""

import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from lane_z import tsla_v10_heights as clock
from lane_z import tsla_v6_clock as original


class HeightTests(unittest.TestCase):
    def test_fill_aggregation_preserves_pairs_and_detects_conflicts(self):
        def pairs(numbers):
            return clock._pairs(np.array([300, 100, 300, 700]), np.array(numbers))

        self.assertEqual(pairs([8, 5, 8, 9]).tolist(), [[100, 5], [300, 8], [700, 9]])
        for bad in ([8, 5, 7, 9], [8, 8, 8, 9], [8, 9, 8, 7], [8, 5, 8, 0]):
            with self.assertRaises(ValueError):
                pairs(bad)

    def test_aws_queries_only_the_requested_chunks_and_footer(self):
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ModuleNotFoundError:
            self.skipTest("requires research dependencies")
        for adjacent in (True, False):
            columns = {
                "other": pa.array([4, 5, 2, 1]),
                "block_number": pa.array([110, 115, 115, 124]),
                "block_time": pa.array([4, 5, 5, 7], type=pa.timestamp("ms", tz="UTC")),
            }
            if not adjacent:
                columns = {n: columns[n] for n in ("block_number", "other", "block_time")}
            buf = io.BytesIO()
            pq.write_table(pa.table(columns), buf, row_group_size=2)
            raw = buf.getvalue()
            requested = []

            def read(url, pos, count, tag=None):
                pos = len(raw) - count if pos is None else pos
                requested.append((pos, count, tag))
                return raw[pos:pos + count], "etag", len(raw)

            with patch.object(original, "_range", side_effect=read):
                times, source = original._download_hour("example.parquet")
            requested.clear()
            with patch.object(clock, "_range", side_effect=read):
                pairs, report = clock._download_hour(source)
                self.assertEqual(pairs[:, 0].tolist(), times.tolist())
                self.assertEqual(pairs[:, 1].tolist(), [110, 115, 124])
                self.assertTrue(all(tag == "etag" for _, _, tag in requested))
                self.assertEqual(len(requested), 4 if adjacent else 6)
                pf = pq.ParquetFile(buf)
                height_chunks = []
                for i in range(2):
                    chunk = pf.metadata.row_group(i).column(pf.schema.names.index("block_number"))
                    pos = chunk.dictionary_page_offset or chunk.data_page_offset
                    height_chunks.append(raw[pos:pos + chunk.total_compressed_size])
                data = b"".join(height_chunks)
                self.assertEqual(report["block_number_sha256"], clock._sha(data))
                self.assertEqual(report["block_number_bytes"], len(data))
                self.assertEqual(sum(n for _, n, _ in requested[2:]), len(data) + source["column_bytes"])
                for key in ("etag", "column_sha256", "footer_sha256"):
                    with self.assertRaises(ValueError):
                        clock._download_hour({**source, key: "changed"})

    def test_cache_verification_and_hour_overlap(self):
        day = clock.DAYS[0]
        stamps = np.array([3, 5, 6, 8, 9], dtype="<i8") * 1_000_000
        numbers = np.array([2, 4, 7, 8, 12], dtype="<i8")
        parts = [np.column_stack((stamps[i:i + 3], numbers[i:i + 3])) for i in (0, 2)]
        sources = [{"file": f"test-{n}.i64", "sha256": clock._sha(p[:, 0].tobytes()), "count": len(p)}
                   for n, p in enumerate(parts)]
        old = {"sources": sources, "manifest_sha256": "manifest", "sha256": clock._sha(stamps.tobytes())}
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(clock, "aws_clock", return_value=(stamps, old)) as verified,
              patch.object(clock, "_download_hour", side_effect=[(part, {}) for part in parts]) as fetch):
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                clock.heights(root, day)
            fetch.assert_not_called()
            for download in (True, False, True):
                ts, block, audit = clock.heights(root, day, download=download)
                self.assertTrue(np.array_equal(ts, stamps))
                self.assertTrue(np.array_equal(block, numbers))
                self.assertEqual(audit["missing_heights"], 6)
                self.assertEqual(json.loads(json.dumps(audit)), audit)
            self.assertEqual(fetch.call_count, 2)
            verified.return_value = (stamps[1:], old)
            with self.assertRaisesRegex(ValueError, "daily timestamps"):
                clock.heights(root, day)
            verified.return_value = (stamps, old)
            path = root / clock.CACHE / sources[0]["file"]
            path.write_bytes(path.read_bytes()[:-1])
            with self.assertRaisesRegex(ValueError, "cached block"):
                clock.heights(root, day)

    def test_invalid_date_and_time_column_abort_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                clock.heights(root, "2026-06-07", download=True)
            with patch.object(clock, "_download_hour", return_value=(np.array([[1, 2]]), {})):
                with self.assertRaisesRegex(ValueError, "hourly timestamps"):
                    clock._hour(root, {"file": "bad.i64", "sha256": "other"}, True)
            self.assertFalse(list(root.iterdir()))


if __name__ == "__main__":
    unittest.main()
