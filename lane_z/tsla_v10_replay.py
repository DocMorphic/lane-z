"""One passive TSLA position at a time, with delayed cancels and IOC recovery."""

from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from operator import attrgetter

import numpy as np

from .data import BPS, US_PER_HOUR, US_PER_MS
from .replay import EXIT_LIMIT_BPS, price_limit
from .tsla_cryptohft import BN_SYMBOL
from .tsla_depth import sweep_depth
from .tsla_events import MAX_AGE
from .tsla_execution import SYMBOL
from .tsla_passive import MAKER_FEE_BPS
from .tsla_v4 import EXEC
from .tsla_v9_exit import RECOVERY_MS
from .tsla_v10_order import ACK_MS


POLL = 250 * US_PER_MS
ACK = ACK_MS * US_PER_MS
ENTRY_REST_MS = 500
EXIT_REST_MS = 2_000
# Two post/cancel cycles plus a 30 s recovery and last IOC with acknowledgment.
RESERVE = 40_000 * US_PER_MS
VENUE = attrgetter("venue")


@dataclass(frozen=True)
class Quote:
    time: int
    side: int
    price: float
    lots: int
    calm: bool


def signals(books, bounds, last):
    """Vectorized polls. Only the most recent complete local quote may drive a decision."""
    _, start, stop, flat = bounds
    grid = np.arange(start, stop, POLL, dtype=np.int64)
    target = books[SYMBOL]
    q, keep = target.asof(grid, 750_000)
    keep &= q["receive"] > grid - POLL
    keep &= (grid % US_PER_HOUR >= 30_000_000) & (grid % US_PER_HOUR < US_PER_HOUR - RESERVE)
    keep &= grid + RESERVE <= last
    if flat is not None:
        keep &= grid + RESERVE < flat
    bid, ask = q["bid"], q["ask"]
    keep &= (bid >= 100) & (ask < 1_000)
    keep &= (np.round(bid, 2) == bid) & (np.round(ask, 2) == ask)
    buy = q["bid_size"] > q["ask_size"]
    # Compare integer lots so the inclusive 60% boundary survives float rounding.
    bid_lots, ask_lots = (np.rint(q[k] / EXEC.lot_size) for k in ("bid_size", "ask_size"))
    keep &= 2 * np.maximum(bid_lots, ask_lots) >= 3 * np.minimum(bid_lots, ask_lots)
    limit = np.round(np.where(buy, bid + 0.01, ask - 0.01), 2)
    distance = np.where(buy, ask - limit, limit - bid)
    keep &= (ask - bid) * BPS <= 5 * (bid + ask) / 2 + 1e-8
    keep &= distance * BPS >= 2 * limit - 1e-8
    i = np.flatnonzero(keep)
    calm = np.zeros(len(i), dtype=bool)
    if BN_SYMBOL in books:
        prices = []
        calm[:] = True
        for offset in (0, 1_000_000):
            bn, ok = books[BN_SYMBOL].asof(grid[i] - offset, 500_000)
            prices.append((bn["bid"] + bn["ask"]) / 2)
            calm &= ok
        calm &= np.abs(prices[0] - prices[1]) * BPS <= prices[1] + 1e-8
    return [Quote(int(grid[j]), 1 if buy[j] else -1, float(limit[j]),
                  int(EXEC.notional_usd / limit[j] / EXEC.lot_size), bool(flag))
            for j, flag in zip(i, calm, strict=True)]


class LocalQuotes:
    """Wake a suppressed exit on a new usable receipt. Coalesce tied deliveries."""

    def __init__(self, book):
        self.book = book
        times = np.unique(book.clock)
        _, valid = book.asof(times, MAX_AGE)
        self.fresh = times[valid]

    def at(self, time, age=MAX_AGE):
        q, ok = self.book.asof(np.array([time]), age)
        return q[0] if ok[0] else None

    def next(self, time):
        i = bisect_right(self.fresh, time)
        return int(self.fresh[i]) if i < len(self.fresh) else None


