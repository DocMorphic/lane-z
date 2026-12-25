"""Execution-only sensitivities for sampled TSLA depth in paper replay."""

from copy import copy

import numpy as np

from .data import US_PER_MS
from .tsla_depth import DepthReplay


LIQUIDITY_AGE_MS = 250
EVENT_PRIORITY_MS = 250


def stale_liquidity_stress(sim: DepthReplay, max_age_ms=LIQUIDITY_AGE_MS):
    """Assume displayed orders expire when their snapshot exceeds the age limit.

    Both entries and exit retries test venue age at arrival. An expired
    snapshot models zero available lots. Missing coverage remains unknown
    under the original validity mask and still disqualifies a period.
    """
    if not 0 <= max_age_ms <= sim.execution.max_venue_age_ms:
        raise ValueError("liquidity age must lie inside the replay coverage limit")
    stressed = copy(sim)
    stressed.max_liquidity_age_ms = max_age_ms
    return stressed


def event_priority_stress(sim: DepthReplay, horizon_ms=EVENT_PRIORITY_MS):
    """Give competing prints at the first public TSLA event priority.

    The tape lacks block IDs. Use the first depth or trade timestamp at
    or after arrival as an ordering stress, bounded strictly before the
    order acknowledgment. All prints at that timestamp go first. If the
    event exceeds the horizon, keep the usual arrival-time print cutoff.
    No later book can supply liquidity or affect an order's signal or limit.
    """
    if not 0 <= horizon_ms < sim.execution.delay_ms:
        raise ValueError("event priority horizon must end before acknowledgment")
    stressed = copy(sim)
    if not sim.trades:
        return stressed
    depth = np.fromiter((s.venue for s in sim.states), dtype=np.int64, count=len(sim.states))
    prints = np.fromiter((t.venue for t in sim.trades), dtype=np.int64, count=len(sim.trades))
    events = np.union1d(depth, prints)
    index = np.searchsorted(events, sim.arrival, side="left")
    # Out-of-tape arrivals retain their original invalid mask.
    next_event = events[np.minimum(index, len(events) - 1)]
    cutoff = np.minimum(next_event, sim.arrival + horizon_ms * US_PER_MS)
    stressed.print_end = np.searchsorted(prints, cutoff, side="right")
    return stressed
