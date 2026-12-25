"""Estimate a fill and the net USDC remaining at the observed block, conditional on filling."""

from dataclasses import dataclass

import numpy as np

from .tsla_blocks import BlockReplay
from .tsla_execution import Model, fit, labels, pack, unpack
from .tsla_v6_features import FEATURES, features


@dataclass(frozen=True)
class Examples:
    day: str
    matrix: np.ndarray
    filled: np.ndarray
    net: np.ndarray

    def coverage(self):
        hit = self.filled == 1
        closed = hit & np.isfinite(self.net)
        return {
            "examples": len(self.filled), "unknown_arrivals": int(np.isnan(self.filled).sum()),
            "misses": int((self.filled == 0).sum()), "unresolved_fills": int((hit & ~closed).sum()),
            "closed": int(closed.sum()),
        }


class DecisionReplay(BlockReplay):
    """The V1 exit checks the leader only at 5 s, then closes at 30 s if still open."""

    def _grid(self, decisions, target, sentinel):
        # Exclude unused intermediate timers from the dense training probe grid.
        self.checks = self.checks[[0, -1]]
        return super()._grid(decisions, target, sentinel)


def examples(sim, books, signals):
    """Price independent hypothetical orders. These can overlap and are never added as P&L."""
    indices = sim.entries
    eligible = sim.session.can_signal[indices]
    indices = indices[eligible]
    side = signals.direction[sim.selection][eligible]
    times = sim.session.grid[indices]
    matrix = features(books, times, side)
    direction = np.zeros(len(sim.session.grid), dtype=np.int8)
    direction[indices] = side
    filled, net = labels(sim, indices, direction)
    return Examples(sim.session.day, matrix, filled, net)


def stack(samples):
    if not samples or [s.day for s in samples] != sorted({s.day for s in samples}):
        raise ValueError("use distinct increasing sessions")
    for s in samples:
        if (s.matrix.shape != (len(s.filled), len(FEATURES)) or s.net.shape != s.filled.shape
                or s.filled.ndim != 1 or not np.isfinite(s.matrix).all()
                or not (np.isnan(s.filled) | (s.filled == 0) | (s.filled == 1)).all()
                or np.isinf(s.net).any() or np.any(s.net[s.filled == 0] != 0)
                or np.any(~np.isnan(s.net[np.isnan(s.filled)]))):
            raise ValueError("invalid block outcomes")
    return tuple(np.concatenate([getattr(s, key) for s in samples]) for key in ("matrix", "filled", "net"))


def train(samples):
    _, filled, net = stack(samples)
    closed = (filled == 1) & np.isfinite(net)
    if len(samples) < 2 or closed.sum() <= len(FEATURES) or not np.any(filled == 0):
        raise ValueError("need multiple days, closed fills and misses")
    # fit() uses all known arrivals in the logit and only resolved fills in the ridge.
    model = fit(samples)
    return {
        "train_dates": [s.day for s in samples], "features": list(FEATURES),
        "fill_logit": pack(model.fill_logit), "net_usd_if_closed": pack(model.closed_pnl),
        "base_fill": model.training_fill_rate, "base_closed_usd": model.training_closed_pnl_usd,
        "arrival_labels": int(np.isfinite(filled).sum()), "net_labels": int(closed.sum()),
    }


def predict(gate, day, matrix):
    if day <= max(gate["train_dates"]) or gate["features"] != list(FEATURES):
        raise ValueError("only forecast later dates with matching predictors")
    if matrix.shape != (len(matrix), len(FEATURES)) or not np.isfinite(matrix).all():
        raise ValueError("invalid predictor matrix")
    model = Model(unpack(gate["fill_logit"]), unpack(gate["net_usd_if_closed"]),
                  gate["base_fill"], gate["base_closed_usd"])
    probability, conditional, expected = model.predict(matrix)
    if not all(np.isfinite(v).all() for v in (probability, conditional, expected)):
        raise ValueError("nonfinite model output")
    return probability, conditional, expected


def calibration(probability, conditional, filled, net):
    """Describe forecast quality after the replay. Quantiles never drive an order."""
    if not len(filled):
        return []
    # Rank by the profit estimate on a fill. Multiplying a loss by tiny fill
    # probability can otherwise make an unattractive trade appear highly ranked.
    order = np.argsort(conditional, kind="stable")
    bins = 10 if len(order) >= 1_000 else 1
    rows = []
    for ids in np.array_split(order, bins):
        known = ids[np.isfinite(filled[ids])]
        closed = ids[(filled[ids] == 1) & np.isfinite(net[ids])]
        rows.append({
            "decisions": len(ids), "known": len(known), "closed": len(closed),
            "mean_probability": float(probability[known].mean()) if len(known) else None,
            "fill_rate": float(filled[known].mean()) if len(known) else None,
            "predicted_net_per_close": float(conditional[closed].mean()) if len(closed) else None,
            "realized_net_per_close": float(net[closed].mean()) if len(closed) else None,
        })
    return rows


def score(gate, samples):
    """Forecast errors against training constants, including rejected decisions."""
    x, filled, net = stack(samples)
    probability, conditional, expected = predict(gate, samples[0].day, x)
    baseline = gate["base_fill"] * gate["base_closed_usd"]
    known = np.isfinite(filled)
    closed = (filled == 1) & np.isfinite(net)
    resolved = np.isfinite(net)

    def loss(error, mask, *, root=False):
        if not mask.any():
            return None
        mse = np.mean(np.square(error[mask]))
        return float(np.sqrt(mse) if root else mse)

    return {
        "examples": len(net), "known": int(known.sum()), "closed": int(closed.sum()),
        "resolved": int(resolved.sum()), "positive_forecasts": int((expected > 0).sum()),
        "predicted_fills": float(probability[known].sum()), "observed_fills": int(filled[known].sum()),
        "by_conditional_net_ascending": calibration(probability, conditional, filled, net),
        "no_fill_brier": loss(filled, known), "zero_net_rmse_usd": loss(net, resolved, root=True),
        "fill_brier": loss(probability - filled, known),
        "constant_fill_brier": loss(gate["base_fill"] - filled, known),
        "closed_net_rmse_usd": loss(conditional - net, closed, root=True),
        "constant_closed_net_rmse_usd": loss(gate["base_closed_usd"] - net, closed, root=True),
        "expected_net_rmse_usd": loss(expected - net, resolved, root=True),
        "constant_expected_net_rmse_usd": loss(baseline - net, resolved, root=True),
    }
