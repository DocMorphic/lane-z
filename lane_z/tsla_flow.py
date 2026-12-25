"""Cross-venue price gaps after a received trade and an updated Hyperliquid quote."""

import numpy as np

from .data import BPS, US_PER_MS
from .replay import ENTRY_LIMIT_BPS, SPREAD_CAP_BPS
from .tsla_cadence import CADENCE_MS
from .tsla_cryptohft import BN_SYMBOL
from .tsla_depth_data import LOTS_PER_UNIT
from .tsla_events import Signals, visible_mid
from .tsla_execution import SYMBOL
from .tsla_value import adjusted_quotes


FLOW_US = 1_000 * US_PER_MS
LOCAL_AGE_US = 500 * US_PER_MS


def received_pressure(times, prints):
    """Signed USD in the trailing venue second among trades already delivered.

    Trade receipts can be out of order. An observation starts at receipt and
    expires at venue time + 1 s. The latest seen trade timestamp never regresses.
    """
    venue = np.fromiter((p.venue for p in prints), dtype=np.int64)
    receipt = np.fromiter((p.receipt for p in prints), dtype=np.int64)
    if np.any(venue > receipt):
        raise ValueError("trade dated after receipt")
    value = np.fromiter((p.side * p.lots * p.price / LOTS_PER_UNIT for p in prints), dtype=float)
    start = np.searchsorted(times, receipt)
    end = np.searchsorted(times, venue + FLOW_US)
    latest = np.zeros(len(times) + 1, dtype=np.int64)
    np.maximum.at(latest, start, venue)
    change = np.zeros_like(latest, dtype=float)
    keep = start < end
    np.add.at(change, start[keep], value[keep])
    np.add.at(change, end[keep], -value[keep])
    return np.cumsum(change[:-1]), np.maximum.accumulate(latest[:-1])


def flow_signals(books, prints, start, stop, execution):
    """One qualifying decision per latest print timestamp, split by local pressure."""
    times = np.arange(start, stop, CADENCE_MS * US_PER_MS)
    target, leader = books[SYMBOL], books[BN_SYMBOL]
    q, valid = target.asof(times, LOCAL_AGE_US)
    mid = visible_mid(target, times)
    spread = BPS * (q["ask"] - q["bid"]) / mid
    flow, latest = received_pressure(times, prints)
    # Adjust the external bid and ask by the preceding minute's mean log premium.
    external, fresh, factor = adjusted_quotes(mid, leader, times)
    eligible = valid & fresh & (spread <= SPREAD_CAP_BPS) & (q["venue"] >= latest)
    eligible &= (abs(flow) >= execution.notional_usd) & (times - latest < FLOW_US)
    # Actual entry touch pays the entry half-spread. Reserve an exit half-spread,
    # both fee/slippage legs and the entire IOC price cushion.
    hurdle = spread / 2 + 2 * (execution.fee_bps + execution.slippage_bps) + ENTRY_LIMIT_BPS
    side = np.zeros(len(times), dtype=np.int8)
    room = np.zeros(len(times))
    for sign, touch, opposite in ((1, "ask", "bid"), (-1, "bid", "ask")):
        gap = sign * BPS * (factor * external[opposite] / q[touch] - 1)
        take = eligible & (gap > hurdle)
        take &= q[touch] * q[touch + "_size"] >= execution.notional_usd
        take &= external[opposite] * external[opposite + "_size"] >= execution.notional_usd
        side[take], room[take] = sign, gap[take] - hurdle[take]
    ids = np.flatnonzero(side)
    if ids.size:
        ids = ids[np.r_[True, np.diff(latest[ids]) > 0]]
    aligned = flow[ids] * side[ids] > 0

    def select(index):
        return Signals(times[index], side[index], side[index] * room[index], np.ones(len(index), dtype=bool),
                       len(times), int(eligible.sum()))

    return {"fade": select(ids[~aligned]), "follow": select(ids[aligned])}
