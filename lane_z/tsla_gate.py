"""Estimate a fill and the after-cost value of a completed regular-session V1 order."""

from dataclasses import dataclass

import numpy as np

from .data import BPS, US_PER_MS
from .model import Ridge
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import MAX_AGE, EventReplay
from .tsla_execution import SYMBOL, Model, fit_fill_probability, pack, unpack


FEATURES = ("forecast_excess_bps", "target_age_ms", "binance_age_ms")
PNL_PENALTY = 1.0


def predictors(books, poll, execution):
    """Only received quotes. Neither venue arrivals nor later prints enter the model."""
    target, valid = books[SYMBOL].asof(poll.times, MAX_AGE)
    leader, fresh = books[BN_SYMBOL].asof(poll.times, MAX_AGE)
    if not (valid & fresh & np.isfinite(poll.forecast)).all():
        raise ValueError("V1 poll lacks a valid quote or forecast")
    spread = 2 * BPS * (target["ask"] - target["bid"]) / (target["ask"] + target["bid"])
    margin = abs(poll.forecast) - spread - 2 * (execution.fee_bps + execution.slippage_bps)
    return np.column_stack((margin, (poll.times - target["venue"]) / US_PER_MS,
                            (poll.times - leader["venue"]) / US_PER_MS))


class AttemptReplay(EventReplay):
    """Observe only orders actually submitted by the one-position reference policy."""

    submissions = None

    def enter(self, index, side):
        requested, lots, price = super().enter(index, side)
        if self.submissions is not None:
            self.submissions.append((int(self.session.grid[index]), bool(lots) if self.valid[index] else None))
        return requested, lots, price

    def trace(self, direction):
        self.submissions = []
        try:
            return self.run(direction), self.submissions
        finally:
            self.submissions = None


@dataclass(frozen=True)
class Sample:
    day: str
    x: np.ndarray
    filled: np.ndarray
    net: np.ndarray


def sample(day, times, matrix, submissions, result):
    """Misses are zero. Missing arrival states and unresolved exits are never zeros."""
    decisions = np.array([ts for ts, _ in submissions], dtype=np.int64)
    positions = np.searchsorted(times, decisions)
    if (len(decisions) != result.attempts or np.any(positions >= len(times))
            or not np.array_equal(times[positions], decisions)):
        raise ValueError("inconsistent submitted order log")
    pnl = {t.decision: t.net_usd for t in result.trades}
    filled = np.array([flag for _, flag in submissions], dtype=float)
    net = np.array([0.0 if flag is False else pnl.get(ts, np.nan) for ts, flag in submissions])
    return Sample(day, matrix[positions], filled, net)


def stack(samples):
    return tuple(np.concatenate([getattr(s, key) for s in samples]) for key in ("x", "filled", "net"))


def fit_gate(samples):
    """Fit once, only on the specified earlier complete V1 sessions."""
    days = [s.day for s in samples]
    if len(days) < 2 or sorted(set(days)) != days:
        raise ValueError("need distinct increasing training sessions")
    matrix, filled, net = stack(samples)
    if not all(np.isfinite(v).all() for v in (matrix, filled, net)):
        raise ValueError("training requires complete labels")
    closed = filled == 1
    if closed.sum() <= len(FEATURES):
        raise ValueError("too few closed trades to estimate conditional net")
    fill = fit_fill_probability(matrix, filled)
    pnl = Ridge.fit([matrix[closed]], [net[closed]], regularization=PNL_PENALTY)
    return {
        "train_dates": days, "features": list(FEATURES), "attempts": len(net), "fills": int(closed.sum()),
        "fill_logit": pack(fill), "closed_pnl": pack(pnl), "pnl_penalty": PNL_PENALTY,
        "base_fill": float(filled.mean()), "base_closed_usd": float(net[closed].mean()),
        "minimum_expected_usd": float(max(0, net.mean())),
    }


def forecasts(gate, day, matrix):
    if day <= max(gate["train_dates"]) or gate["features"] != list(FEATURES):
        raise ValueError("gate must be frozen before evaluation and use matching features")
    model = Model(unpack(gate["fill_logit"]), unpack(gate["closed_pnl"]),
                  gate["base_fill"], gate["base_closed_usd"])
    probability, conditional, expected = model.predict(matrix)
    return probability, conditional, expected, expected > gate["minimum_expected_usd"]


def evaluate(gate, samples):
    """Out-of-sample forecast errors on V1 submissions, including those V4 would reject."""
    x, filled, net = stack(samples)
    p, conditional, expected, passed = forecasts(gate, min(s.day for s in samples), x)
    known = np.isfinite(filled)
    closed = (filled == 1) & np.isfinite(net)
    resolved = np.isfinite(net)

    def loss(error, mask, *, root=False):
        if not mask.any():
            return None
        mse = np.mean(np.square(error[mask]))
        return float(np.sqrt(mse) if root else mse)

    return {
        "attempts": len(net), "known": int(known.sum()), "closed": int(closed.sum()),
        "passed": int(passed.sum()), "fill_brier": loss(p - filled, known),
        "constant_fill_brier": loss(gate["base_fill"] - filled, known),
        "net_if_closed_rmse": loss(conditional - net, closed, root=True),
        "constant_closed_rmse": loss(gate["base_closed_usd"] - net, closed, root=True),
        "expected_net_rmse": loss(expected - net, resolved, root=True),
        "constant_expected_rmse": loss(gate["base_fill"] * gate["base_closed_usd"] - net, resolved, root=True),
    }
