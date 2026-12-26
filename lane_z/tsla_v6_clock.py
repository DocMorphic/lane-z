"""Read the public AWS Hyperliquid fills clock for offline paper execution.

Only fill-bearing blocks appear. Read Parquet metadata and the block_time column
by byte range. Never use these timestamps to form trading signals.
"""

import argparse
import hashlib
import json
import re
import struct
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import numpy as np

from .data import US_PER_HOUR, US_PER_MS, timestamp


BASE = "https://aws-public-blockchain.s3.amazonaws.com/v1.1/hyperliquid/parquet/fills"
DAYS = tuple(f"2026-{m:02d}-01" for m in (4, 5, 6, 7, 9, 10, 12))
MAX_CHUNK = 8 * 1024 * 1024
MAX_OBJECT = 1024 * 1024 * 1024


def _hours(day):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("use ISO dates")
    start = int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp()) * 1_000_000
    first = (timestamp(day, 9, 35) - start) // US_PER_HOUR
    last = (timestamp(day, 15, 55) + 70_000_000 - start) // US_PER_HOUR
    return {h: start + h * US_PER_HOUR for h in range(first, last + 1)}


def _key(day, hour):
    return f"date={day}/node_fills_by_block-{hour:02d}.parquet"


def _range(url, start, length, etag=None):
    """Suffix read for the eight-byte footer marker, then fixed-size ranges."""
    if not 0 < length <= MAX_CHUNK or (start is not None and start < 0):
        raise ValueError("invalid Parquet range")
    spec = f"-{length}" if start is None else f"{start}-{start + length - 1}"
    headers = {"Range": f"bytes={spec}"}
    if etag:
        headers["If-Match"] = etag
    for attempt in range(4):
        try:
            with urlopen(Request(url, headers=headers), timeout=30) as reply:
                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", reply.headers.get("Content-Range", ""))
                tag = reply.headers.get("ETag")
                if reply.status != 206 or not match or not tag or etag and tag != etag:
                    raise ValueError("expected a version-consistent range response")
                first, last, size = map(int, match.groups())
                expected = size - length if start is None else start
                if (first != expected or last != first + length - 1 or last >= size or size > MAX_OBJECT):
                    raise ValueError("invalid object or byte range")
                data = reply.read(length + 1)
                if len(data) != length:
                    raise ValueError("truncated range")
                return data, tag, size
        except (URLError, TimeoutError, ConnectionError) as error:
            if attempt == 3 or isinstance(error, HTTPError) and error.code not in (429, 500, 502, 503, 504):
                raise
            time.sleep(2 ** attempt)


def _download_hour(key):
    import pyarrow as pa
    import pyarrow.parquet as pq

    url = f"{BASE}/{key}"
    trailer, tag, size = _range(url, None, 8)
    length, magic = struct.unpack("<I4s", trailer)
    offset = size - length - 8
    if magic != b"PAR1" or offset < 4:
        raise ValueError("unexpected Parquet trailer")

    def read(pos, count):
        data, _, total = _range(url, pos, count, tag)
        if total != size:
            raise ValueError("Parquet object size changed")
        return data

    footer = read(offset, length) + trailer
    digest = hashlib.sha256()
    selected = 0
    # Sparse local file gives Arrow the original byte offsets without requesting
    # any other columns. Read only the footer first, then the requested chunks.
    with tempfile.TemporaryFile() as tmp:
        tmp.write(magic)
        tmp.seek(offset)
        tmp.write(footer)
        tmp.flush()
        pf = pq.ParquetFile(tmp)
        if (pf.schema.names.count("block_time") != 1 or not 1 <= pf.num_row_groups <= 128
                or pf.schema_arrow.field("block_time").type != pa.timestamp("ms", tz="UTC")):
            raise ValueError("unexpected AWS block_time layout")
        column = pf.schema.names.index("block_time")
        for group in range(pf.num_row_groups):
            chunk = pf.metadata.row_group(group).column(column)
            pos = chunk.dictionary_page_offset or chunk.data_page_offset
            length = chunk.total_compressed_size
            if (chunk.path_in_schema != "block_time" or chunk.file_path or pos < 4
                    or pos + length > offset or chunk.total_uncompressed_size > 4 * MAX_CHUNK):
                raise ValueError("invalid block_time chunk")
            data = read(pos, length)
            tmp.seek(pos)
            tmp.write(data)
            digest.update(data)
            selected += len(data)
        tmp.flush()
        arr = pf.read(columns=["block_time"], use_threads=False)["block_time"]
        if not len(arr) or arr.null_count:
            raise ValueError("missing block time")
        times = np.unique(arr.cast(pa.int64()).to_numpy()) * US_PER_MS
    source = {"key": key, "etag": tag, "object_bytes": size, "column_bytes": selected,
              "column_sha256": digest.hexdigest(), "footer_sha256": hashlib.sha256(footer).hexdigest()}
    return times, source


