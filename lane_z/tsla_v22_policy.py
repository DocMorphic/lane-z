"""Use only forecasts available at send time to seek earlier queue placement."""

from .data import BPS
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import QuotePlan, TOLERANCE
from .tsla_v20_policy import Reentry


MAIN, LATE, REVERSE, ONLY = "early_500", "late_500", "reverse_500", "only_500"


def position(plan, side, only):
    """Override only the favored side. The signal-only control withdraws everything else."""
    if not side:
        return QuotePlan(pull=(1, -1)) if only else plan
    if only:
        return QuotePlan(join=(side,), pull=(-side,))
    return QuotePlan(join=(side,), widen=tuple(s for s in plan.widen if s != side),
                     pull=tuple(s for s in plan.pull if s != side))


class Earlier(Reentry):
    def __init__(self, base, grid, matrix, alerts, mode=MAIN):
        super().__init__(base, grid, matrix)
        if mode not in (MAIN, LATE, REVERSE, ONLY):
            raise ValueError("unknown placement rule")
        self.alerts, self.mode = alerts, mode
        self.requested = {}

    def __call__(self, t, bid, ask, inventory, known):
        plan = super().__call__(t, bid, ask, inventory, known)
        if inventory:
            return plan
        side = self.alerts.get(t - 5 * SECOND if self.mode == LATE else t, 0)
        if self.mode == REVERSE:
            side = -side
        if side:
            price = bid if side > 0 else ask
            # This diagnostic mirrors the simulator's retention tolerance. The simulator
            # alone decides post-only acceptance and priority using the arrival book.
            if side not in known or abs(known[side][0] - price) * BPS > TOLERANCE * (bid + ask) / 2 + 1e-8:
                self.requested[t, side] = price
        return position(plan, side, self.mode == ONLY)
