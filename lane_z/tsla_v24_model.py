"""Episode-weighted loss and immediate-exit advantage estimates for confirmed positions."""

import numpy as np

from .tsla_v21_model import CLIP, _standardize


COLUMNS = ["severity_bps", "advantage_bps"]
PENALTY = .5
QUANTILE = .75


def episode_weights(groups):
    """Split unit weight equally among episodes, then equally among checks in each."""
    labels = np.asarray(groups, dtype=object)
    if (labels.ndim != 1 or not labels.size
            or any(not isinstance(g, str) or not g.strip() for g in labels)):
        raise ValueError("expected nonempty episode identifiers")
    _, index, counts = np.unique(labels, return_inverse=True, return_counts=True)
    return 1. / (len(counts) * counts[index])


def _threshold(severity, weights):
    """Inverse weighted CDF. Repeated fractions can round just below an exact boundary."""
    order = np.argsort(severity)
    cumulative = np.cumsum(weights[order], dtype=np.longdouble)
    tolerance = np.finfo(float).eps * len(weights)
    return float(severity[order[np.searchsorted(cumulative, QUANTILE - tolerance)]])


def fit(x, hold_bps, exit_bps, groups):
    """Fit uncapped realized downside and signed exit-minus-hold net bp."""
    x, hold, exit_net = (np.asarray(v, dtype=float) for v in (x, hold_bps, exit_bps))
    weights = episode_weights(groups)
    if (x.ndim != 2 or not all(x.shape) or not np.isfinite(x).all()
            or any(v.shape != (len(x),) or not np.isfinite(v).all() for v in (hold, exit_net, weights))):
        raise ValueError("expected finite position features, aligned paired returns and episode labels")
    y = np.column_stack((np.maximum(-hold, 0.), exit_net - hold))
    center = weights @ x
    scale = np.sqrt(weights @ ((x - center) ** 2))
    ignored = (scale < 1e-10) | (np.ptp(x, axis=0) == 0.)
    scale[ignored] = 1.
    z = _standardize(x, center, scale, ignored)
    design = np.column_stack((np.ones(len(z)), z))
    weighted = design.T * weights
    gram = weighted @ design
    gram[1:, 1:] += PENALTY * np.eye(x.shape[1])
    coefficients = np.linalg.solve(gram, weighted @ y)
    model = dict(columns=COLUMNS.copy(), observations=len(x), episodes=len(set(groups)),
                 penalty=PENALTY, clip=CLIP, quantile=QUANTILE, constant=(weights @ y).tolist(),
                 center=center.tolist(), scale=scale.tolist(), ignored=ignored.tolist(),
                 intercept=coefficients[0].tolist(), slopes=coefficients[1:].tolist())
    model["threshold"] = _threshold(predict(model, x)[:, 0], weights)
    return model


class Predictor:
    """Load both heads once for a sequence of paper position checks."""

    def __init__(self, model):
        self.center = np.asarray(model["center"], dtype=float)
        self.scale = np.asarray(model["scale"], dtype=float)
        self.ignored = np.asarray(model["ignored"], dtype=bool)
        self.intercept = np.asarray(model["intercept"], dtype=float)
        self.slopes = np.asarray(model["slopes"], dtype=float)
        if (model["columns"] != COLUMNS or model["clip"] != CLIP
                or self.center.ndim != 1 or not self.center.size
                or self.scale.shape != self.center.shape or self.ignored.shape != self.center.shape
                or self.intercept.shape != (2,) or self.slopes.shape != (self.center.size, 2)
                or np.any(self.scale <= 0.) or not all(np.isfinite(v).all() for v in
                    (self.center, self.scale, self.intercept, self.slopes))):
            raise ValueError("invalid severity or immediate exit model")

    def _values(self, x, ndim):
        x = np.asarray(x, dtype=float)
        if x.ndim != ndim or x.shape[-1] != self.center.size or not np.isfinite(x).all():
            raise ValueError("invalid position features")
        z = _standardize(x, self.center, self.scale, self.ignored)
        # Match the order of arithmetic for a single check and the batch percentile.
        values = np.einsum("...i,ij->...j", z, self.slopes) + self.intercept
        values[..., 0] = np.maximum(0., values[..., 0])
        return values

    def __call__(self, x):
        return tuple(self._values(x, 1).tolist())


def predict(model, x):
    """Return predicted hold loss (floored at zero) and signed advantage of exiting."""
    return Predictor(model)._values(x, 2)
