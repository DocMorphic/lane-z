"""Overlapping TSLA fill probes against a verified two-minute order-level book.

The Binance move picks a direction for an execution diagnostic. There is no
forecast, position, exit, or P&L. Only --download may fetch public AWS times.
"""

import argparse
import hashlib
import json
from bisect import bisect_right
from dataclasses import dataclass
from operator import attrgetter
from pathlib import Path

import numpy as np

from .data import BPS, QUOTE_DTYPE, US_PER_MS, Book
from .replay import ENTRY_LIMIT_BPS, SPREAD_CAP_BPS, price_limit
from .tsla_cryptohft import _binance_hour
from .tsla_depth import sweep_depth, top_quote
from .tsla_depth_data import DepthState
from .tsla_events import MAX_AGE
from .tsla_queue_audit import COIN, DIGESTS, POLL_MS, SAMPLE_MS, audit, load_sample
from .tsla_v4 import EXEC
from .tsla_v5 import WAIT_MS
from .tsla_v6_clock import _download_day, _hours, aws_clock
from .tsla_v10_order import MakerBook


DAY = "2026-11-10"
HOUR = 15
CLOCK = Path("tsla-next/v12/l4/aws")
BINANCE = Path("venue/hours/binance_futures_2026-11-10_15_TSLAUSDT.parquet")
BINANCE_SHA = "0acc269be2ffa01ea74f9182ee3b2e2738ec1bcc6d49d93d29b5dcd104c70fb9"
AWS_SHA = "844c6b6efba198965d8263ee8c302a6c17823b55f03d4db8943f79931d175505"
HL_MS, BN_MS = 419, 156
DELAYS = (250, 500)
MOVE_BPS = 3
VENUE = attrgetter("venue")


@dataclass(frozen=True)
class Probe:
    decision: int
    side: int
    limit: float
    requested: int
    strong: bool


def reconstruct(root):
    """Copy the complete bid and ask levels after each block, including the initial checkpoint."""
    full = []

    def save(ms, levels):
        t = ms * US_PER_MS
        bids = tuple(sorted(levels["B"].items(), reverse=True))
        asks = tuple(sorted(levels["A"].items()))
        full.append(DepthState(t, t, bids, asks))

    points, updates, prints = load_sample(root)
    verified = audit(points, updates, prints, on_state=save)
    info = {k: verified[k] for k in ("verified_endpoints", "blocks_with_updates", "updates")}
    info.update(sha256=DIGESTS, start_us=full[0].venue, last_us=full[-1].venue, trades=len(prints))
    return full, prints, info


def samples(full):
    """Sample the latest complete state at each half second. Delivery is separate."""
    width = SAMPLE_MS * US_PER_MS
    start = (full[0].venue + width - 1) // width * width
    result = []
    for t in range(start, full[-1].venue + 1, width):
        current = full[bisect_right(full, t, key=VENUE) - 1]
        result.append(DepthState(t, t + HL_MS * US_PER_MS, current.bids[:5], current.asks[:5]))
    return result


def probes(sampled, bn, last):
    """Both ends of the one-second Binance move must be fresh when observed."""
    leader = bn.copy()
    leader["receive"] = np.maximum.accumulate(np.maximum(bn["receive"], bn["venue"] + BN_MS * US_PER_MS))
    book = Book.observed(leader)
    grid = np.arange(sampled[0].venue, last, POLL_MS * US_PER_MS, dtype=np.int64)
    now, ok = book.asof(grid, MAX_AGE)
    past, fresh = book.asof(grid - 1_000_000, MAX_AGE)
    before = past["bid"] + past["ask"]
    change = now["bid"] + now["ask"] - before
    target = Book.observed(np.array([top_quote(s) for s in sampled], dtype=QUOTE_DTYPE))
    q, valid = target.asof(grid, MAX_AGE)
    tight = (q["ask"] - q["bid"]) * BPS <= SPREAD_CAP_BPS * (q["ask"] + q["bid"]) / 2 + 1e-8
    orders = []
    # The midpoint can be unchanged even if the two decimal summands differ.
    for i in np.flatnonzero(ok & fresh & valid & tight & (np.abs(change) > 1e-10)):
        side = 1 if change[i] > 0 else -1
        ref = float(q["ask" if side > 0 else "bid"][i])
        size = int(EXEC.notional_usd / ref / EXEC.lot_size)
        strong = bool(abs(change[i]) * BPS >= MOVE_BPS * before[i] - 1e-8)
        orders.append(Probe(int(grid[i]), side, price_limit(ref, side, ENTRY_LIMIT_BPS), size, strong))
    return orders


