"""Reprice fixed V1 decisions without claiming a portfolio of overlapping orders."""

from collections import Counter

import numpy as np

from .data import BPS, US_PER_MS
from .replay import ENTRY_LIMIT_BPS, price_limit
from .tsla_blocks import SweepReplay
from .tsla_events import MAX_AGE
from .tsla_execution import SYMBOL
from .tsla_v7_flow import flow


DELAYS = SweepReplay.transport_ms


def starts(orders, states, books):
    """Distinguish the quote received at decision time from the venue state then.

    The latter is retrospective diagnostic information. It never sets an order
    direction, limit, eligibility or size.
    """
    times = np.asarray([t for t, _ in orders], dtype=np.int64)
    sides = np.asarray([s for _, s in orders], dtype=np.int8)
    if np.any(np.diff(times) <= 0):
        raise ValueError("orders must have distinct increasing decision times")
    quotes, valid = books[SYMBOL].asof(times, MAX_AGE)
    if not valid.all():
        raise ValueError("missing decision-time quote")
    book_times = np.fromiter((s.venue for s in states), dtype=np.int64)
    positions = np.searchsorted(book_times, times, side="right") - 1
    signals = flow(books, times, sides)
    result = []
    for i, (decision, side) in enumerate(orders):
        ref = quotes["ask" if side > 0 else "bid"][i]
        j = positions[i]
        drift = outside = None
        if j >= 0 and decision - book_times[j] <= MAX_AGE and states[j].bids and states[j].asks:
            price = (states[j].asks if side > 0 else states[j].bids)[0][0]
            drift = float(side * BPS * (price / ref - 1))
            outside = bool(side * (price - price_limit(ref, side, ENTRY_LIMIT_BPS)) > 0)
        result.append({
            "decision": decision, "side": side,
            "quote_age_ms": float((decision - quotes["venue"][i]) / US_PER_MS),
            "venue_move_at_send_bps": drift, "already_outside_limit": outside,
            "received": {k: float(v[i]) if np.isfinite(v[i]) else None for k, v in signals.items()},
            "delays": {},
        })
    return result


def reprice(sim, rows):
    """Replay each entry alone. Ignore the busy state only in this diagnostic."""
    col = str(sim.execution.delay_ms)
    index = {int(sim.session.grid[i]): i for i in sim.entries}
    for row in rows:
        decision, side = row["decision"], row["side"]
        key = "ask" if side > 0 else "bid"
        if decision not in index:
            row["delays"][col] = {"outcome": "ineligible"}
            continue
        i = index[decision]
        if not sim.valid[i]:
            row["delays"][col] = {"outcome": "unknown"}
            continue
        reference, touch = sim.observed[key][i], sim.quotes[key][i]
        requested, lots, _ = sim.enter(i, side)
        if lots:
            outcome = "filled" if lots == requested else "partial"
        elif side * (touch - sim.entry_limit(i, side, reference)) > 0:
            outcome = "outside_limit"
        else:
            outcome = "no_size"
        row["delays"][col] = {
            "outcome": outcome, "wait_ms": float(sim.wait_ms[i]),
            "touch_move_bps": float(side * BPS * (touch / reference - 1)),
            "filled_lots": int(lots),
        }


def median(values):
    known = [v for v in values if v is not None]
    return float(np.median(known)) if known else None


def fill(row, delay):
    return row["delays"][str(delay)]["outcome"] in ("filled", "partial")


def describe(rows):
    observed = [r for r in rows if r["already_outside_limit"] is not None]
    result = {
        "attempts": len(rows), "known_at_send": len(observed),
        "already_outside_limit": sum(r["already_outside_limit"] for r in observed),
        "median_quote_age_ms": median(r["quote_age_ms"] for r in rows),
        "median_move_at_send_bps": median(r["venue_move_at_send_bps"] for r in observed),
        "by_delay": {},
    }
    for delay in DELAYS:
        cases = [r["delays"][str(delay)] for r in rows]
        comparable = [r for r in rows if all(
            r["delays"][str(k)]["outcome"] not in ("ineligible", "unknown") for k in (delay, 50)
        )]
        result["by_delay"][str(delay)] = {
            "outcomes": dict(Counter(c["outcome"] for c in cases)),
            "fills": sum(fill(r, delay) for r in rows),
            "comparable_to_50": len(comparable),
            "retained_from_50": sum(fill(r, 50) and fill(r, delay) for r in comparable),
            "lost_from_50": sum(fill(r, 50) and not fill(r, delay) for r in comparable),
            "new_vs_50": sum(not fill(r, 50) and fill(r, delay) for r in comparable),
            "median_match_ms": median(delay + c["wait_ms"] for c in cases if "wait_ms" in c),
            "median_touch_move_bps": median(c.get("touch_move_bps") for c in cases),
        }
    # The signal side determines which quote is relevant. Depletion alone
    # cannot identify the participant or distinguish cancellations from trades.
    groups = {}
    for r in rows:
        signals = r["received"]
        change, move = signals["hl_size_change"], signals["hl_move_bps"]
        if change is not None:
            group = "thinner" if change < 0 else "steady_or_larger"
        else:
            group = "unknown" if move is None else "price_changed"
        groups.setdefault(group, []).append(r)
    result["by_visible_entry_side"] = {
        k: {"orders": len(v), "already_outside": sum(r["already_outside_limit"] is True for r in v),
            "fills_50": sum(fill(r, 50) for r in v), "fills_500": sum(fill(r, 500) for r in v)}
        for k, v in groups.items()
    }
    return result
