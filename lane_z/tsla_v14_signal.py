"""Look for a persistent gap between the executable sides of two TSLA perpetuals."""

from bisect import bisect_left, insort
from dataclasses import dataclass

import numpy as np

from .data import BPS, Book
from .replay import SPREAD_CAP_BPS
from .tsla_cryptohft import BN_SYMBOL
from .tsla_execution import SYMBOL
from .tsla_v10_replay import LocalQuotes


SECOND = 1_000_000
LOOKBACK, LAG, MIN_PAIRS = 300, 5, 240
GAP_BP, RESET_BP = 8, 2.8
COOLDOWN = 30 * SECOND
MAX_HL_AGE, MAX_REF_AGE = 1_500_000, SECOND


@dataclass(frozen=True)
class Gap:
    decision: int
    side: int
    ratio: float
    hl_mid: float
    ref_mid: float
    gap_bps: float
    previous_bps: float
    pairs: int
    hl_age_us: int
    ref_age_us: int


def normal(ratios, valid):
    """Median over [t-304s, t-5s], including only then-available observations."""
    levels = np.full(len(ratios), np.nan)
    counts = np.zeros(len(ratios), dtype=int)
    ordered = []
    for end in range(len(ratios) - LAG):
        old = end - LOOKBACK
        if old >= 0 and valid[old]:
            ordered.pop(bisect_left(ordered, ratios[old]))
        if valid[end]:
            insort(ordered, ratios[end])
        n = len(ordered)
        counts[end + LAG] = n
        if end >= LOOKBACK - 1 and n >= MIN_PAIRS:
            levels[end + LAG] = (ordered[n // 2] + ordered[(n - 1) // 2]) / 2
    return levels, counts


def _sample(book, grid, age):
    quotes, ok = book.asof(grid, age)
    mid = (quotes["bid"] + quotes["ask"]) / 2
    ok &= (quotes["ask"] - quotes["bid"]) * BPS <= SPREAD_CAP_BPS * mid + 1e-8
    return quotes, mid, ok


def setups(hl, reference, start, stop):
    grid = np.arange(start, stop, SECOND, dtype=np.int64)
    h, hm, hv = _sample(hl, grid, MAX_HL_AGE)
    r, rm, rv = _sample(reference, grid, MAX_REF_AGE)
    valid = hv & rv
    ratio, n = normal(np.divide(rm, hm, out=np.zeros_like(hm), where=valid), valid)
    usable = valid & np.isfinite(ratio)
    with np.errstate(divide="ignore", invalid="ignore"):
        long = (r["bid"] / ratio / h["ask"] - 1) * BPS
        short = (1 - r["ask"] / ratio / h["bid"]) * BPS
    best = np.maximum(long, short)
    wide = usable & (best >= GAP_BP - 1e-8)
    side = np.where(long > short, 1, -1)
    confirmed = wide.copy()
    confirmed[:1] = False
    confirmed[1:] &= (wide[:-1] & (side[1:] == side[:-1]) &
                      (np.diff(h["venue"]) > 0) & (np.diff(r["venue"]) > 0))
    reset = usable & (best < RESET_BP - 1e-8)
    signals = []
    armed = True
    for i in np.flatnonzero(confirmed | reset):
        if reset[i]:
            armed = True
        elif armed and (not signals or grid[i] - signals[-1].decision >= COOLDOWN):
            signals.append(Gap(int(grid[i]), int(side[i]), float(ratio[i]), float(hm[i]), float(rm[i]),
                               float(best[i]), float(best[i - 1]), int(n[i]), int(grid[i] - h["venue"][i]),
                               int(grid[i] - r["venue"][i])))
            armed = False
    counts = dict(checks=len(grid), paired=int(valid.sum()), usable=int(usable.sum()), wide=int(wide.sum()),
                  confirmed=int(confirmed.sum()), signals=len(signals))
    return signals, counts


def observed(rows, capture, warm, phase, *, bybit, extra_us=0):
    """Preserve later archive arrivals. For Bybit, proxy transport starts at publication."""
    selected = {k: rows[k] for k in (SYMBOL, BN_SYMBOL)}
    if bybit:
        proxy = selected[BN_SYMBOL].copy()
        proxy["venue"] = proxy["receive"]
        selected[BN_SYMBOL] = proxy
    local = capture.receipts(selected, warm, phase or 0, "median" if phase is None else "trace")
    ref = local[BN_SYMBOL]
    if bybit:
        ref["venue"] = rows[BN_SYMBOL]["venue"]
    ref["receive"] += extra_us
    return Book.observed(local[SYMBOL]), Book.observed(ref)


def decisions(hl, reference, bounds):
    signals, counts = setups(hl, reference, *bounds[1:3])
    return LocalQuotes(hl), signals, counts
