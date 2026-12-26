"""Observed exchange clocks for slow IOC orders in the offline TSLA replay."""

from bisect import bisect_left

import numpy as np

from .data import US_PER_MS
from .tsla_v5 import WAIT_MS
from .tsla_v10_order import _integer
from .tsla_v10_replay import VENUE


DELAYS = (500, 1_000, 2_000)
REFRESH_MS = 1_000


def _check_times(tape):
    previous = 0
    for event in tape:
        stamp = event.venue
        if not _integer(stamp) or stamp <= 0 or stamp < previous:
            raise ValueError("expected ordered positive venue times in microseconds")
        previous = stamp


class TimedBook:
    """Supply venue-time matches to the V11 paper replay for both legs.

    A refresh moves the simulated order forward until a new book state and
    its first eligible block. Price limits remain fixed at submission. Only
    bracketed block gaps can be sent to the V11 clock repair routine.
    """

    # 30 s recovery, two (2 s transport + 0.5 s block + 1 s refresh +
    # 0.5 s second block) trips and two 0.5 s acknowledgments.
    exit_buffer_us = 39_000 * US_PER_MS

    def __init__(self, states, prints, blocks, *, outbound_ms, refresh=False, skip_blocks=0):
        if not _integer(outbound_ms) or outbound_ms not in DELAYS:
            raise ValueError(f"expected outbound delay in {DELAYS} ms")
        if not _integer(skip_blocks) or skip_blocks not in (0, 1) or not isinstance(refresh, bool):
            raise ValueError("use zero or one skipped block and a boolean refresh flag")
        clock = np.asarray(blocks)
        if (clock.ndim != 1 or not clock.size or clock.dtype.kind not in "iu" or clock[0] <= 0
                or np.any(clock[1:] <= clock[:-1])):
            raise ValueError("expected a strictly increasing positive block clock")
        if not len(states):
            raise ValueError("empty execution book")
        _check_times(states)
        _check_times(prints)
        self.states, self.prints, self.blocks = states, prints, clock
        self.outbound_ms = int(outbound_ms)
        self.skip_blocks = int(skip_blocks)
        self.refresh = refresh
        self.failed = None
        self.missing_refresh = False

    def _block(self, target, skip):
        index = bisect_left(self.blocks, target) + skip
        if target < self.blocks[0] or index >= len(self.blocks):
            return None
        stamp = int(self.blocks[index])
        if stamp - target > WAIT_MS * US_PER_MS:
            self.failed = (target, skip)
            return None
        return stamp

    def arrival(self, send):
        """Return the matching block in UTC microseconds, or None for unknown."""
        if not _integer(send) or send < 0:
            raise ValueError("expected a nonnegative microsecond timestamp")
        self.failed = None
        self.missing_refresh = False
        first = self._block(int(send) + self.outbound_ms * US_PER_MS, self.skip_blocks)
        if first is None or not self.refresh:
            return first
        index = bisect_left(self.states, first, key=VENUE)
        if index == len(self.states) or self.states[index].venue - first > REFRESH_MS * US_PER_MS:
            self.missing_refresh = True
            return None
        return self._block(int(self.states[index].venue), 0)
