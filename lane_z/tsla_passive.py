"""Post-only TSLA entries with V1's receipt-timed IOC exit policy."""

from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass, replace
from operator import attrgetter

import numpy as np

from .data import BPS, US_PER_HOUR, US_PER_MS
from .replay import ReplayResult
from .tsla_depth_data import LOTS_PER_UNIT
from .tsla_events import EventReplay, Signals
from .tsla_execution import EXIT_RETRY_MS, SYMBOL
from .tsla_robustness import HOLD_MS


MAKER_FEE_BPS = 0.3
_venue = attrgetter("venue")


@dataclass
class RestingOrder:
    decision: int
    side: int
    limit: float
    requested_lots: int
    arrival: int
    cancel_at: int
    status: str = "expired"
    queue_ahead: int | None = None
    at_price_lots: int = 0
    through_lots: int = 0
    first_fill: int | None = None
    last_fill: int | None = None

    @property
    def filled(self):
        return self.at_price_lots + self.through_lots


def _match(order, states, prints, age_us, through_only):
    """Debit prints after arrival. A smaller subsequent quote earns no priority."""
    i = bisect_right(states, order.arrival, key=_venue) - 1
    if i < 0 or order.arrival - states[i].venue > age_us:
        order.status = "unknown_book"
        return
    book = states[i]
    if not book.asks or not book.bids or not 0 < book.bids[0][0] < book.asks[0][0]:
        order.status = "unknown_book"
        return
    own, other = (book.bids, book.asks) if order.side > 0 else (book.asks, book.bids)
    if order.side * (order.limit - other[0][0]) >= 0:
        order.status = "post_only_reject"
        return

    # A missing level inside the observed range has no displayed queue. Beyond
    # that range even a same-price print cannot establish a fill for our order.
    if order.side * (order.limit - own[-1][0]) >= 0:
        order.queue_ahead = dict(own).get(order.limit, 0)
    ahead = order.queue_ahead
    first = bisect_right(prints, order.arrival, key=_venue)
    end = bisect_left(prints, order.cancel_at, lo=first, key=_venue)
    # Process exact-price prints first on ties. A trade through the price
    # cannot retroactively advance us ahead of earlier same-block prints.
    for trade in sorted(prints[first:end], key=lambda t: (t.venue, t.price != order.limit)):
        if trade.side != -order.side:
            continue
        distance = order.side * (order.limit - trade.price)
        if distance < 0:
            continue
        if distance == 0:
            if through_only or ahead is None:
                continue
            used = min(ahead, trade.lots)
            ahead -= used
            filled = min(trade.lots - used, order.requested_lots - order.filled)
            order.at_price_lots += filled
        else:
            # At a worse price only the actual printed volume is evidence
            # for a hypothetical fill, even if the historical book was swept.
            filled = min(trade.lots, order.requested_lots - order.filled)
            order.through_lots += filled
            if ahead is not None:
                ahead = 0
        if filled:
            if order.first_fill is None:
                order.first_fill = int(trade.venue)
            order.last_fill = int(trade.venue)
            order.status = "filled" if order.filled == order.requested_lots else "partial"
            if order.status == "filled":
                break


