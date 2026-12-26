"""Two fixed historical TSLA weeks with Hyperliquid receipt times and public AWS clocks."""

import argparse
import json
from pathlib import Path

import numpy as np

from .data import US_PER_MS
from .tsla_cadence import window_bounds
from .tsla_v10_days import _download_archive, _hourly_files, _load_archive


WEEKS = tuple(tuple(f"2026-05-{day:02d}" for day in range(monday, monday + 5)) for monday in (11, 18))
DAYS = WEEKS[0] + WEEKS[1]
DIRECTORY = Path("tsla-next/v11/days")


def _trade_times(day, prints):
    """Report exchange and receipt coverage before simulated delays are applied."""
    _, start, stop, _ = window_bounds(day, "regular")
    venue = np.fromiter((p.venue for p in prints), dtype=np.int64)
    received = np.fromiter((p.receipt for p in prints), dtype=np.int64)
    side = np.fromiter((p.side for p in prints), dtype=np.int64)
    if (np.any(received < venue) or np.any(np.diff(venue) < 0)
            or not np.isin(side, (-1, 1)).all()):
        raise ValueError(f"{day}: invalid TSLA trades or clocks")
    active = (venue >= start) & (venue < stop)
    if not active.any():
        raise ValueError(f"{day}: no trades in the regular decision window")
    delay = (received[active] - venue[active]) / US_PER_MS
    return {
        "aggressive_buys": int(np.count_nonzero(active & (side > 0))),
        "aggressive_sells": int(np.count_nonzero(active & (side < 0))),
        "median_receipt_delay_ms": float(np.median(delay)),
        "p90_receipt_delay_ms": float(np.quantile(delay, 0.9)),
        "max_receipt_delay_ms": float(delay.max()),
        "reordered_receipts": int((np.diff(received[active]) < 0).sum()),
        "received_after_stop": int(np.count_nonzero(active & (received >= stop))),
    }


def load_day(root: Path, day: str):
    """Read only local files. Venue-sorted prints must be reordered for receipt-based features."""
    if day not in DAYS:
        raise ValueError("use May 11–15 or May 18–22, 2026")
    rows, states, prints, blocks, audit = _load_archive(Path(root) / DIRECTORY, day, _hourly_files(day))
    audit["regular_trades"] = _trade_times(day, prints)
    return rows, states, prints, blocks, audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="Download missing public archives before auditing")
    args = parser.parse_args()
    if args.download:
        _download_archive(args.root / DIRECTORY, DAYS)
    for day in DAYS:
        audit = load_day(args.root, day)[-1]
        print(day, json.dumps({k: v for k, v in audit.items() if k not in ("aws", "files")}, allow_nan=False))


if __name__ == "__main__":
    main()