def _quality(times, start):
    if (times.dtype != np.dtype("<i8") or times.ndim != 1 or len(times) < 2
            or times[0] < start - 10_000_000 or times[0] > start + 10_000_000
            or abs(int(times[-1]) - start - US_PER_HOUR) > 10_000_000
            or (times % US_PER_MS).any()):
        raise ValueError("clock does not cover its UTC hour")
    gaps = np.diff(times)
    if (gaps <= 0).any() or gaps.max() > 10_000_000:
        raise ValueError("clock is unordered or has a long gap")
    return {"count": len(times), "first_us": int(times[0]), "last_us": int(times[-1]),
            "max_gap_ms": int(gaps.max() // US_PER_MS),
            "gaps_above_500ms": int((gaps > 500_000).sum())}


def _download_day(root, day, *, hours=None):
    """Use a separate directory for each custom hour range within a day."""
    hours = _hours(day) if hours is None else hours
    manifest = root / f"{day}.json"
    if not manifest.exists():
        sources = []
        for hour, start in hours.items():
            times, source = _download_hour(_key(day, hour))
            raw = times.astype("<i8").tobytes()
            path = root / f"{day}-{hour:02d}.i64"
            source.update(_quality(times, start), file=path.name, sha256=hashlib.sha256(raw).hexdigest())
            if path.exists():
                if path.read_bytes() != raw:
                    raise ValueError(f"{path.name} differs from prior download")
            else:
                with path.open("xb") as stream:
                    stream.write(raw)
            sources.append(source)
        with manifest.open("x") as stream:
            json.dump({"day": day, "base": BASE, "sources": sources}, stream, indent=2)
            stream.write("\n")
    times, audit = aws_clock(root, day, hours=hours)
    print(day, len(times), "distinct block times,", audit["max_gap_ms"], "ms max gap", flush=True)


def aws_clock(root, day, *, hours=None):
    """Load and verify locally archived clock columns. This never goes online."""
    hours = _hours(day) if hours is None else hours
    manifest = Path(root) / f"{day}.json"
    raw = manifest.read_bytes()
    info = json.loads(raw)
    if info["day"] != day or info["base"] != BASE or len(info["sources"]) != len(hours):
        raise ValueError("unexpected AWS clock manifest")
    parts = []
    for (hour, start), source in zip(hours.items(), info["sources"], strict=True):
        name = f"{day}-{hour:02d}.i64"
        if source["file"] != name or source["key"] != _key(day, hour):
            raise ValueError("wrong hourly clock source")
        data = (Path(root) / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != source["sha256"]:
            raise ValueError("wrong clock hash")
        times = np.frombuffer(data, dtype="<i8")
        if not _quality(times, start).items() <= source.items():
            raise ValueError("clock quality differs from the manifest")
        parts.append(times)
    clock = np.unique(np.concatenate(parts))
    gaps = np.diff(clock)
    if gaps.max() > 10_000_000:
        raise ValueError("gap between adjacent hourly files")
    return clock, {**info, "manifest": manifest.name, "manifest_sha256": hashlib.sha256(raw).hexdigest(),
                   "sha256": hashlib.sha256(clock.astype("<i8").tobytes()).hexdigest(),
                   "count": len(clock), "max_gap_ms": int(gaps.max() // US_PER_MS),
                   "gaps_above_500ms": int((gaps > 500_000).sum())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("dates", nargs="*")
    args = parser.parse_args()
    args.root.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda day: _download_day(args.root, day), dict.fromkeys(args.dates or DAYS)))


if __name__ == "__main__":
    main()
