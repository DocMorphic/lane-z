"""Paper exit choices from received quotes and acknowledged positions only."""

from math import log1p

from .data import BPS
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import SIZE
from .tsla_v17_signal import NAMES as MARKET
from .tsla_v24_lots import position
from .tsla_v24_model import Predictor


MAIN, RISK, STOP, LATE = "severity_value_500", "severity_500", "stop_500", "delayed_500"
NAMES = (*MARKET, "invalid_60s", "wide_60s", "log_seconds_to_guard", "position_size",
         "log_oldest_age", "log_newest_age", "mark_bps", "marked_loss_bps",
         "exit_live", "exit_fraction", "exit_distance", "adding_live")


def episode(fills):
    """Keep the original group across partial reductions. Reset on a reversal or reopening."""
    inv = 0
    group = None
    for i, fill in enumerate(fills):
        updated = inv + fill["side"] * fill["lots"]
        if updated and inv * updated <= 0:
            group = f'{fill["time"]}/{i}'
        inv = updated
    if not inv:
        raise ValueError("no open episode")
    return group


def inputs(t, bid, ask, pos, known, market, recent, costs):
    """Estimate a mark from the received best price. No assumption of an actual fill there."""
    side, lots = pos["side"], pos["lots"]
    touch = bid if side == 1 else ask
    value = touch * lots * costs["lot_size"]
    fee = (costs["taker_fee_bps"] + costs["slippage_bps"]) / BPS
    mark = (pos["entry_cash_usd"] + value * (side - fee)) * BPS / pos["notional_usd"]
    mid = (bid + ask) / 2
    price, remaining, _ = known.get(-side, (mid, 0, t))
    # V17's bid row is positive for falling prices, adverse to long inventory.
    x = (*market[0 if side == 1 else 1], *recent, lots / SIZE,
         log1p((t-pos["first_us"])/SECOND), log1p((t-pos["last_us"])/SECOND), mark, max(-mark, 0.),
         -side in known, remaining/lots, side * (price-mid) * BPS / mid, side in known)
    return list(map(float, x)), mark


class Exit:
    """A shadow callback records decisions without altering the existing exit strategy."""

    def __init__(self, market, recent, costs, fitted=None, *, mode=None, record=True, on_fire=None):
        if mode not in (None, MAIN, RISK, STOP, LATE):
            raise ValueError("unknown early exit rule")
        self.market, self.recent, self.costs = market, recent, costs
        self.mode, self.log = mode, {} if record else None
        self.alerts = {}
        self.on_fire = on_fire
        self.predict = None
        if fitted is not None:
            if tuple(fitted["features"]) != NAMES:
                raise ValueError("unexpected exit features")
            self.predict = Predictor(fitted["model"])
            self.threshold = fitted["model"]["threshold"]
        elif mode is not None:
            raise ValueError("early exit requires a fitted model")

    def __call__(self, t, bid, ask, inventory, known, fills):
        pos = position(fills, inventory, t, self.costs)
        group = episode(fills)
        x, mark = inputs(t, bid, ask, pos, known, self.market[t], self.recent[t], self.costs)
        prediction = self.predict(x) if self.predict is not None else None
        alert = fire = False
        if prediction is not None:
            loss, advantage = prediction
            alert = loss >= self.threshold and advantage > 0
            if alert:
                self.alerts.setdefault(group, t)
            if self.mode == MAIN:
                fire = alert
            elif self.mode == RISK:
                fire = loss >= self.threshold
            elif self.mode == STOP:
                fire = -mark >= self.threshold
            elif self.mode == LATE:
                fire = group in self.alerts and t >= self.alerts[group] + 5 * SECOND
        # On an early close the replay skips the entry policy. Still let its
        # absence clock observe any newly acknowledged quotes exactly once.
        if fire and self.on_fire is not None:
            self.on_fire(t, known)
        if self.log is not None:
            self.log[t] = dict(t=t, episode=group, inventory=inventory, confirmed=len(fills),
                               notional_usd=pos["notional_usd"], mark_bps=mark, x=x,
                               prediction=prediction, alert=alert, fire=fire)
        return fire
