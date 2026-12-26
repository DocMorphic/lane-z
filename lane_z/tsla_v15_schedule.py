"""Plan five-minute TSLA quoting windows using only the four early sessions."""

import numpy as np

from .data import BPS, Book
from .tsla_events import MAX_AGE
from .tsla_passive import MAKER_FEE_BPS
from .tsla_v4 import EXEC
from .tsla_v5_data import EARLY


SECOND = 1_000_000
SLOT_SECONDS = 300
SLOT_US = SLOT_SECONDS * SECOND
SLOTS = 76
SELECTED = SLOTS // 4
COST_BPS = 2 * (MAKER_FEE_BPS + EXEC.slippage_bps)


def profile(hl: Book, start_us: int, stop_us: int):
    """Sample received quotes from 09:35 inclusive to 15:55 exclusive in New York."""
    if start_us % SECOND or stop_us - start_us != SLOTS * SLOT_US:
        raise ValueError("expected a full 380-minute window on a whole second")
    if (not np.array_equal(hl.clock, hl.rows["receive"]) or np.any(np.diff(hl.clock) < 0)
            or np.any(hl.rows["venue"] > hl.clock)):
        raise ValueError("expected locally observed quotes in receipt order")
    grid = np.arange(start_us, stop_us, SECOND, dtype=np.int64)
    q, valid = hl.asof(grid, MAX_AGE)
    bid, ask = q["bid"][valid], q["ask"][valid]
    spreads = (ask - bid) * BPS / ((ask + bid) / 2)
    wide = np.zeros(len(grid), dtype=bool)
    wide[valid] = spreads > COST_BPS + 1e-8
    counts = valid.reshape(SLOTS, SLOT_SECONDS).sum(axis=1)
    hits = wide.reshape(SLOTS, SLOT_SECONDS).sum(axis=1)
    return {
        "checks": len(grid), "valid": int(counts.sum()), "wide": int(hits.sum()),
        "median_spread_bps": float(np.median(spreads)) if len(spreads) else None,
        "slots": [{"valid": int(v), "wide": int(w)} for v, w in zip(counts, hits, strict=True)],
    }


def _slots(day):
    slots = day["slots"]
    if len(slots) != SLOTS or any(not 0 <= s["wide"] <= s["valid"] <= SLOT_SECONDS for s in slots):
        raise ValueError("invalid five-minute counts")
    return slots


def schedule(training: dict):
    """Rank by wide seconds per scheduled second. Missing seconds earn no credit."""
    if set(training) != set(EARLY):
        raise ValueError("expected only the four early TSLA sessions")
    days = [_slots(training[d]) for d in EARLY]
    # Every slot has the same denominator. Sort absolute counts to avoid rounding ties.
    hits = [sum(day[i]["wide"] for day in days) for i in range(SLOTS)]
    ranked = sorted(range(SLOTS), key=lambda i: (-hits[i], i))
    return sorted(ranked[:SELECTED])


def assessment(profile, selected):
    """Compare preselected slots with the remaining scheduled seconds of one session."""
    slots = _slots(profile)
    chosen = set(selected)
    if len(selected) != SELECTED or len(chosen) != SELECTED or not chosen <= set(range(SLOTS)):
        raise ValueError("expected 19 different five-minute slots within the session")

    def counts(indices):
        checks = len(indices) * SLOT_SECONDS
        valid = sum(slots[i]["valid"] for i in indices)
        wide = sum(slots[i]["wide"] for i in indices)
        return {"checks": checks, "valid": valid, "wide": wide, "rate": wide / checks}

    return {"inside": counts(chosen), "outside": counts(set(range(SLOTS)) - chosen)}
