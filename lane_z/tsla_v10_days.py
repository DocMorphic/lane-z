"""Public historical June TSLA snapshots, prints and fill-bearing block clocks.

Only the explicit download command accesses the network. The five dates lack a
matching Binance book here and are for the Hyperliquid-only paper comparison.
"""

import argparse
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import urlopen

import numpy as np

from .data import Book, US_PER_MS
from .tsla_cadence import window_bounds
from .tsla_cryptohft import HL, _hl_hour, _quote_audit, _source, _trade_hour
from .tsla_events import MAX_AGE
from .tsla_execution import SYMBOL
from .tsla_v6_clock import _download_day, _hours, aws_clock


DAYS = tuple(f"2026-06-{i:02d}" for i in range(8, 13))
DIRECTORY = Path("tsla-next/v10/days")
BASE = "https://api.cryptohftdata.com/v1/download?file="
MAX_BYTES = 8 * 1024 * 1024


def _files(day):
    if day not in DAYS:
        raise ValueError("use the June 8–12 TSLA archive")
    yield from _hourly_files(day)


def _hourly_files(day):
    for hour, start in _hours(day).items():
        folder = Path(HL) / day / f"{hour:02d}"
        for kind in ("orderbook", "trades"):
            yield start, kind, folder / f"xyz:TSLA_{kind}.parquet"


def _decode(raw):
    """The provider can wrap older Parquet objects in a Zstandard frame."""
    if len(raw) > MAX_BYTES:
        raise ValueError("oversized hourly archive")
    if raw.startswith(b"\x28\xb5\x2f\xfd"):
        import pyarrow as pa

        with pa.CompressedInputStream(io.BytesIO(raw), "zstd") as stream:
            raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES or not raw.startswith(b"PAR1") or not raw.endswith(b"PAR1"):
        raise ValueError("invalid or oversized Parquet object")
    return raw


def _fetch(root, name):
    """Never overwrite a prior capture or save a partial HTTP response."""
    import pyarrow.parquet as pq

    path = root / name
    if path.exists():
        return
    url = BASE + quote(name.as_posix(), safe="/")
    for attempt in range(4):
        try:
            with urlopen(url, timeout=30) as reply:
                if reply.status != 200:
                    raise ValueError("expected a complete hourly file")
                data = _decode(reply.read(MAX_BYTES + 1))
            break
        except (URLError, TimeoutError, ConnectionError) as error:
            if attempt == 3 or isinstance(error, HTTPError) and error.code not in (429, 500, 502, 503, 504):
                raise
            if isinstance(error, HTTPError) and error.code == 429:
                delay = (error.headers or {}).get("Retry-After", "")
                time.sleep(int(delay) if delay.isdigit() else 60)
            else:
                time.sleep(2 ** attempt)
    if not pq.ParquetFile(io.BytesIO(data)).metadata.num_rows:
        raise ValueError(f"{name}: empty file")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)


def download(root):
    """Acquire the fixed week's TSLA depth and trades plus AWS clock columns."""
    _download_archive(root / DIRECTORY, DAYS)


def _download_archive(base, days):
    aws = base / "aws"
    aws.mkdir(parents=True, exist_ok=True)
    files = [name for day in days for _, _, name in _hourly_files(day)]
    for name in files:
        if not (base / name).exists():
            _fetch(base, name)
            time.sleep(1)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda day: _download_day(aws, day), days))