def aggressive(book, local, start, side, lots, counts):
    """Return final fill time and dollar turnover. An unknown outcome stops the replay."""
    send, value = start, 0.0
    debits, last_consumed = {}, None
    while send is not None and send <= start + RECOVERY_MS * US_PER_MS:
        quote = local.at(send)
        if quote is None:
            counts["stale_waits"] += 1
            send = local.next(send)
            continue
        reference = quote["ask" if side > 0 else "bid"]
        limit = price_limit(reference, side, EXIT_LIMIT_BPS)
        counts["ioc_orders"] += 1
        match = book.arrival(send)
        if match is None or match > book.states[-1].venue:
            return None
        index = bisect_right(book.states, match, key=VENUE) - 1
        if index < 0:
            return None
        state = book.states[index]
        if (match - state.venue > MAX_AGE or not state.bids or not state.asks
                or not 0 < state.bids[0][0] < state.asks[0][0]):
            return None
        if state.venue == last_consumed:
            send = match + ACK
            continue
        lo = bisect_right(book.prints, state.venue, key=VENUE)
        hi = bisect_right(book.prints, match, lo=lo, key=VENUE)
        filled, px = sweep_depth(state, book.prints[lo:hi], side, limit, lots, debits)
        if filled:
            last_consumed = state.venue
        lots -= filled
        value += filled * EXEC.lot_size * px
        if not lots:
            return match, value
        send = match + ACK
    return None


def count_order(order, leg, counts):
    counts[leg + "_orders"] += 1
    counts[leg + "_" + order.status] += 1
    if order.status in ("unknown_book", "post_only_reject"):
        return
    counts["cancels"] += 1
    counts[leg + "_unknown_queue"] += int(order.queue_ahead is None)
    counts[leg + "_through_lots"] += order.through_lots
    counts[leg + "_at_price_lots"] += order.at_price_lots
    rest = ENTRY_REST_MS if leg == "entry" else EXIT_REST_MS
    if order.filled and order.last_fill >= order.arrival + ACK + rest * US_PER_MS:
        counts[leg + "_fills_during_cancel"] += 1


def close(book, local, entry, counts, passive):
    ready = entry.cancel_at + ACK
    side = -entry.side
    quote = local.at(ready, 750_000) if passive else None
    maker_lots, maker_usd, taker_usd = 0, 0.0, 0.0
    leave = None
    if quote is not None:
        px = float(quote["bid" if side > 0 else "ask"])
        order = book.post(ready, side, px, entry.filled, rest_ms=EXIT_REST_MS)
        count_order(order, "exit", counts)
        if order.status == "unknown_book":
            return None
        maker_lots = order.filled
        maker_usd = maker_lots * EXEC.lot_size * px
        ready = order.cancel_at + ACK
        leave = order.last_fill
    rest = entry.filled - maker_lots
    if rest:
        completed = aggressive(book, local, ready, side, rest, counts)
        if completed is None:
            return None
        leave, taker_usd = completed
        ready = leave + ACK
    entry_usd = entry.limit * entry.filled * EXEC.lot_size
    gross = entry.side * (maker_usd + taker_usd - entry_usd)
    fees = ((entry_usd + maker_usd) * MAKER_FEE_BPS + taker_usd * EXEC.fee_bps) / BPS
    reserve = (entry_usd + maker_usd + taker_usd) * EXEC.slippage_bps / BPS
    return ready, {
        "decision": entry.decision, "side": entry.side, "first_fill": entry.first_fill,
        "exit_time": leave, "entry_price": entry.limit, "entry_lots": entry.filled,
        "passive_exit_lots": maker_lots, "entry_usd": entry_usd, "maker_exit_usd": maker_usd,
        "taker_exit_usd": taker_usd, "gross_usd": gross, "fees_usd": fees,
        "slippage_usd": reserve, "net_usd": gross - fees - reserve,
    }


def run(book, local, candidates, *, passive=True):
    """No entry is submitted until the last cancellation or close has been acknowledged."""
    counts, trades, free = Counter(), [], 0
    failure = None
    for q in candidates:
        if q.time < free:
            continue
        entry = book.post(q.time, q.side, q.price, q.lots, rest_ms=ENTRY_REST_MS)
        count_order(entry, "entry", counts)
        if entry.status == "unknown_book":
            failure = "unknown_entry"
            break
        free = entry.cancel_at + ACK
        if not entry.filled:
            continue
        result = close(book, local, entry, counts, passive)
        if result is None:
            failure = "unresolved_position"
            break
        free, trade = result
        if q.time // US_PER_HOUR != trade["exit_time"] // US_PER_HOUR:
            failure = "funding_crossing"
            break
        trades.append(trade)
    return {"failure": failure, "counts": dict(counts), "trades": trades}
