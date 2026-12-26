"""Offline diagnostic on already scored V1 entries. Never feed later books into decisions."""

import argparse
import json
from bisect import bisect_right
from functools import partial
from pathlib import Path

from .data import Book
from .replay import ENTRY_LIMIT_BPS, price_limit
from .tsla_cadence import window_bounds
from .tsla_events import MAX_AGE
from .tsla_execution import SYMBOL
from .tsla_v4 import EXEC
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_order import MakerBook
from .tsla_v10_replay import LocalQuotes, VENUE
from .tsla_v11 import DELAYS, frozen
from .tsla_v11_december import DAYS, load_day
from .tsla_v11_replay import _entry
from .tsla_v11_v1 import dates


REFERENCES = {
    "nov30": "bfb6e9eb072a8504faa342faff111c3d94967ae16c340a97d33acf37de523135",
    "dec07": "a5235bbb6848e7057f5c0a92822fb3f69793c0f5dc8a766c9070324f47ab5376",
    "dec14": "3ca2e9a6d271d53e0e3391f8411ef8ac7929fe0a9fa357ff06428b09260c7933",
}


def inspect_fill(trade, local, book, slower=None):
    """Check quantity within the original limit, keeping unknown observations distinct."""
    decision, side, fill = trade["decision"], trade["side"], trade["first_fill"]
    quote = local.at(decision)
    if quote is None or book.arrival(decision) != fill:
        raise ValueError("entry quote or match time changed")
    reference = float(quote["ask" if side > 0 else "bid"])
    limit = price_limit(reference, side, ENTRY_LIMIT_BPS)
    requested = int(EXEC.notional_usd / reference / EXEC.lot_size)
    if _entry(book, fill, side, limit, requested) != (trade["entry_lots"], trade["entry_price"]):
        raise ValueError("entry size or price changed")
    index = bisect_right(book.states, fill, key=VENUE)
    last = int(book.states[index - 1].venue)
    next_time = int(book.states[index].venue) if index < len(book.states) else None
    following = None
    if next_time is not None and next_time - fill <= MAX_AGE:
        following = _entry(book, next_time, side, limit, requested)
    result = {
        "decision": decision, "entry_lots": trade["entry_lots"], "net_usd": trade["net_usd"],
        "book_age_us": fill - last, "book_at_or_before_decision": last <= decision,
        "next_after_us": next_time - fill if next_time is not None else None,
        "next_lots": following[0] if following is not None else None,
    }
    if slower is not None:
        # Keep the faster order fixed. The independent 500 ms portfolio can be
        # busy here or trade other decisions, so it answers a different question.
        late = _entry(slower, slower.arrival(decision), side, limit, requested)
        result["at_500ms_lots"] = late[0] if late is not None else None
    return result


def session(day, root, capture):
    group = next(k for k in REFERENCES if day in dates(k))
    prior = frozen(REPORTS / f"tsla-v11-v1-{group}.json", REFERENCES[group])
    record = prior["by_day"][day]
    rows, states, prints, blocks, audit = load_day(root, day)
    if prior["recording"] != capture.audit or record["inputs"] != audit or record["clock_checks"]:
        raise ValueError("expected the original unmodified archive clocks")
    feed = capture.receipts({SYMBOL: rows[SYMBOL]}, window_bounds(day, "regular")[0], 0, "median")
    local = LocalQuotes(Book.observed(feed[SYMBOL]))
    books = {d: MakerBook(states, prints, blocks, outbound_ms=d) for d in DELAYS}
    result = {}
    for d, book in books.items():
        path = record["runs"][f"original_{d}"]
        if not path["scoreable"]:
            raise ValueError("incomplete V1 path")
        result[str(d)] = [inspect_fill(t, local, book, books[500] if d == 250 else None)
                          for t in path["trades"]]
    return result


def summarize(rows, key):
    """Attribute original P&L to subsets. Do not construct a hindsight portfolio."""
    subsets = {"unknown": [], "gone": [], "smaller": [], "enough": []}
    for r in rows:
        n = r[key]
        label = "unknown" if n is None else "gone" if not n else "smaller" if n < r["entry_lots"] else "enough"
        subsets[label].append(r["net_usd"])
    return {k: {"count": len(v), "original_net_usd": sum(v)} for k, v in subsets.items()}


def totals(daily):
    result = {}
    for group in REFERENCES:
        result[group] = {}
        for speed in ("250", "500"):
            rows = [r for d in dates(group) for r in daily[d][speed]]
            old = [r for r in rows if r["book_at_or_before_decision"]]
            stats = {"fills": len(rows), "book_at_or_before_decision": len(old),
                     "net_from_these_usd": sum(r["net_usd"] for r in old),
                     "next_snapshot": summarize(rows, "next_lots")}
            if speed == "250":
                stats["same_order_at_500ms"] = summarize(rows, "at_500ms_lots")
            result[group][speed] = stats
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    worker = partial(session, root=args.root, capture=recordings(args.root)[MEDIAN])
    daily = parallel(worker, DAYS, args.workers)
    report = {"mode": "paper_only_post_trade_audit", "sha256": REFERENCES, "summary": totals(daily), "by_day": daily}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
