"""Measure visible TSLA queues and signal on Binance pressure before its midpoint moves."""

import numpy as np

from .data import US_PER_MS
from .model import delta_bps
from .replay import SPREAD_CAP_BPS
from .tsla_cadence import CADENCE_MS, LEADER_AGE_MS
from .tsla_events import MAX_AGE, Signals
from .tsla_flow import LOCAL_AGE_US
from .tsla_v6_features import _imbalance, _observed, _spread


BINANCE_US = 250 * US_PER_MS
HYPERLIQUID_US = 500 * US_PER_MS
MIN_QUEUES = 1.0


def _window(book, times, width):
    """As-of endpoints and validity of all visible states in the receipt window."""
    # Coalesce simultaneous receipts just as Book.asof does.
    q = book.rows[np.r_[book.clock[1:] != book.clock[:-1], True]]
    begin = np.searchsorted(q["receive"], times - width, side="right") - 1
    end = np.maximum(0, np.searchsorted(q["receive"], times, side="right") - 1)
    available = begin >= 0
    begin = np.maximum(begin, 0)
    valid = q["ask"] > q["bid"]
    for field in ("bid", "ask", "bid_size", "ask_size"):
        valid &= np.isfinite(q[field]) & (q[field] > 0)
    bad = np.r_[0, np.cumsum(~valid)]
    current = (times >= q["receive"][end]) & valid[end] & (times - q["venue"][end] <= MAX_AGE)
    complete = available & current & (times - width - q["venue"][begin] <= MAX_AGE)
    complete &= (bad[end + 1] == bad[begin])
    return q, begin, end, current, complete


def _total(changes, begin, end):
    """Sum per-transition amounts for (window start, poll] in linear memory."""
    prefix = np.r_[0, np.cumsum(changes)]
    return prefix[end] - prefix[begin]


def _binance(book, times):
    q, begin, end, current, valid = _window(book, times, BINANCE_US)
    # A bid improvement adds the new queue. A price drop removes the old
    # queue. At an unchanged price count only the size difference. Mirror for asks.
    bid, ask = q["bid"], q["ask"]
    b, a = q["bid_size"], q["ask_size"]
    bid_flow = np.where(bid[1:] >= bid[:-1], b[1:], 0) - np.where(bid[1:] <= bid[:-1], b[:-1], 0)
    ask_flow = np.where(ask[1:] <= ask[:-1], a[1:], 0) - np.where(ask[1:] >= ask[:-1], a[:-1], 0)
    changed = (bid[1:] != bid[:-1]) | (ask[1:] != ask[:-1]) | (b[1:] != b[:-1]) | (a[1:] != a[:-1])
    revision = np.r_[0, np.cumsum(changed)]
    # Normalize by the mean one-sided quantity in the starting quote and
    # each distinct update. Do not give duplicates extra weight.
    queue = (b + a) / 2
    count = 1 + revision[end] - revision[begin]
    sizes = np.where(changed & np.isfinite(queue[1:]), queue[1:], 0)
    typical = (queue[begin] + _total(sizes, begin, end)) / count
    raw = bid_flow - ask_flow
    pressure = _total(np.where(np.isfinite(raw), raw, 0), begin, end)
    mid = (bid + ask) / 2
    still = _total(~np.isclose(mid[1:], mid[:-1], rtol=0, atol=1e-10), begin, end) == 0
    with np.errstate(divide="ignore", invalid="ignore"):
        imbalance = np.where(current, _imbalance(q[end]), np.nan)
        ofi = np.where(valid, pressure / typical, np.nan)
    move = np.where(valid, delta_bps(mid[end], mid[begin]), np.nan)
    fresh = valid & (times - q["venue"][end] <= LEADER_AGE_MS * US_PER_MS)
    return imbalance, ofi, move, revision[end], still & fresh


def _target(book, times, side):
    q, begin, end, _, valid = _window(book, times, HYPERLIQUID_US)
    move = np.full(len(times), np.nan)
    size_change = np.full(len(times), np.nan)
    steady = np.zeros(len(times), dtype=bool)
    for sign, touch in ((1, "ask"), (-1, "bid")):
        price, size = q[touch], q[touch + "_size"]
        ids = np.flatnonzero(valid & (side == sign))
        left, right = begin[ids], end[ids]
        move[ids] = sign * delta_bps(price[right], price[left])
        same = _total(price[1:] != price[:-1], left, right) == 0
        # The price is constant, so quantity and displayed notional have
        # the same fractional change. A dip and recovery still fails the rule.
        size_change[ids[same]] = size[right[same]] / size[left[same]] - 1
        steady[ids] = same & (_total(size[1:] < size[:-1], left, right) == 0)
    fresh = times - q["venue"][end] <= LOCAL_AGE_US
    with np.errstate(divide="ignore", invalid="ignore"):
        tight = _spread(q[end]) <= SPREAD_CAP_BPS
    return move, size_change, steady & fresh & tight


def flow(books, times, side):
    """Align the past Binance 250 ms and Hyperliquid 500 ms with each proposed order.

    Positive returns are moves in the proposed direction. Size change is a
    fraction at the entry price on either side, with negative values for thinning.
    Missing observations and size comparisons at a changed price are NaN.
    """
    times, side = np.asarray(times), np.asarray(side)
    if times.ndim != 1 or (times.size and times.dtype.kind not in "iu"):
        raise ValueError("use one-dimensional microsecond timestamps")
    times = times.astype(np.int64, copy=False)
    if side.ndim == 0:
        side = np.broadcast_to(side, times.shape)
    if side.shape != times.shape or not np.all((side == 1) | (side == -1)):
        raise ValueError("expected one direction per decision")
    target, leader = _observed(books)
    imbalance, ofi, move, _, _ = _binance(leader, times)
    local_move, size, _ = _target(target, times, side)
    return {
        "binance_imbalance": side * imbalance,
        "binance_flow": side * ofi,
        "binance_move_bps": side * move,
        "hl_move_bps": local_move,
        "hl_size_change": size,
    }


def precursor(books, start, stop):
    """First qualifying 50 ms poll per distinct Binance update, using only receipts.

    Signals.forecast holds signed Binance pressure in queue units, not a return.
    """
    times = np.arange(start, stop, CADENCE_MS * US_PER_MS, dtype=np.int64)
    target, leader = _observed(books)
    imbalance, ofi, _, revision, ready = _binance(leader, times)
    side = np.where(ofi > 0, 1, -1).astype(np.int8)
    _, _, local = _target(target, times, side)
    usable = ready & local
    ids = np.flatnonzero(usable & (ofi * imbalance > 0) & (np.abs(ofi) >= MIN_QUEUES))
    if len(ids):
        ids = ids[np.r_[True, np.diff(revision[ids]) > 0]]
    return Signals(times[ids], side[ids], ofi[ids], np.ones(len(ids), dtype=bool), len(times), int(usable.sum()))
