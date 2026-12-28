"""Offline pre-entry estimates conditional on an opening fill in the TSLA replay."""

import numpy as np


LOGIT_PENALTY = .1
CASH_PENALTY = .5
CLIP = 5.
COLUMNS = ["forced_probability", "conditional_cost_bps", "passive_bps"]


def _standardize(x, center, scale, ignored):
    z = (x - center) / scale
    z[..., ignored] = 0.
    return np.clip(z, -CLIP, CLIP, out=z)


def _sigmoid(score):
    return np.exp(-np.logaddexp(0., -score))


def _logistic(a, y, ridge):
    """Newton steps with backtracking on mean log loss plus half the slope penalty."""
    penalty = LOGIT_PENALTY * ridge
    w = np.zeros(a.shape[1])
    w[0] = np.log(y.mean() / (1. - y.mean()))

    def loss(weights):
        signed = (1. - 2. * y) * (a @ weights)
        return np.logaddexp(0., signed).mean() + .5 * weights @ penalty @ weights

    for _ in range(60):
        p = _sigmoid(a @ w)
        gradient = a.T @ (p - y) / len(a) + penalty @ w
        if np.max(np.abs(gradient)) < 1e-10:
            return w
        hessian = (a.T * (p * (1. - p))) @ a / len(a) + penalty
        step = np.linalg.solve(hessian, gradient)
        start = loss(w)
        for _ in range(32):
            if loss(w - step) <= start - 1e-4 * gradient @ step + 1e-15:
                w -= step
                break
            step *= .5
        else:
            raise ValueError("forced exit regression failed to decrease loss")
    raise ValueError("forced exit regression did not converge")


def _linear(a, y, ridge):
    return np.linalg.solve(a.T @ a / len(a) + CASH_PENALTY * ridge, a.T @ y / len(a))


def fit(x, forced, cost_bps, passive_bps):
    """Fit on opening orders. A forced profit has negative cost. Mixed exits can pay both legs."""
    x, forced, cost, passive = (np.asarray(v, dtype=float) for v in (x, forced, cost_bps, passive_bps))
    if (x.ndim != 2 or not all(x.shape) or not np.isfinite(x).all()
            or any(v.shape != (len(x),) or not np.isfinite(v).all() for v in (forced, cost, passive))):
        raise ValueError("expected finite opening features and three aligned target vectors")
    if not np.array_equal(np.unique(forced), [0., 1.]):
        raise ValueError("expected binary labels including both forced and passive-only exits")
    affected = forced.astype(bool)
    if np.any(cost[~affected] != 0.):
        raise ValueError("forced cost without a forced exit")

    center, scale = x.mean(axis=0), x.std(axis=0)
    ignored = (scale < 1e-10) | (np.ptp(x, axis=0) == 0.)
    scale[ignored] = 1.
    z = _standardize(x, center, scale, ignored)
    a = np.column_stack((np.ones(len(z)), z))
    ridge = np.eye(a.shape[1])
    ridge[0, 0] = 0.  # Each head has its own unpenalized intercept.
    weights = np.column_stack((
        _logistic(a, forced, ridge),
        _linear(a[affected], cost[affected], ridge),
        _linear(a, passive, ridge),
    ))
    if not np.isfinite(weights).all():
        raise ValueError("nonfinite exit model")
    return dict(columns=COLUMNS.copy(), openings=len(x), forced_openings=int(affected.sum()),
                constant=[float(forced.mean()), float(cost[affected].mean()), float(passive.mean())],
                logit_penalty=LOGIT_PENALTY, cash_penalty=CASH_PENALTY, clip=CLIP,
                center=center.tolist(), scale=scale.tolist(), ignored=ignored.tolist(),
                intercept=weights[0].tolist(), slopes=weights[1:].tolist())


class Predictor:
    """Load the portable weights once for repeated single-side quote decisions."""

    def __init__(self, model):
        self.center = np.asarray(model["center"], dtype=float)
        self.scale = np.asarray(model["scale"], dtype=float)
        self.ignored = np.asarray(model["ignored"], dtype=bool)
        self.intercept = np.asarray(model["intercept"], dtype=float)
        self.slopes = np.asarray(model["slopes"], dtype=float)
        if (model["columns"] != COLUMNS or model["clip"] != CLIP
                or self.center.ndim != 1 or not self.center.size
                or self.scale.shape != self.center.shape or self.ignored.shape != self.center.shape
                or self.intercept.shape != (3,) or self.slopes.shape != (self.center.size, 3)
                or np.any(self.scale <= 0.) or not all(np.isfinite(v).all() for v in
                    (self.center, self.scale, self.intercept, self.slopes))):
            raise ValueError("invalid forced exit model")

    def _values(self, x, ndim):
        x = np.asarray(x, dtype=float)
        if x.ndim != ndim or x.shape[-1] != self.center.size or not np.isfinite(x).all():
            raise ValueError("invalid forced exit features")
        z = _standardize(x, self.center, self.scale, self.ignored)
        values = z @ self.slopes + self.intercept
        values[..., 0] = _sigmoid(values[..., 0])
        return values

    def __call__(self, x):
        return tuple(self._values(x, 1).tolist())


def predict(model, x):
    """Rows of forced probability, conditional signed cost and unconditional passive contribution."""
    return Predictor(model)._values(x, 2)
