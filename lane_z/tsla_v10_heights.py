"""Recover observed block heights for the fixed June TSLA paper sessions.

Only the public AWS Parquet footer and two clock columns are requested.
Missing heights are evidence of an incomplete clock, never inferred fills.
"""

import argparse
import hashlib
import json
import struct
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .data import US_PER_MS
from .tsla_v6_clock import BASE, MAX_CHUNK, _range, aws_clock
from .tsla_v10_days import DAYS, DIRECTORY


CACHE = DIRECTORY.parent / "heights"
COLUMNS = ("block_number", "block_time")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _pairs(times, numbers):
    """Deduplicate fill rows but fail closed on ambiguous or unordered clocks."""
    if (times.ndim != 1 or times.shape != numbers.shape or not len(times)
            or np.any(times <= 0) or np.any(numbers <= 0)):
        raise ValueError("invalid block time or height")
    ts, indexes, inverse = np.unique(times, return_index=True, return_inverse=True)
    heights = numbers[indexes]
    if not np.array_equal(numbers, heights[inverse]):
        raise ValueError("multiple observed block heights at one timestamp")
    if np.any(np.diff(heights) <= 0):
        raise ValueError("non-increasing heights across timestamps")
    return np.column_stack((ts, heights)).astype("<i8", copy=False)


def _download_hour(source):
    """Keep row pairing across groups and verify the V6 time column byte for byte."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    url = f"{BASE}/{source['key']}"
    size = source["object_bytes"]

    def read(pos, count):
        data, tag, total = _range(url, pos, count, source["etag"])
        if tag != source["etag"] or total != size:
            raise ValueError("AWS Parquet source changed")
        return data

    trailer = read(None, 8)
    length, magic = struct.unpack("<I4s", trailer)
    offset = size - length - 8
    if magic != b"PAR1" or offset < 4:
        raise ValueError("invalid AWS Parquet trailer")
    footer = read(offset, length) + trailer
    if _sha(footer) != source["footer_sha256"]:
        raise ValueError("original clock footer does not match")
    hashes = {name: hashlib.sha256() for name in COLUMNS}
    sizes = dict.fromkeys(COLUMNS, 0)
    with tempfile.TemporaryFile() as tmp:
        tmp.write(magic)
        tmp.seek(offset)
        tmp.write(footer)
        tmp.flush()
        pf = pq.ParquetFile(tmp)
        if (not 1 <= pf.num_row_groups <= 128 or any(pf.schema.names.count(n) != 1 for n in COLUMNS)
                or pf.schema_arrow.field("block_time").type != pa.timestamp("ms", tz="UTC")
                or pf.schema_arrow.field("block_number").type != pa.int64()):
            raise ValueError("unexpected AWS clock column layout")
        for group in range(pf.num_row_groups):
            chunks = []
            for name in COLUMNS:
                chunk = pf.metadata.row_group(group).column(pf.schema.names.index(name))
                pos = chunk.dictionary_page_offset or chunk.data_page_offset
                count = chunk.total_compressed_size
                if (chunk.path_in_schema != name or chunk.file_path or pos < 4 or pos + count > offset
                        or not 0 < count <= MAX_CHUNK or chunk.total_uncompressed_size > 4 * MAX_CHUNK):
                    raise ValueError("invalid AWS clock column chunk")
                chunks.append((pos, count))
            # Request adjacent column chunks together only when no other bytes intervene.
            (a, n), (b, m) = chunks
            if a + n == b and n + m <= MAX_CHUNK:
                raw = read(a, n + m)
                parts = (raw[:n], raw[n:])
            else:
                parts = (read(a, n), read(b, m))
            for name, (pos, count), raw in zip(COLUMNS, chunks, parts, strict=True):
                tmp.seek(pos)
                tmp.write(raw)
                hashes[name].update(raw)
                sizes[name] += count
        if (hashes["block_time"].hexdigest() != source["column_sha256"]
                or sizes["block_time"] != source["column_bytes"]):
            raise ValueError("original clock column does not match")
        tmp.flush()
        table = pf.read(columns=list(COLUMNS), use_threads=False)
        if any(table[name].null_count for name in COLUMNS):
            raise ValueError("missing AWS block number or time")
        times = table["block_time"].cast(pa.int64()).to_numpy() * US_PER_MS
        pairs = _pairs(times, table["block_number"].to_numpy())
    return pairs, {"block_number_sha256": hashes["block_number"].hexdigest(),
                   "block_number_bytes": sizes["block_number"]}


def _hour(directory, source, download):
    path = directory / source["file"]
    manifest = path.with_suffix(".json")
    if download and not manifest.exists():
        pairs, stats = _download_hour(source)
        data = pairs.tobytes()
        if _sha(pairs[:, 0].tobytes()) != source["sha256"]:
            raise ValueError("hourly timestamps differ from V6 clock")
        if path.exists():
            if path.read_bytes() != data:
                raise ValueError("existing height array differs from AWS")
        else:
            with path.open("xb") as handle:
                handle.write(data)
        with manifest.open("x") as handle:
            json.dump({"clock_source": source, **stats, "pairs_sha256": _sha(data)}, handle, indent=2)
            handle.write("\n")
    meta = manifest.read_bytes()
    record = json.loads(meta)
    raw = path.read_bytes()
    if (record["clock_source"] != source or record["pairs_sha256"] != _sha(raw)
            or len(raw) != source["count"] * 16):
        raise ValueError("cached block heights or clock source changed")
    result = np.frombuffer(raw, dtype="<i8").reshape(-1, 2)
    if _sha(result[:, 0].tobytes()) != source["sha256"]:
        raise ValueError("cached timestamps differ from V6 clock")
    return result, {**record, "manifest_sha256": _sha(meta)}


def heights(root, day, *, download=False):
    """Return strictly increasing UTC microseconds, paired heights and evidence."""
    if day not in DAYS:
        raise ValueError("use a June TSLA comparison day")
    expected, old = aws_clock(Path(root) / DIRECTORY / "aws", day)
    cache = Path(root) / CACHE
    if download:
        cache.mkdir(parents=True, exist_ok=True)
    hourly = [_hour(cache, source, download) for source in old["sources"]]
    # Adjacent hourly files may share a boundary block.
    times, numbers = np.concatenate([pairs for pairs, _ in hourly]).T
    pairs = _pairs(times, numbers)
    stamps, blocks = pairs.T
    if not np.array_equal(stamps, expected):
        raise ValueError("daily timestamps differ from V6 clock")
    gaps = np.diff(blocks) - 1
    audit = {
        "day": day, "base": BASE, "sources": [info for _, info in hourly],
        "clock_manifest_sha256": old["manifest_sha256"], "clock_sha256": old["sha256"],
        "pairs_sha256": _sha(pairs.tobytes()), "count": len(stamps),
        "first_height": int(blocks[0]), "last_height": int(blocks[-1]),
        "missing_heights": int(gaps.sum()), "gaps_above_500ms": int((np.diff(stamps) > 500_000).sum()),
    }
    return stamps, blocks, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="Download missing height pairs")
    args = parser.parse_args()

    def check(day):
        audit = heights(args.root, day, download=args.download)[2]
        print(day, audit["count"], "observed heights,", audit["missing_heights"], "absent", flush=True)

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(check, DAYS))


if __name__ == "__main__":
    main()
