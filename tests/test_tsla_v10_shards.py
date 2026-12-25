"""Public shard boundaries, offline cache and block-header validation."""

import hashlib
import io
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from lane_z import tsla_v10_shards as shards

try:
    import msgpack
except ModuleNotFoundError:
    msgpack = None


LAST = 1_027_700_100


class ExplorerShardTests(unittest.TestCase):
    def test_inclusive_directory_boundaries_and_last_height(self):
        for last, directories in (
            (LAST, "1000000000/1027700000"),
            (1_027_700_000, "1000000000/1027600000"),
            (1_000_000_000, "900000000/999900000"),
            (1_241_652_700, "1200000000/1241600000"),
        ):
            self.assertEqual(shards._url(last), f"{shards.BASE}/{directories}/{last}.rmp.lz4")
        for bad in (-100, 0, True, 50, LAST + 1, str(LAST), float(LAST)):
            with self.assertRaises(ValueError):
                shards._url(bad)

    def test_only_cache_valid_compressed_bytes_and_return_aggregate_audit(self):
        raw = b"example compressed data"
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(shards, "_fetch", return_value=raw) as fetch,
              patch.object(shards.subprocess, "run") as decompress,
              patch.object(shards, "_times") as decode):
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                shards.shard(root, LAST)
            fetch.assert_not_called()
            decompress.return_value.stdout = b"decoded"
            decode.side_effect = ValueError("invalid heights")
            with self.assertRaisesRegex(ValueError, "heights"):
                shards.shard(root, LAST, download=True)
            self.assertFalse(any(root.rglob("*")))
            decode.side_effect = None
            decode.return_value = list(range(100))
            times, audit = shards.shard(root, LAST, download=True)
            self.assertEqual(times, list(range(100)))
            self.assertEqual(audit, dict(file=f"{LAST}.rmp.lz4", url=shards._url(LAST),
                                         sha256=hashlib.sha256(raw).hexdigest(),
                                         first_height=LAST - 99, last_height=LAST))
            self.assertEqual((root / "tsla-next/v10/shards" / audit["file"]).read_bytes(), raw)
            self.assertEqual(shards.shard(root, LAST), (times, audit))
            self.assertEqual(shards.shard(root, LAST, download=True), (times, audit))
            self.assertEqual(fetch.call_count, 2)
            decode.assert_called_with(b"decoded", LAST)

    def test_short_responses_are_rejected(self):
        for status, length in ((206, 3), (200, 4), (200, 0)):
            response = io.BytesIO(b"abc")
            response.status = status
            response.headers = {"Content-Length": str(length)}
            with patch.object(shards, "urlopen", return_value=response):
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    shards._fetch(shards._url(LAST))


@unittest.skipIf(msgpack is None, "optional explorer replay requires msgpack")
class ShardHeaderTests(unittest.TestCase):
    def setUp(self):
        first = datetime(2026, 6, 8, 14, 37, 50, 682999)
        self.blocks = []
        for i in range(100):
            stamp = (first + timedelta(milliseconds=70 * i)).isoformat() + "999"
            self.blocks.append({"txs": [{"unsupported": {1: "ignore"}}],
                                "header": {"height": LAST - 99 + i, "block_time": stamp}})

    def test_floor_nanoseconds_to_utc_milliseconds_and_ignore_other_fields(self):
        times = shards._times(msgpack.packb(self.blocks), LAST)
        self.assertEqual(times, [1_780_929_470_682_000 + i * 70_000 for i in range(100)])
        self.assertTrue(all(type(t) is int for t in times))

    def test_reject_short_extra_and_trailing_data(self):
        data = msgpack.packb(self.blocks)
        for bad in (msgpack.packb(self.blocks[1:]), data[:-1], data + b"\x00"):
            with self.assertRaises(ValueError):
                shards._times(bad, LAST)

    def test_header_identity_timestamp_and_order(self):
        header = self.blocks[5]["header"]
        for field, value in (("height", LAST), ("height", float(header["height"])),
                             ("block_time", "2026-06-08T14:37:51+01:00"),
                             ("block_time", self.blocks[4]["header"]["block_time"]),
                             ("block_time", "2026-06-08T14:37:50.001")):
            with patch.dict(header, {field: value}), self.assertRaises(ValueError):
                shards._times(msgpack.packb(self.blocks), LAST)


if __name__ == "__main__":
    unittest.main()
