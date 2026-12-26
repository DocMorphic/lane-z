"""Reproduce the fixed V14 ledgers offline and inspect every 500 ms order after replay."""

import argparse
import json
from bisect import bisect_right
from collections import Counter
from functools import partial
from pathlib import Path

from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_replay import VENUE
from .tsla_v11_replay import _entry, replay
from .tsla_v13 import save
from .tsla_v13_order import TimedBook
from .tsla_v14 import CASES, MODE, session
from .tsla_v14_days import GROUPS
from .tsla_v14_review import review


def liquidity(book, stamp, side, limit, requested):
    """What was visible on the venue clock after accounting for intervening prints?"""
    fill = _entry(book, stamp, side, limit, requested)
    if fill is None:
        return {"status": "unknown"}
    state = book.states[bisect_right(book.states, stamp, key=VENUE) - 1]
    touch = (state.asks if side > 0 else state.bids)[0][0]
    status = "filled" if fill[0] else ("outside_limit" if side * (touch - limit) > 0 else "depleted")
    return {"status": status, "snapshot_us": int(state.venue), "touch": touch, "lots": int(fill[0])}


def inspect(record, states, prints, blocks, phase, stop):
    """The send-time check is retrospective. Only the matching block sets the paper fill."""
    local, signals, _ = phase
    book = TimedBook(states, prints, blocks, outbound_ms=500)
    rule = CASES["base"]
    log = []
    actual = replay(book, local, [(s.decision, s.side) for s in signals], hold_s=rule.hold_s, flat_by=stop,
                    entry_limit_bps=rule.cushion_bps, entry_log=log)
    expected = record["runs"]["base_500"]
    if (actual["trades"] != expected["trades"] or actual["counts"] != expected["counts"]
            or bool(actual["failure"]) == expected["scoreable"]):
        raise ValueError("entry audit changed replay outcomes")
    orders = []
    for decision, side, limit, requested, match, result in log:
        q = local.at(decision)
        send = liquidity(book, decision, side, limit, requested)
        arrival = liquidity(book, match, side, limit, requested)
        if arrival.get("lots") != (None if result is None else result[0]):
            raise ValueError("entry quantity did not reproduce")
        orders.append({"decision": decision, "side": side, "limit": limit, "requested_lots": requested,
                       "local_touch": float(q["ask" if side > 0 else "bid"]), "local_venue_us": int(q["venue"]),
                       "at_send": send, "match": match, "at_match": arrival})
    return record, orders


def transitions(orders):
    counts = Counter((o["at_send"]["status"], o["at_match"]["status"]) for o in orders)
    return {f"{a}_to_{b}": n for (a, b), n in sorted(counts.items())}


def study(root, folder, workers):
    report, ledgers = review(folder)
    capture = recordings(root)[MEDIAN]
    if report["recording"] != capture.audit:
        raise ValueError("delay recording changed")
    result = {}
    for group, dates in GROUPS.items():
        worker = partial(session, root=root, group=group, capture=capture, download=False, postprocess=inspect)
        rows = parallel(worker, dates, workers)
        replayed = {d: r for d, (r, _) in rows.items()}
        if json.loads(json.dumps(replayed, allow_nan=False)) != ledgers[group]:
            raise ValueError(f"{group} offline replay disagrees with the original")
        days = {d: orders for d, (_, orders) in rows.items()}
        counts = transitions([o for orders in days.values() for o in orders])
        result[group] = dict(ledger_sha256=report["groups"][group]["ledger_sha256"],
                             transitions=counts, by_day=days)
        print(group, "reproduced", counts, flush=True)
    return {"mode": MODE, "version": 14, "delay_ms": 500, "groups": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--folder", type=Path, default=REPORTS / "tsla-v14")
    parser.add_argument("--workers", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    save(args.output, study(args.root, args.folder, args.workers))


if __name__ == "__main__":
    main()
