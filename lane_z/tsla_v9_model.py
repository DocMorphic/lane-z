"""Fit signed, conditional exit-price forecasts on four prior days of burst events."""

from dataclasses import dataclass

import numpy as np

from .data import BPS
from .model import Ridge
from .tsla_execution import REGULARIZATION, pack, unpack
from .tsla_v4 import EXEC
from .tsla_v5_data import EARLY
from .tsla_v9_signal import FEATURES


DELAYS = (250, 500)
TIMERS = (5, 30)
COST_BPS = 2 * (EXEC.fee_bps + EXEC.slippage_bps)


@dataclass(frozen=True)
class Labels:
    eligible: np.ndarray
    filled: np.ndarray
    returns: np.ndarray

    def coverage(self):
        return {
            "eligible": int(self.eligible.sum()),
            "unknown_arrivals": int((self.eligible & np.isnan(self.filled)).sum()),
            "fills": int((self.filled == 1).sum()),
            "known_prices": {str(t): int(np.isfinite(y).sum()) for t, y in zip(TIMERS, self.returns)},
        }


def labels(sim, signals):
    """Independent hypothetical entries. No summing overlapping returns as portfolio P&L."""
    if sim.exit_rule != "fade" or not sim.recovery or sim.skip_blocks:
        raise ValueError("use the primary event grid for forecasting")
    eligible = np.zeros(len(signals.times), dtype=bool)
    ids = np.flatnonzero(sim.selection)
    eligible[ids] = sim.session.can_signal[sim.entries]
    filled = np.full(len(eligible), np.nan)
    entry = np.full(len(eligible), np.nan)
    for i, index in zip(ids, sim.entries, strict=True):
        if not eligible[i] or not sim.valid[index]:
            continue
        _, lots, price = sim.enter(index, int(signals.direction[i]))
        filled[i] = bool(lots)
        if lots:
            entry[i] = price
    targets = np.full((len(TIMERS), len(eligible)), np.nan)
    valid = filled[ids] == 1
    rows = ids[valid]
    for j, seconds in enumerate(TIMERS):
        timer = sim.arrival[sim.entries[valid]] + seconds * 1_000_000
        indices = sim.scheduled(timer)
        # Forecast the venue touch available at the putative exit match.
        # Price limits, local availability, size, costs and retries are scored
        # only in the sequential portfolio.
        take = sim.valid[indices]
        chosen = rows[take]
        book = sim.quotes[indices[take]]
        side = signals.direction[chosen]
        exit_px = np.where(side > 0, book["bid"], book["ask"])
        targets[j, chosen] = float(BPS) * side * (exit_px / entry[chosen] - 1)
    return Labels(eligible, filled, targets)


def train(examples):
    if tuple(examples) != EARLY:
        raise ValueError("use exactly the four earlier dates in chronological order")
    models = {}
    for delay in DELAYS:
        group = models[str(delay)] = {}
        for j, seconds in enumerate(TIMERS):
            matrices, targets = [], []
            for matrix, outcomes in examples.values():
                labels_for_day = outcomes[delay]
                y = labels_for_day.returns[j]
                if np.any(np.isfinite(y) & (~labels_for_day.eligible | (labels_for_day.filled != 1))):
                    raise ValueError("only eligible fills may carry future prices")
                if (matrix.shape != (len(y), len(FEATURES)) or not np.isfinite(matrix).all()
                        or np.isfinite(y).sum() < len(FEATURES) + 1):
                    raise ValueError("invalid features or insufficient known fill prices")
                matrices.append(matrix)
                targets.append(y)
            model = Ridge.fit(matrices, targets, regularization=REGULARIZATION)
            y = np.concatenate(targets)
            group[str(seconds)] = {**pack(model), "examples": int(np.isfinite(y).sum()),
                                   "training_mean_bps": float(np.mean(y[np.isfinite(y)]))}
    return {"days": list(EARLY), "features": list(FEATURES), "l2": REGULARIZATION, "models": models}


def predict(model, day, delay, matrix):
    if (tuple(model["days"]) != EARLY or day <= EARLY[-1] or tuple(model["features"]) != FEATURES
            or delay not in DELAYS or model["l2"] != REGULARIZATION
            or matrix.shape != (len(matrix), len(FEATURES)) or not np.isfinite(matrix).all()):
        raise ValueError("only score later sessions with the original predictors and delays")
    outputs = np.stack([unpack(model["models"][str(delay)][str(t)]).predict(matrix) for t in TIMERS])
    if not np.isfinite(outputs).all():
        raise ValueError("invalid forecasts")
    return outputs


def gates(bursts, estimates):
    if estimates.shape != (2, len(bursts.signals.times)) or not np.isfinite(estimates).all():
        raise ValueError("expected one pair of forecasts per burst")
    forecast = (estimates[0] > 0) & (estimates[1] > COST_BPS)
    liquid = bursts.signals.liquid
    return {
        "burst": np.ones(len(liquid), dtype=bool), "early": bursts.early,
        "early_liquid": bursts.early & liquid, "without_early": liquid & forecast,
        "v9": bursts.early & liquid & forecast,
    }


def errors(model, delay, observed, predicted):
    """Compare to the corresponding training mean on known fill prices only."""
    result = observed.coverage()
    for j, seconds in enumerate(TIMERS):
        key = str(seconds)
        prior = model["models"][str(delay)][key]["training_mean_bps"]
        known = np.isfinite(observed.returns[j])
        actual, forecast = observed.returns[j, known], predicted[j, known]
        if len(actual):
            result[key] = {
                "mean_actual_bps": float(actual.mean()), "mean_predicted_bps": float(forecast.mean()),
                "rmse_bps": float(np.sqrt(np.mean((actual - forecast) ** 2))),
                "training_mean_rmse_bps": float(np.sqrt(np.mean((actual - prior) ** 2))),
            }
    return result
