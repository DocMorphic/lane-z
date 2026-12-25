"""Deterministic order-delay sensitivity for an archived TSLA paper replay."""

from hashlib import blake2b

import numpy as np

from .data import US_PER_HOUR, US_PER_MS, Book
from .model import Features
from .replay import Session
from .tsla_cryptohft import BN_SYMBOL
from .tsla_depth import DepthReplay
from .tsla_events import MAX_AGE, EventReplay
from .tsla_execution import EXIT_RETRY_MS, SYMBOL
from .tsla_robustness import CHECK_MS, HOLD_MS


# Hypothetical one-way stress, not fitted network statistics. The return
# acknowledgment always takes 500 ms after the simulated venue arrival.
DELAY_MS = (500, 625, 750)
DELAY_WEIGHTS = (8, 1, 1)
DELAY_US = np.repeat(DELAY_MS, DELAY_WEIGHTS) * US_PER_MS


def order_delays_us(times, seed):
    """Key each draw by the absolute send time so filtering one order never redraws another."""
    if not isinstance(seed, (int, np.integer)) or seed < 0:
        raise ValueError("use a nonnegative integer latency seed")

    def draw(time):
        tag = f"{seed}:{int(time)}".encode("ascii")
        bucket = int.from_bytes(blake2b(tag, digest_size=8).digest(), "big") % len(DELAY_US)
        return DELAY_US[bucket]

    return np.fromiter((draw(t) for t in times), dtype=np.int64, count=len(times))


class LatencyReplay(EventReplay):
    """Use the V2 order, fill and close logic on a clock that includes all delay paths."""

    def __init__(self, day, books, signals, stop, flat_by, execution, states, prints, *, seed):
        if execution.hold_ms != HOLD_MS or execution.delay_ms != DELAY_MS[0]:
            raise ValueError("latency stress needs the 30 s hold and 500 ms baseline")
        self.seed = seed
        self.leader = books[BN_SYMBOL]
        self.checks = np.arange(CHECK_MS, HOLD_MS + 1, CHECK_MS) * US_PER_MS

        # Apply the same worst-case guard to every seed before drawing any delay.
        horizon = (HOLD_MS + 2 * max(DELAY_MS) + EXIT_RETRY_MS) * US_PER_MS
        latest = signals.times + horizon
        mask = (latest <= states[-1].venue) & (signals.times // US_PER_HOUR == latest // US_PER_HOUR)
        if flat_by is not None:
            mask &= latest < flat_by
        self.selection = mask
        decisions = signals.times[mask]

        # From each decision all possible checks and retry submissions land
        # on this 125 ms lattice. Never round the decision or a receipt clock.
        first = CHECK_MS + min(DELAY_MS)
        last = HOLD_MS + max(DELAY_MS) + EXIT_RETRY_MS
        timers = np.arange(first, last + 1, 125) * US_PER_MS
        grid = np.unique(np.r_[decisions, (decisions[:, None] + timers).ravel(), stop + horizon])
        self.entries = np.searchsorted(grid, decisions)
        observed, valid = books[SYMBOL].asof(grid, MAX_AGE)
        midpoint = np.where(valid, (observed["bid"] + observed["ask"]) / 2, np.nan)
        empty = np.empty((len(grid), 0))
        tape = Session(day, SYMBOL, grid, stop, Features(empty, empty, midpoint, observed),
                       Book.executed(books[SYMBOL].rows))
        DepthReplay.__init__(self, tape, execution, states, prints)

    def arrival_times(self, grid):
        return grid + order_delays_us(grid, self.seed)

    def exit_attempts(self, first_exit):
        grid = self.session.grid
        deadline = grid[first_exit] + self.exit_retry_ms * US_PER_MS
        cursor = first_exit
        while True:
            yield cursor
            if np.isfinite(self.session.features.mid[cursor]):
                # The order was sent, so a retry must wait for its acknowledgment.
                next_send = self.arrival[cursor] + self.delay
            else:
                # A missing local quote suppressed the order. Recheck after
                # one second without using the delay of an unsent order.
                next_send = grid[cursor] + 2 * self.delay
            if next_send > deadline:
                return
            cursor = self.scheduled(next_send)