def passive_replay(day, books, signals, stop, flat_by, execution, states, prints, *, through_only=False):
    """Replay frozen unguarded V1 polls, returning a ReplayResult and order audit.

    Inputs are the same validated, venue-sorted TSLA tapes as EventReplay.
    At the acknowledgment (two one-way delays) request cancellation, effective
    after three delays and confirmed after four. Rejections free the slot at
    the first acknowledgment. The first fill anchors V1's exit timers. All
    additional partials are known by then, since the first check is at +5 s.
    """
    if (execution.delay_ms not in (500, 750) or execution.hold_ms != HOLD_MS
            or execution.lot_size != 1 / LOTS_PER_UNIT):
        raise ValueError("use V1's 500 or 750 ms delay, 30 s hold and TSLA lot size")
    if not states or np.any(np.diff(signals.times) <= 0) or not np.isin(signals.direction, (-1, 1)).all():
        raise ValueError("need a TSLA execution tape and distinct chronological buy or sell signals")
    delay = execution.delay_ms * US_PER_MS
    rest = 2 * delay
    age = execution.max_venue_age_ms * US_PER_MS
    horizon = 2 * delay + rest + (HOLD_MS + EXIT_RETRY_MS) * US_PER_MS
    latest = signals.times + horizon
    quotes, valid = books[SYMBOL].asof(signals.times, age)
    eligible = valid & (signals.times < stop) & (latest <= states[-1].venue)
    eligible &= signals.times // US_PER_HOUR == latest // US_PER_HOUR
    if flat_by is not None:
        eligible &= latest < flat_by

    # Build possible outcomes separately for each received signal. Only the
    # chronological pass below selects attempts or affects position occupancy.
    candidates = []
    for i in np.flatnonzero(eligible):
        side = int(signals.direction[i])
        limit = float(quotes["bid" if side == 1 else "ask"][i])
        requested = int(execution.notional_usd / limit / execution.lot_size)
        if requested * execution.lot_size * limit < execution.min_order_usd:
            continue
        decision = int(signals.times[i])
        order = RestingOrder(decision, side, limit, requested, decision + delay, decision + delay + rest)
        _match(order, states, prints, age, through_only)
        candidates.append(order)

    # EventReplay schedules V1's exact reversal check, deadline and all IOC
    # retries relative to arrival. Align that clock with each first fill and
    # restore the original decision timestamp on the resulting trade.
    anchors = sorted({o.first_fill - delay for o in candidates if o.filled})
    if anchors:
        times = np.array(anchors, dtype=np.int64)
        clock = Signals(times, np.ones(len(times)), np.zeros(len(times)), np.ones(len(times), dtype=bool),
                        len(times), len(times))
        # A late fill can push the sparse exit clock past the original
        # decision cutoff. Preserve the final retry before the tape sentinel.
        exits = EventReplay(day, books, clock, stop + rest, flat_by, execution, states, prints)
    result = ReplayResult([])
    audit = {"through_only": through_only, "maker_fee_bps": MAKER_FEE_BPS, "rest_ms": 2 * execution.delay_ms,
             "post_only_rejects": 0, "unknown_queues": 0, "orders": []}
    available = 0
    for order in candidates:
        if order.decision < available:
            continue
        result.attempts += 1
        audit["orders"].append(asdict(order))
        if order.status == "unknown_book":
            result.unknown_entries += 1
            result.missed_entries += 1
            break  # Neither a miss nor a flat position can be established.
        rejected = order.status == "post_only_reject"
        audit["post_only_rejects"] += int(rejected)
        audit["unknown_queues"] += int(not rejected and order.queue_ahead is None)
        available = (order.arrival if rejected else order.cancel_at) + delay
        if not order.filled:
            result.missed_entries += 1
            continue
        result.partial_entries += int(order.filled < order.requested_lots)
        index = exits.scheduled(order.first_fill - delay)
        trade = exits.close(index, order.side, order.filled, order.limit) if exits.valid[index] else None
        if trade is None:
            result.unresolved_positions += 1
            break
        # The same slippage reserve applies to both legs. Only the entry
        # fee changes, and only on the quantity that actually traded.
        fee_adjustment = trade.entry_usd * (MAKER_FEE_BPS - execution.fee_bps) / BPS
        trade = replace(trade, decision=order.decision, fees_usd=trade.fees_usd + fee_adjustment)
        result.delayed_exits += int(trade.exit_time > exits.arrival[exits.exit_send_index(index, order.side)])
        result.funding_crossings += int(trade.entry_time // US_PER_HOUR != trade.exit_time // US_PER_HOUR)
        result.trades.append(trade)
        available = trade.exit_time + delay
    return result, audit
