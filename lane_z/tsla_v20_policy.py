"""Re-entry features and inventory-aware quote choices for the TSLA paper replay."""

import numpy as np

from .data import US_PER_HOUR
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import QuotePlan, SIDES
from .tsla_v18_value import MARKET, NAMES as BASE, Policy, describe
from .tsla_v19_policy import plan

CONDITIONS = ("spread_bps", "queue_pressure", "move_1s", "abs_3s", "pressure_5s", "log_volume_5s")
NAMES = (*BASE, "absent_seconds", "both_absent", "adding", "reducing", "absent_adding", "absent_reducing",
         *(f"{role}_{col}" for role in ("absent", "adding", "reducing") for col in CONDITIONS))
INDEX = [MARKET.index(col) for col in CONDITIONS]


class History:
    """State is local to one simulation. Count absence from the first check that observes it."""

    def __init__(self):
        self.last = None
        self.since = {}

    def observe(self, t, known):
        if self.last is not None and t <= self.last:
            raise ValueError("checks must be increasing")
        if self.last is None or t // US_PER_HOUR != self.last // US_PER_HOUR:
            self.since.clear()
        self.last = t
        elapsed = []
        for side in SIDES:
            if side in known:
                self.since.pop(side, None)
                elapsed.append(0.)
            else:
                first = self.since.setdefault(side, t)
                elapsed.append(min(30., (t-first) / SECOND))
        return elapsed


def features(market, t, bid, ask, inventory, known, elapsed):
    base = describe(market, t, bid, ask, inventory, known)
    rows = []
    for side, row, seconds in zip(SIDES, base, elapsed, strict=True):
        missing = side not in known
        adding, reducing = side * inventory > 0, side * inventory < 0
        values = row[INDEX]
        rows.append((*row, seconds, not known, adding, reducing, missing and adding, missing and reducing,
                     *(v if active else 0. for active in (missing, adding, reducing) for v in values)))
    return np.asarray(rows, dtype=float)


def choose(values, inventory, *, protect=True, continuous=False):
    """Protection withdraws the adding side and chooses a price on the other side."""
    guard = protect and inventory != 0
    best = plan(values, allow_pull=not (guard or continuous))
    if not guard:
        return best
    adding = 1 if inventory > 0 else -1
    return QuotePlan(widen=tuple(s for s in best.widen if s != adding), pull=(adding,))


class Reentry(Policy):
    features = NAMES

    def __init__(self, model, grid, matrix, *, protect=True, continuous=False, record=False):
        super().__init__(model, grid, matrix, record=record)
        self.history = History()
        self.protect = protect
        self.continuous = continuous

    def __call__(self, t, bid, ask, inventory, known):
        elapsed = self.history.observe(t, known)
        row = features(self.market[t], t, bid, ask, inventory, known, elapsed)
        values = self.predict(row)
        if self.log is not None:
            mask = int(1 in known) + 2 * int(-1 in known)
            self.log[t] = [inventory, mask, *elapsed, *values.ravel().tolist()]
        return choose(values, inventory, protect=self.protect, continuous=self.continuous)


class ProtectedV19(Policy):
    def __call__(self, t, bid, ask, inventory, known):
        values = self.predict(describe(self.market[t], t, bid, ask, inventory, known))
        return choose(values, inventory)