def _session(day, quotes, states, prints, aws, audit):
    """Check local quote usability separately from the execution clock."""
    _, start, stop, _ = window_bounds(day, "regular")
    lower, upper = start - 10_000_000, stop + 70_000_000
    rows = quotes[(quotes["receive"] >= lower) & (quotes["receive"] <= upper)]
    rows = rows[np.argsort(rows["receive"], kind="stable")]
    states = sorted((s for s in states if lower <= s.venue <= upper), key=lambda s: (s.venue, s.receipt))
    prints = sorted((p for p in prints if lower <= p.venue <= upper), key=lambda p: (p.venue, p.receipt))
    required = stop + 62_000_000
    if (len(rows) < 2 or rows["receive"][0] > start or rows["receive"][-1] < required
            or np.any(rows["venue"] > rows["receive"]) or not states or states[0].venue > start
            or states[-1].venue < required or not any(start <= p.venue < stop for p in prints)
            or not len(aws) or aws[0] > start or aws[-1] < required):
        raise ValueError(f"{day}: TSLA feeds or clock do not cover the session and possible closes")
    for a, b in zip(states, states[1:]):
        if a.venue == b.venue and (a.bids, a.asks) != (b.bids, b.asks):
            raise ValueError(f"{day}: conflicting TSLA snapshots at one venue timestamp")

    # Report the V4 quality screen without deleting a slow session from
    # the fixed week. This is measured before applying any receipt floors.
    grid = np.arange(start, stop, 500 * US_PER_MS)
    _, valid = Book.observed(rows).asof(grid, MAX_AGE)
    core = rows[(rows["receive"] >= start) & (rows["receive"] < stop)]
    if len(core) < 2 or not valid.any():
        raise ValueError(f"{day}: no usable TSLA quotes")
    quality = _quote_audit(core)
    passes = valid.mean() >= 0.9 and quality["median_receipt_spacing_ms"] <= 1_000

    # Periodic book snapshots are NOT evidence of a block. Use only fills
    # and deduplicated trade timestamps. Neither clock enters a decision.
    timestamps = np.fromiter((p.venue for p in prints), dtype=np.int64)
    blocks = np.union1d(aws, timestamps)
    section = blocks[np.searchsorted(blocks, start, side="right") - 1:np.searchsorted(blocks, required) + 1]
    gaps = np.diff(section)
    state_gaps = np.diff([s.venue for s in states])
    audit.update(
        quotes=quality, valid_fraction_500ms=float(valid.mean()), passes_v4_coverage=bool(passes),
        quote_age_limit_ms=MAX_AGE // US_PER_MS, max_receipt_gap_ms=float(np.diff(core["receive"]).max() / US_PER_MS),
        snapshots=len(states), trade_prints=len(prints), max_book_gap_ms=float(state_gaps.max() / US_PER_MS),
        book_gaps_above_10s=int((state_gaps > 10_000_000).sum()),
        trade_times_outside_aws=len(np.setdiff1d(timestamps, aws)),
        combined_gaps_over_500ms=int((gaps > 500 * US_PER_MS).sum()),
        max_block_gap_ms=float(gaps.max() / US_PER_MS),
    )
    return {SYMBOL: rows}, states, prints, blocks, audit


def load_day(root: Path, day: str):
    """Read one Hyperliquid-only day from the local data root. No network."""
    return _load_archive(Path(root) / DIRECTORY, day, _files(day))


def _load_archive(base, day, files):
    parts, states, prints, sources = [], [], {}, []
    for start, kind, name in files:
        path = base / name
        if kind == "orderbook":
            rows, depth, details = _hl_hour(path, SYMBOL, start, ceil_receipts=True)
            parts.append(rows)
            states.extend(depth)
        else:
            details = _trade_hour(path, start, prints, ceil_receipts=True)
        sources.append({**_source(base, path), **details})
    # _trade_hour keeps the earliest receipt of identical (venue, id) events.
    # This provider warns that old files could repeat trades after reconnects.
    if len({identifier for _, identifier in prints}) != len(prints):
        raise ValueError(f"{day}: TSLA trade ID reused with a different timestamp")
    clock, info = aws_clock(base / "aws", day)
    audit = {
        "day": day, "symbol": "xyz:TSLA", "source": "CryptoHFTData", "receipt_rounding": "ceil_us",
        "execution_book": "periodic_snapshots_top_5", "clock": "AWS fill blocks and TSLA trade times",
        "files": sources, "aws": info,
    }
    return _session(day, np.concatenate(parts), states, prints.values(), clock, audit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="Download missing public archives before auditing")
    args = parser.parse_args()
    if args.download:
        download(args.root)
    for day in DAYS:
        audit = load_day(args.root, day)[-1]
        print(day, json.dumps({k: v for k, v in audit.items() if k not in ("aws", "files")}, allow_nan=False))


if __name__ == "__main__":
    main()
