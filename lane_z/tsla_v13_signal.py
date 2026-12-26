"""One fixed TSLA pullback signal, calculated only from delivered quotes."""

from dataclasses import dataclass

import numpy as np

from .data import BPS
from .replay import SPREAD_CAP_BPS
from .tsla_events import MAX_AGE
from .tsla_v11_signal import MINUTE


TREND_BP = 30
PULLBACK_BP = 5


@dataclass(frozen=True)
class Setup:
    decision: int
    side: int
    trend_bps: float
    pullback_bps: float
    recovery_bps: float


def setups(book, start, stop):
    """Price at each historical cutoff uses only quotes received by that cutoff.

    All three legs are measured in basis points of the same starting price.
    Signed trend is positive for a buy. Pullback and recovery are magnitudes.
    """
    grid = np.arange(start, stop, MINUTE, dtype=np.int64)
    if len(grid) <= 20:
        return [], {"checks": 0, "fresh": 0, "tight": 0, "trending": 0, "pulled_back": 0}
    q, ok = book.asof(grid, MAX_AGE)
    mid = (q["bid"] + q["ask"]) / 2
    a, b, c, d = mid[:-20], mid[15:-5], mid[19:-1], mid[20:]
    use = ok[:-20] & ok[15:-5] & ok[19:-1] & ok[20:]
    counts = {"checks": len(d), "fresh": int(use.sum())}
    use &= (q["ask"][20:] - q["bid"][20:]) * BPS <= SPREAD_CAP_BPS * d + 1e-8
    counts["tight"] = int(use.sum())
    scale = BPS / np.where(use, a, 1)
    trend = (b - a) * scale
    side = np.sign(trend)
    pullback = side * (b - c) * scale
    recovery = side * (d - c) * scale
    use &= np.abs(trend) >= TREND_BP - 1e-8
    counts["trending"] = int(use.sum())
    use &= (pullback >= PULLBACK_BP - 1e-8) & (2 * pullback <= np.abs(trend) + 1e-8)
    counts["pulled_back"] = int(use.sum())
    use &= 2 * recovery >= pullback - 1e-8
    return [Setup(int(grid[i + 20]), int(side[i]), float(trend[i]), float(pullback[i]), float(recovery[i]))
            for i in np.flatnonzero(use)], counts
