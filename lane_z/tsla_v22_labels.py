"""Retrospective venue books for 500 ms TSLA orders. Never feed these into quote decisions."""

from math import isfinite

import numpy as np

from .data import US_PER_HOUR, US_PER_MS
from .tsla_events import MAX_AGE
from .tsla_v5 import WAIT_MS
from .tsla_v10_order import _integer
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import GUARD, RESERVE


def _clock(values):
    clock = np.asarray(values)
    if clock.ndim != 1 or (clock.size and clock.dtype.kind not in "iu"):
        raise ValueError("expected integer microsecond timestamps")
    return clock.astype(np.int64, copy=False)


def _top(state):
    if state.bids and state.asks:
        (bid, bid_size), (ask, ask_size) = state.bids[0], state.asks[0]
        if (0 < bid < ask and isfinite(ask) and _integer(bid_size) and bid_size > 0
                and _integer(ask_size) and ask_size > 0):
            return bid, ask
    return np.nan, np.nan


def outcomes(grid, states, blocks, stop):
    """Return V13 arrival (0 if unknown), prices[row, endpoint, side] and pair validity.

    Endpoint 0 is arrival and 1 is exactly five seconds later. Side order is bid, ask.
    Look up each endpoint independently on the venue clock, leaving missing pairs NaN.
    """
    grid, blocks = _clock(grid), _clock(blocks)
    venue = _clock([s.venue for s in states])
    if not _integer(stop) or stop <= 0 or np.any(grid < 0):
        raise ValueError("invalid decision or stop time")
    if len(blocks) and (blocks[0] <= 0 or np.any(blocks[1:] <= blocks[:-1])):
        raise ValueError("expected strictly increasing positive block times")
    if len(venue) and (venue[0] <= 0 or np.any(venue[1:] < venue[:-1])):
        raise ValueError("expected ordered positive venue times")

    arrival = np.zeros(len(grid), dtype=np.int64)
    prices = np.full((len(grid), 2, 2), np.nan)
    if len(blocks):
        target = grid + 500 * US_PER_MS
        # Same inclusive wait cap and clock coverage as TimedBook.arrival, without refresh.
        index = np.searchsorted(blocks, target)
        known = (target >= blocks[0]) & (index < len(blocks))
        arrival[known] = blocks[index[known]]
        arrival[arrival - target > WAIT_MS * US_PER_MS] = 0

    if len(venue):
        times = arrival[:, None] + np.array([0, 5 * SECOND])
        guard = np.minimum(stop, (grid // US_PER_HOUR + 1) * US_PER_HOUR) - RESERVE
        eligible = (arrival > 0) & (grid % US_PER_HOUR >= GUARD)
        # Last update at a tied venue timestamp wins. Never extrapolate past tape end.
        idx = np.searchsorted(venue, times, side="right") - 1
        covered = (eligible[:, None] & (times < guard[:, None]) & (idx >= 0)
                   & (times <= venue[-1]) & (times - venue[idx] <= MAX_AGE))
        if covered.any():
            prices[covered] = [_top(states[i]) for i in idx[covered]]
    return arrival, prices, np.isfinite(prices).all(axis=(1, 2))
