"""Incremental, exchange-time matching for persistent TSLA paper quotes."""

from bisect import bisect_right
from dataclasses import dataclass
from operator import attrgetter

from .tsla_events import MAX_AGE
from .tsla_touch import _check_price
from .tsla_v10_order import _integer


_VENUE = attrgetter("venue")


class UnknownBook(ValueError):
    """The venue tape cannot establish whether a post-only quote was accepted."""


@dataclass(slots=True)
class Quote:
    side: int
    price: float
    remaining: int
    ahead: int | None
    placed: int


def post(states, at, side, price, lots):
    """Join the back of the displayed queue at arrival. None denotes a crossing order."""
    if (not _integer(at) or not _integer(side) or side not in (-1, 1)
            or not _integer(lots) or lots <= 0):
        raise ValueError("expected an arrival timestamp, side ±1 and positive whole lots")
    _check_price(price)
    index = bisect_right(states, at, key=_VENUE) - 1
    if index < 0 or at > states[-1].venue or at - states[index].venue > MAX_AGE:
        raise UnknownBook("uncovered or stale placement")
    book = states[index]
    if not book.bids or not book.asks or not 0 < book.bids[0][0] < book.asks[0][0]:
        raise UnknownBook("missing or crossed placement book")
    for levels, sign in ((book.bids, -1), (book.asks, 1)):
        previous = -float("inf")
        for px, size in levels:
            if (not 0 < px < float("inf") or sign * px <= previous
                    or not _integer(size) or size <= 0):
                raise UnknownBook("invalid placement depth")
            previous = sign * px
    own, other = (book.bids, book.asks) if side > 0 else (book.asks, book.bids)
    if side * (price - other[0][0]) >= 0:
        return None
    # Outside the tape's visible range we cannot establish exact-price priority.
    ahead = dict(own).get(price, 0) if side * (price - own[-1][0]) >= 0 else None
    return Quote(int(side), float(price), int(lots), None if ahead is None else int(ahead), int(at))


def consume(order, prints, after, through, *, through_only=False):
    """Mutate a live quote with opposing prints in (after, through], grouped by block.

    Callers supply disjoint intervals and choose the last eligible cancellation
    timestamp. Retain the queue across calls, ignoring any unobserved cancellations.
    """
    if not _integer(after) or not _integer(through) or not isinstance(through_only, bool):
        raise ValueError("expected microsecond timestamps and a boolean trade-through flag")
    after = max(after, order.placed)
    if not order.remaining or after >= through:
        return []
    lo = bisect_right(prints, after, key=_VENUE)
    hi = bisect_right(prints, through, lo=lo, key=_VENUE)
    fills = []
    # Exact prints in a block are charged before any same-block sweep can
    # clear the visible queue. Only the volume actually printed may fill us.
    for trade in sorted(prints[lo:hi], key=lambda t: (t.venue, t.price != order.price)):
        if trade.side != -order.side:
            continue
        distance = order.side * (order.price - trade.price)
        if distance < 0:
            continue
        available = int(trade.lots)
        if distance == 0:
            if through_only or order.ahead is None:
                continue
            used = min(order.ahead, available)
            order.ahead -= used
            available -= used
        elif order.ahead is not None:
            order.ahead = 0
        if not available:
            continue
        filled = min(order.remaining, available)
        order.remaining -= filled
        stamp = int(trade.venue)
        if fills and fills[-1][0] == stamp:
            filled += fills.pop()[1]
        fills.append((stamp, filled))
        if not order.remaining:
            break
    return fills
