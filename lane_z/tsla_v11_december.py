"""Reopen three V4 weeks for V1 on the archived five-feed decision clocks.

Only --download may fetch public AWS timestamps. Market inputs are local and
must match the original V4 ledgers. These are previously studied sessions.
"""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np

from .data import Book
from .tsla_cadence import DEVELOPMENT, RECHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL, HL_SYMBOLS, load_archive
from .tsla_events import MAX_AGE
from .tsla_execution import SYMBOL
from .tsla_open_data import DIAGNOSTIC
from .tsla_v6 import REPORTS
from .tsla_v6_clock import _download_day, aws_clock
from .tsla_v10_days import _session
from .tsla_v11_days import _trade_times


WEEKS = (DEVELOPMENT, RECHECK, DIAGNOSTIC[:5])
DAYS = sum(WEEKS, ())
DIRECTORY = Path("tsla-next/v11/december/aws")
V4 = {
    "development": "907c6dac8f3d0d7d7214f8c4180ee74a00ae7831890466cc548539fceebdf455",
    "recheck": "c89a1e500717569be9f31f0ab9f8706fe71ddb01026a09dba5e0f0f9af14304e",
    "diagnostic": "e43201413ee24235312164027d7aafad0f7246df91e72da90e0bd09020576a1b",
}


def _reference(day):
    if day not in DAYS:
        raise ValueError("use one of the three V4 weeks ending on December 4, 11 or 18")
    group = tuple(V4)[DAYS.index(day) // 5]
    raw = (REPORTS / f"tsla-v4-{group}.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != V4[group]:
        raise ValueError("unexpected V4 reference report")
    return group, json.loads(raw)["by_day"][day]["sha256"]


def _coverage(rows, day):
    """Report each decision feed, retaining gaps and the original local receipts."""
    if set(rows) != {*HL_SYMBOLS, BN_SYMBOL}:
        raise ValueError(f"{day}: expected all five V1 quote feeds")
    _, start, stop, _ = window_bounds(day, "regular")
    grid = np.arange(start, stop, 500_000, dtype=np.int64)
    quality = {}
    for symbol, q in rows.items():
        if (len(q) < 2 or q["receive"][0] > start or q["receive"][-1] < stop
                or np.any(q["receive"] < q["venue"]) or np.any(np.diff(q["receive"]) < 0)):
            raise ValueError(f"{day}: incomplete or invalid {symbol} quote receipts")
        _, ok = Book.observed(q).asof(grid, MAX_AGE)
        if not ok.any():
            raise ValueError(f"{day}: no usable {symbol} quote coverage")
        quality[symbol] = float(ok.mean())
    return quality


def load_day(root: Path, day: str):
    """Use complete V4 decision inputs and the V10 execution book and clock rules."""
    group, expected = _reference(day)
    rows, states, prints, archive = load_archive(Path(root) / "tsla-fresh-cryptohft", day, ceil_receipts=True)
    hashes = {f["file"]: f["sha256"] for f in archive["files"]}
    if (len(hashes) != len(archive["files"]) or expected != hashes
            or archive["day"] != day or archive["receipt_rounding"] != "ceil_us"):
        raise ValueError(f"{day}: market inputs differ from V4")
    coverage = _coverage(rows, day)
    clock, info = aws_clock(Path(root) / DIRECTORY, day)
    audit = {
        "day": day, "symbol": "xyz:TSLA", "source": "CryptoHFTData", "receipt_rounding": "ceil_us",
        "v4_group": group, "v4_sha256": V4[group], "sha256": hashes,
        "execution_book": "periodic_snapshots_top_5", "clock": "AWS fill blocks and TSLA trade times",
        "aws": info, "feed_valid_fraction_500ms": coverage,
    }
    # Keep every recorded quote for V1. Only the execution side and audit are
    # limited to the regular window and the same surrounding buffers as V10.
    _, states, prints, blocks, audit = _session(day, rows[SYMBOL], states, prints, clock, audit)
    audit["regular_trades"] = _trade_times(day, prints)
    return rows, states, prints, blocks, audit


def download(root):
    folder = Path(root) / DIRECTORY
    folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(partial(_download_day, folder), DAYS))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="Fetch missing AWS block-time columns only")
    args = parser.parse_args()
    if args.download:
        download(args.root)
    for day in DAYS:
        audit = load_day(args.root, day)[-1]
        print(day, json.dumps({k: v for k, v in audit.items() if k not in ("aws", "sha256")},
                              allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