def paired(order, match, sampled, prints, full):
    """Debit intervening prints only on the sampled side. L4 is already post-block."""
    if match is None or match < max(sampled[0].venue, full[0].venue) or match > full[-1].venue:
        return None
    snap = sampled[bisect_right(sampled, match, key=VENUE) - 1]
    exact = full[bisect_right(full, match, key=VENUE) - 1]
    if match - snap.venue >= SAMPLE_MS * US_PER_MS:
        return None
    lo = bisect_right(prints, snap.venue, key=VENUE)
    hi = bisect_right(prints, match, key=VENUE)
    spec = order.side, order.limit, order.requested
    approx = sweep_depth(snap, prints[lo:hi], *spec)
    truth = sweep_depth(exact, (), *spec)
    return approx, truth


def summarize(rows):
    names = ("miss", "partial", "full")
    matrix = {r: dict.fromkeys(names, 0) for r in names}
    stats = dict(probes=len(rows), unknown=0, sampled_lots=0, l4_lots=0, overstated=0,
                 understated=0, equal_size_different_price=0, sample_rows_l4_columns=matrix)
    for order, outcome in rows:
        if outcome is None:
            stats["unknown"] += 1
            continue
        (x, px), (y, py) = outcome
        a, b = ("miss" if not n else "full" if n == order.requested else "partial" for n in (x, y))
        matrix[a][b] += 1
        stats["sampled_lots"] += x
        stats["l4_lots"] += y
        stats["overstated"] += int(x > y)
        stats["understated"] += int(x < y)
        stats["equal_size_different_price"] += int(x == y and x > 0 and abs(px - py) > 1e-9)
    return stats


def study(root, download=False):
    hours = {HOUR: _hours(DAY)[HOUR]}
    if download:
        (root / CLOCK).mkdir(parents=True, exist_ok=True)
        _download_day(root / CLOCK, DAY, hours=hours)
    aws, source = aws_clock(root / CLOCK, DAY, hours=hours)
    if source["sha256"] != AWS_SHA or hashlib.sha256((root / BINANCE).read_bytes()).hexdigest() != BINANCE_SHA:
        raise ValueError("unexpected AWS or Binance archive")
    bn, audit_bn = _binance_hour(root / BINANCE, hours[HOUR], ceil_receipts=True)
    full, prints, info = reconstruct(root / "tsla-next/v4-extra")
    first, last = full[0].venue, full[-1].venue
    if not (aws[0] <= first < last <= aws[-1] and bn["receive"][0] <= first - 1_000_000
            and bn["receive"][-1] >= last):
        raise ValueError("feeds do not bracket order sample")
    window = aws[(aws >= first) & (aws <= last)]
    clock = np.union1d(window, [s.venue for s in full[1:]])
    sampled = samples(full)
    orders = probes(sampled, bn, last)
    runs = {}
    for delay in DELAYS:
        book = MakerBook(full, prints, clock, outbound_ms=delay)
        outcomes = [(o, paired(o, book.arrival(o.decision), sampled, prints, full)) for o in orders]
        runs[str(delay)] = {"all": summarize(outcomes),
                            "at_least_3bp": summarize([row for row in outcomes if row[0].strong])}
    return {
        "mode": "paper_only_overlapping_fill_probes", "coin": COIN, "order_book": info,
        "binance": {**audit_bn, "file": BINANCE.as_posix(), "sha256": BINANCE_SHA,
                    "updates_inside_window": int(((bn["venue"] > first) & (bn["venue"] <= last)).sum())},
        "aws": source, "aws_times_in_window": len(window), "union_times": len(clock),
        "max_gap_ms": int(np.diff(clock).max() // US_PER_MS),
        "assumptions": {"sample_ms": SAMPLE_MS, "sample_levels": 5, "samples": len(sampled),
                        "hl_delivery_ms": HL_MS, "binance_floor_ms": BN_MS, "poll_ms": POLL_MS,
                        "move_interval_ms": 1000, "max_age_ms": MAX_AGE // US_PER_MS,
                        "subset_min_bps": MOVE_BPS, "spread_cap_bps": SPREAD_CAP_BPS,
                        "entry_limit_bps": ENTRY_LIMIT_BPS, "notional_usd": EXEC.notional_usd,
                        "lot_size": EXEC.lot_size, "block_wait_cap_ms": WAIT_MS},
        "runs": runs,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--download", action="store_true", help="fetch the missing hour of public AWS times")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    report = study(args.root, args.download)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
