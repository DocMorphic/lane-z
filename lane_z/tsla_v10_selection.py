"""Retrospective venue midpoint comparisons on the original V10 TSLA entry attempts."""

import argparse
import hashlib
import json
from bisect import bisect_right
from functools import partial
from math import isfinite
from pathlib import Path
from statistics import fmean

from .data import BPS, US_PER_MS, Book
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import MAX_AGE
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS, load_day
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10 import DELAYS, total
from .tsla_v10_order import MakerBook
from .tsla_v10_replay import ACK, ENTRY_REST_MS, EXIT_REST_MS, VENUE, LocalQuotes, run, signals


REGULAR = REPORTS / "tsla-v10-regular.json"
REGULAR_SHA256 = "1444a3e3d7bcc6287f32a8a84f7b606b985cfa6b5cd5fb69d76087c1c8a135a5"
HORIZONS = (1, 5)


class EntryLog(MakerBook):
    """Record actual sequential entry submissions. Do not retain exit orders."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.attempts = []

    def post(self, *args, rest_ms, **kwargs):
        if ENTRY_REST_MS == EXIT_REST_MS or rest_ms not in (ENTRY_REST_MS, EXIT_REST_MS):
            raise ValueError("ambiguous V10 order leg")
        order = super().post(*args, rest_ms=rest_ms, **kwargs)
        if rest_ms == ENTRY_REST_MS:
            self.attempts.append(order)
        return order


def midpoint(states, time):
    """Last execution-side state at or before the timestamp. Never extrapolate."""
    if not states or time > states[-1].venue:
        return None
    i = bisect_right(states, time, key=VENUE) - 1
    if i < 0:
        return None
    state = states[i]
    if time - state.venue > MAX_AGE or not state.bids or not state.asks:
        return None
    bid, ask = state.bids[0][0], state.asks[0][0]
    return (bid + ask) / 2 if 0 < bid < ask and isfinite(ask) else None


def observations(states, attempts):
    """Classify by eventual fill, with a common clock even for orders that expire."""
    rows = []
    for order in attempts:
        if order.status == "post_only_reject":
            continue
        if order.status not in ("filled", "partial", "expired"):
            raise ValueError("unknown entry outcome")
        start = midpoint(states, order.arrival)
        if start is None:
            raise ValueError("accepted order lacks a valid placement midpoint")
        row = {
            "group": "filled" if order.filled else "expired",
            "partial": order.status == "partial",
            "during_cancel": order.last_fill is not None
            and order.last_fill >= order.arrival + ACK + ENTRY_REST_MS * US_PER_MS,
        }
        for seconds in HORIZONS:
            time = order.arrival + seconds * 1_000_000
            price = midpoint(states, time)
            row[seconds] = {
                "from_limit": None if price is None else order.side * (price / order.limit - 1) * BPS,
                "from_mid": None if price is None else order.side * (price / start - 1) * BPS,
                "first_fill_later": order.first_fill is not None and order.first_fill > time,
            }
        rows.append(row)
    return rows


def describe(rows):
    result = {}
    for group in ("filled", "expired"):
        selected = [r for r in rows if r["group"] == group]
        stats = result[group] = {
            "orders": len(selected), "partial": sum(r["partial"] for r in selected),
            "fills_during_cancel": sum(r["during_cancel"] for r in selected),
        }
        for seconds in HORIZONS:
            values = [r[seconds] for r in selected if r[seconds]["from_limit"] is not None]
            stats[f"{seconds}s"] = {
                "priced": len(values), "unpriced": len(selected) - len(values),
                "first_fill_later": sum(r[seconds]["first_fill_later"] for r in selected),
                "mean_from_limit_bps": fmean(v["from_limit"] for v in values) if values else None,
                "mean_from_placement_mid_bps": fmean(v["from_mid"] for v in values) if values else None,
            }
    return result


def verify(result, prior):
    if result["failure"] or {**total([result]), "trades": result["trades"]} != prior:
        raise ValueError("V10 portfolio totals, counts or individual trades changed")


def session(day, root, capture, prior):
    base = root / "tsla-next"
    rows, states, prints, blocks, source = load_day(
        root, base / "v5-new/clock", base / "v6/aws", root / "tsla-fresh-cryptohft", day)
    reference = prior[day]["regular"]
    if source != reference["inputs"]:
        raise ValueError("changed V10 market inputs")
    bounds = window_bounds(day, "regular")
    used = {s: rows[s] for s in (SYMBOL, BN_SYMBOL)}
    local = capture.receipts(used, bounds[0], 0, "median")
    books = {k: Book.observed(q) for k, q in local.items()}
    quotes = LocalQuotes(books[SYMBOL])
    candidates = [q for q in signals(books, bounds, states[-1].venue) if q.calm]
    if len(candidates) != reference["signals"]["v10"]:
        raise ValueError("changed V10 signal count")

    records = {}
    for delay in DELAYS:
        book = EntryLog(states, prints, blocks, outbound_ms=delay)
        result = run(book, quotes, candidates)
        verify(result, reference["runs"][f"v10_{delay}_base"])
        if len(book.attempts) != result["counts"]["entry_orders"]:
            raise ValueError("missing V10 entry attempt")
        records[str(delay)] = observations(states, book.attempts)
    return records


def study(root, workers=1):
    raw = REGULAR.read_bytes()
    if hashlib.sha256(raw).hexdigest() != REGULAR_SHA256:
        raise ValueError("unexpected V10 regular report")
    prior = json.loads(raw)
    capture = recordings(root)[MEDIAN]
    if capture.audit != prior["recording"]:
        raise ValueError("unexpected V10 timing recording")
    worker = partial(session, root=root, capture=capture, prior=prior["by_day"])
    daily = parallel(worker, TARDIS_CHECK, workers)
    return {
        "mode": "paper_only_post_decision_diagnostic", "symbol": "xyz:TSLA",
        "v10_regular_sha256": REGULAR_SHA256, "original_runs_verified": True,
        "clock": "placement_block_plus_seconds", "max_age_ms": MAX_AGE // US_PER_MS,
        "weighting": "one_per_accepted_entry", "outbound_ms": list(DELAYS),
        "summary": {str(d): describe([r for day in daily.values() for r in day[str(d)]]) for d in DELAYS},
        "by_day": {day: {k: describe(rows) for k, rows in runs.items()} for day, runs in daily.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    report = study(args.root, args.workers)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
