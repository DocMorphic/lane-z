"""Price forced-exit exposure at the instant a flat V20 paper order would be sent."""

from hashlib import blake2b

import numpy as np

from .data import BPS, US_PER_HOUR
from .replay import SPREAD_CAP_BPS
from .tsla_events import MAX_AGE
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import RESERVE, SIDES, TOLERANCE, QuotePlan, targets, widen_target
from .tsla_v17_signal import NAMES as MARKET
from .tsla_v20_policy import Reentry
from .tsla_v21_model import Predictor


NAMES = (*MARKET, "invalid_60s", "wide_60s", "log_seconds_to_guard",
         "distance_bps", "replacement", "absent_seconds")
MAIN, HIGH, THIN = "exit_value_500", "high_cost_500", "thin_500"


def context(local, start, stop, grid):
    """Count bad receipts over (t-60s,t], using only the session so far."""
    times = np.arange(start, stop, SECOND, dtype=np.int64)
    rows, ok = local.book.asof(times, MAX_AGE)
    wide = ok & ((rows["ask"] - rows["bid"]) * BPS > SPREAD_CAP_BPS * (rows["ask"] + rows["bid"]) / 2 + 1e-8)
    counts = np.vstack(([0, 0], np.cumsum(np.column_stack((~ok, wide)), axis=0)))
    right = (grid - start) // SECOND + 1
    recent = counts[right] - counts[np.maximum(0, right - 60)]
    guard = np.minimum(stop, (grid // US_PER_HOUR + 1) * US_PER_HOUR) - RESERVE
    return dict(zip(grid.tolist(), np.column_stack((recent, np.log1p((guard-grid)/SECOND))), strict=True))


def accept(rule, fitted, forecast, t, side):
    if rule == THIN:
        key = blake2b(f"{t}/{side}".encode(), digest_size=8).digest()
        return int.from_bytes(key, "big") < fitted["keep_rate"] * 2**64
    probability, cost, passive = forecast
    if rule == HIGH:
        return probability * cost <= fitted["cost_q75_bps"]
    if rule == MAIN:
        return passive > probability * cost
    raise ValueError("unknown entry rule")


class Entry(Reentry):
    """Training and shadow scoring leave every V20 decision unchanged when rule is None."""

    def __init__(self, base, grid, matrix, recent, fitted=None, *, rule=None, record=True):
        super().__init__(base, grid, matrix)
        self.recent, self.rule, self.fitted = recent, rule, fitted
        self.proposals = {} if record else None
        self.attempted = self.allowed = 0
        if fitted is not None and tuple(fitted["features"]) != NAMES:
            raise ValueError("unexpected entry features")
        self.forecast = Predictor(fitted["model"]) if fitted is not None else None

    def consider(self, t, side, price, x):
        prediction = self.forecast(x) if self.forecast else None
        keep = self.rule is None or accept(self.rule, self.fitted, prediction, t, side)
        self.attempted += 1
        self.allowed += int(keep)
        if self.proposals is not None:
            self.proposals[t, side] = (price, x, prediction, keep)
        return keep

    def __call__(self, t, bid, ask, inventory, known):
        plan = super().__call__(t, bid, ask, inventory, known)
        if inventory:
            return plan
        mid = (bid + ask) / 2
        desired = targets(bid, ask, 0)
        for side in plan.widen:
            widen_target(desired, mid, side)
        veto = []
        for side, market in zip(SIDES, self.market[t], strict=True):
            price = desired[side]
            if side in plan.pull or (side in known and
                                     abs(known[side][0] - price) * BPS <= TOLERANCE * mid + 1e-8):
                continue
            absent = min(30., (t - self.history.since.get(side, t)) / SECOND)
            x = (*market, *self.recent[t], side * (mid - price) * BPS / mid, side in known, absent)
            if not self.consider(t, side, price, x):
                veto.append(side)
        if not veto:
            return plan
        return QuotePlan(widen=tuple(s for s in plan.widen if s not in veto), pull=plan.pull + tuple(veto))
