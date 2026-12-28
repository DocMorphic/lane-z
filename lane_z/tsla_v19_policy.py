"""One-check quote withdrawals from the frozen per-side V18 value forecasts."""

from math import isfinite

from .tsla_v16_replay import QuotePlan, SIDES
from .tsla_v18_value import Policy, describe


def plan(values, *, allow_pull=True, single=False):
    """Choose one of normal, wider or absent for each side. Pulling is worth zero."""
    if values.shape != (2, 2) or not all(isfinite(x) for x in values.flat):
        raise ValueError("two finite quote values required on each side")
    widen, pull, gains = [], [], []
    for side, (normal, wider) in zip(SIDES, values, strict=True):
        if allow_pull and max(normal, wider) < 0:
            pull.append(side)
            gains.append(-normal)
        elif wider > normal:
            widen.append(side)
            gains.append(wider - normal)
        else:
            gains.append(0.)
    if single:
        # Training changed at most one action, leaving the other at its normal target.
        if gains[0] == gains[1]:
            return QuotePlan()
        side = 1 if gains[0] > gains[1] else -1
        return QuotePlan(pull=(side,)) if side in pull else QuotePlan(widen=(side,))
    return QuotePlan(widen=tuple(widen), pull=tuple(pull))


class WithdrawalPolicy(Policy):
    def __init__(self, model, grid, matrix, *, allow_pull=True, single=False, record=False):
        super().__init__(model, grid, matrix, record=record)
        self.allow_pull = allow_pull
        self.single = single

    def __call__(self, t, bid, ask, inventory, known):
        values = self.predict(describe(self.market[t], t, bid, ask, inventory, known))
        decision = plan(values, allow_pull=self.allow_pull, single=self.single)
        if self.log is not None:
            mask = int(1 in known) + 2 * int(-1 in known)
            self.log[t] = [inventory, mask, *values.ravel().tolist()]
        return decision
