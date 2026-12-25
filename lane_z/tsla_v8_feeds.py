"""Use archived local receipt delays as exogenous timing scenarios, never price inputs."""

from dataclasses import dataclass

import numpy as np

from .data import US_PER_MS
from .tsla_events import MAX_AGE
from .tsla_v7_windows import WINDOWS, _bounds, _quotes
from .tsla_v7_jitter import SEEDS


@dataclass(frozen=True)
class FeedClock:
    venue: np.ndarray
    receive: np.ndarray
    median_age: int

    @classmethod
    def from_quotes(cls, quotes, start, stop):
        # The same venue timestamp may have arrived in several messages.
        # Wait until we saw the last one before considering that state complete.
        venue, receive = quotes["venue"], quotes["receive"]
        if (len(venue) < 2 or start >= stop or venue[0] > start or venue[-1] < stop
                or np.any(venue > receive) or np.any(np.diff(venue) < 0) or np.any(np.diff(receive) < 0)):
            raise ValueError("local time trace must bracket the window and preserve both clocks")
        last = np.r_[venue[:-1] != venue[1:], True]
        return cls(venue[last] - start, receive[last] - start, int(np.ceil(np.median(receive - venue))))

    def delays(self, phase):
        """Map an offset inside the recorded interval to a conservative receipt delay."""
        idx = np.searchsorted(self.venue, phase, side="left")
        if np.any(phase < self.venue[0]) or np.any(idx == len(self.venue)):
            raise ValueError("unbracketed trace point")
        lo = np.maximum(0, idx - 1)
        gap = self.venue[idx] - self.venue[lo]
        # All local windows last under ten minutes. Use integer microseconds
        # and round arrivals up. Exact samples keep their recorded receipts.
        until = self.venue[idx] - phase
        receipt_gap = self.receive[idx] - self.receive[lo]
        fraction = receipt_gap * until // np.maximum(gap, 1)
        # A burst of delayed messages can have small venue gaps even when the
        # recorder received nothing for several seconds.
        interrupted = (gap > MAX_AGE) | (receipt_gap > MAX_AGE)
        return self.receive[idx] - np.where(interrupted, 0, fraction) - phase


@dataclass(frozen=True)
class Recording:
    length: int
    clocks: dict
    audit: dict

    def receipts(self, rows, warm, seed, method):
        if method not in ("median", "trace") or not 0 <= seed < SEEDS:
            raise ValueError("expected a recorded median or trace and a valid phase")
        offset = seed * self.length // SEEDS
        local = {}
        for symbol, quotes in rows.items():
            feed = self.clocks[symbol]
            venue = quotes["venue"]
            delay = feed.median_age if method == "median" else feed.delays((venue - warm + offset) % self.length)
            changed = quotes.copy()
            changed["receive"] = np.maximum.accumulate(np.maximum(quotes["receive"], venue + delay))
            local[symbol] = changed
        return local


def recordings(root):
    """Reuse the two integrity-checked capture windows and their published digests."""
    result = {}
    for day in WINDOWS:
        warm, _, stop, flat_by, end = _bounds(day)
        rows, hashes, quality = _quotes(root, day, warm, stop, flat_by, end)
        clocks = {k: FeedClock.from_quotes(q, warm, stop) for k, q in rows.items()}
        for name, feed in clocks.items():
            quality[name]["median_age_ms"] = feed.median_age / US_PER_MS
        audit = {"quote_sha256": hashes, "quotes": quality, "cycle_us": stop - warm}
        result[day] = Recording(stop - warm, clocks, audit)
    return result
