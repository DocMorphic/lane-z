"""Forecast errors and first-alert outcomes on unchanged TSLA inventory paths."""

from math import fsum

import numpy as np

from .data import BPS
from .tsla_v10_order import _integer
from .tsla_v24_model import episode_weights


def _error(actual, forecast, constant, simple, weights):
    def mse(estimate):
        return float(weights @ ((estimate - actual) ** 2)) if len(weights) else None

    model, base, naive = mse(forecast), mse(constant), mse(simple)
    beats_constant = model is not None and model < base
    beats_simple = model is not None and model < naive
    return dict(model=model, constant=base, simple=naive, beats_constant=beats_constant,
                beats_simple=beats_simple, improved=beats_constant and beats_simple)


def metrics(rows, constant):
    """Select the first alert before checking outcome coverage. Never substitute a later exit."""
    base = np.asarray(constant, dtype=float)
    if base.shape != (2,) or not np.isfinite(base).all() or base[0] < 0:
        raise ValueError("invalid training estimates")
    first = {}
    alerts = 0
    for i, row in enumerate(rows):
        episode, t = row["episode"], row["t"]
        if (not isinstance(episode, str) or not episode.strip() or not _integer(t)
                or not isinstance(row["alert"], (bool, np.bool_))):
            raise ValueError("invalid episode, check time or alert")
        if row["alert"]:
            alerts += 1
            if episode not in first or t < rows[first[episode]]["t"]:
                first[episode] = i

    data = np.asarray([[r["mark_bps"], r["hold_bps"], r["notional_usd"], *r["prediction"]]
                       for r in rows], dtype=float) if len(rows) else np.empty((0, 5))
    if (data.shape != (len(rows), 5) or not np.isfinite(data).all()
            or np.any(data[:, 2] <= 0.) or np.any(data[:, 3] < 0.)):
        raise ValueError("invalid marks, remaining notional or prediction")
    mark, hold, notional, severity, advantage = data.T
    exit_net = np.asarray([r["exit_bps"] for r in rows], dtype=float)
    known = np.array([r["exit_bps"] is not None for r in rows], dtype=bool)
    if exit_net.shape != known.shape or not np.isfinite(exit_net[known]).all():
        raise ValueError("invalid exit estimates")
    episodes = np.array([r["episode"] for r in rows], dtype=object)
    loss, delta = np.maximum(0., -hold), exit_net - hold
    use = np.flatnonzero(known)
    weights = episode_weights(episodes[use]) if use.size else np.empty(0)
    errors = dict(severity=_error(loss[use], severity[use], base[0], np.maximum(0., -mark[use]), weights),
                  advantage=_error(delta[use], advantage[use], base[1], 0., weights))

    def calibration(index, weight):
        def mean(values):
            return float(weight @ values[index]) if len(index) else None

        return dict(hold_bps=mean(hold), exit_bps=mean(exit_net),
                    predicted_severity_bps=mean(severity), observed_severity_bps=mean(loss),
                    predicted_advantage_bps=mean(advantage), observed_advantage_bps=mean(delta))

    first_known = np.array([i for i in first.values() if known[i]], dtype=int)
    n = len(first_known)

    def usd(values):
        return fsum(values[first_known] * notional[first_known] / BPS) if n else None

    changes = delta[first_known]
    outcomes = dict(episodes=len(first), paired=n, missing=len(first)-n,
                    better=int((changes > 0).sum()), worse=int((changes < 0).sum()),
                    tied=int((changes == 0).sum()), hold_usd=usd(hold), exit_usd=usd(exit_net),
                    delta_usd=usd(delta), **calibration(first_known, np.full(n, 1. / max(1, n))))
    return dict(observations=len(rows), episodes=len(set(episodes)), paired=len(use),
                paired_episodes=len(set(episodes[use])), missing=len(rows)-len(use), alerts=alerts,
                errors=errors, forecast_pass=all(v["improved"] for v in errors.values()),
                calibration=calibration(use, weights), first_alerts=outcomes)
