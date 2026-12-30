"""Retrospective changes in venue prices and displayed size after 500 ms paper orders."""

from math import isfinite

import numpy as np

from .data import BPS, US_PER_HOUR, US_PER_MS
from .tsla_events import MAX_AGE
from .tsla_v5 import WAIT_MS
from .tsla_v10_order import _integer
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import GUARD, RESERVE
from .tsla_v22_labels import _clock, _top


HORIZONS = (30, 60, 120)


def _arrivals(grid, blocks):
    """First matching V13 block, inclusive of the wait cap. Zero means unknown."""
    arrival = np.zeros(len(grid), dtype=np.int64)
    if len(blocks):
        if blocks[0] <= 0 or np.any(blocks[1:] <= blocks[:-1]):
            raise ValueError("expected strictly increasing positive block times")
        target = grid + 500 * US_PER_MS
        index = np.searchsorted(blocks, target)
        known = (target >= blocks[0]) & (index < len(blocks))
        arrival[known] = blocks[index[known]]
        arrival[arrival - target > WAIT_MS * US_PER_MS] = 0
    return arrival


def _touch(state):
    bid, ask = _top(state)
    if not isfinite(bid):
        return (np.nan,) * 4
    return bid, ask, state.bids[0][1], state.asks[0][1]


def outcomes(grid, states, blocks, stop):
    """Return unmirrored [row, bid/ask, horizon, price bp/log size ratio] and validity.

    The base is the last venue update at or before actual arrival. Each horizon
    needs that base and its own covered endpoint, independently of other horizons.
    """
    grid = _clock(grid)
    if not _integer(stop) or stop <= 0 or np.any(grid < 0):
        raise ValueError("invalid decision or stop time")
    arrival = _arrivals(grid, _clock(blocks))
    venue = _clock([s.venue for s in states])
    times = arrival[:, None] + np.array((0, *HORIZONS)) * SECOND
    books = np.full((*times.shape, 4), np.nan)
    if len(venue):
        if venue[0] <= 0 or np.any(venue[1:] < venue[:-1]):
            raise ValueError("expected ordered positive venue times")
        guard = np.minimum(stop, (grid // US_PER_HOUR + 1) * US_PER_HOUR) - RESERVE
        eligible = (arrival > 0) & (grid % US_PER_HOUR >= GUARD)
        idx = np.searchsorted(venue, times, side="right") - 1
        covered = (eligible[:, None] & (times < guard[:, None]) & (idx >= 0)
                   & (times <= venue[-1]) & (times - venue[idx] <= MAX_AGE))
        if covered.any():
            # A venue snapshot can serve multiple horizons and decision times.
            unique, inverse = np.unique(idx[covered], return_inverse=True)
            books[covered] = np.asarray([_touch(states[i]) for i in unique])[inverse]

    start, end = books[:, :1], books[:, 1:]
    midpoint = start[:, :, :2].mean(axis=-1, keepdims=True)
    price = (end[:, :, :2] - start[:, :, :2]) * BPS / midpoint
    size = np.log(end[:, :, 2:] / start[:, :, 2:])
    moves = np.stack((price, size), axis=-1).swapaxes(1, 2)
    return moves, np.isfinite(moves).all(axis=(1, 3))
