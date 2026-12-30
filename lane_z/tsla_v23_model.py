"""Offline probability and net value forecasts for proposed flat TSLA quotes."""

import numpy as np

from .tsla_v21_model import CASH_PENALTY, CLIP, LOGIT_PENALTY, _linear, _logistic, _sigmoid, _standardize


COLUMNS = ["p_open", "p_win_if_open", "conditional_net_bps"]


def _fit_group(x, outcome, net=None):
    """Fit on this population only. A conditional cash head shares the opening-only design."""
    rate = float(outcome.mean())
    if not 0 < rate < 1:
        raise ValueError("need both classes for each probability forecast")
    center, scale = x.mean(axis=0), x.std(axis=0)
    ignored = (scale < 1e-10) | (np.ptp(x, axis=0) == 0.)
    scale[ignored] = 1.
    z = _standardize(x, center, scale, ignored)
    design = np.column_stack((np.ones(len(z)), z))
    ridge = np.eye(design.shape[1])
    ridge[0, 0] = 0.
    # V21 applies its fixed multiplier to the supplied penalty matrix.
    variance = rate * (1. - rate)
    heads = [_logistic(design, outcome, variance * ridge)]
    if net is not None:
        heads.append(_linear(design, net, ridge))
    weights = np.column_stack(heads)
    if not all(np.isfinite(v).all() for v in (center, scale, weights)):
        raise ValueError("nonfinite opening model")
    return dict(logit_penalty=LOGIT_PENALTY * variance, center=center.tolist(), scale=scale.tolist(),
                ignored=ignored.tolist(), intercept=weights[0].tolist(), slopes=weights[1:].tolist())


def fit(x, opened, net_bps):
    """Unopened proposals train only p(open). A zero after-cost result is not a win."""
    x, opened, net = (np.asarray(v, dtype=float) for v in (x, opened, net_bps))
    if (x.ndim != 2 or not all(x.shape) or not np.isfinite(x).all()
            or any(v.shape != (len(x),) or not np.isfinite(v).all() for v in (opened, net))
            or not np.isin(opened, [0., 1.]).all()):
        raise ValueError("expected finite proposals with aligned binary openings and net returns")
    active = opened.astype(bool)
    if np.any(net[~active] != 0.):
        raise ValueError("realized cash without opening")
    opening = _fit_group(x, opened)
    realized = net[active]
    won = (realized > 0.).astype(float)
    conditional = _fit_group(x[active], won, realized)
    return dict(columns=COLUMNS.copy(), proposals=len(x), openings=len(realized), wins=int(won.sum()),
                constant=[float(opened.mean()), float(won.mean()), float(realized.mean())],
                clip=CLIP, cash_penalty=CASH_PENALTY, open=opening, given_open=conditional)


class Predictor:
    """Load both training transforms once for repeated decisions."""

    def __init__(self, model):
        if model["columns"] != COLUMNS or model["clip"] != CLIP:
            raise ValueError("unexpected forecast specification")
        self.width = len(model["open"]["center"])
        self.groups = []
        for name, outputs in (("open", 1), ("given_open", 2)):
            group = model[name]
            center, scale, intercept, slopes = (np.asarray(group[k], dtype=float)
                                                for k in ("center", "scale", "intercept", "slopes"))
            ignored = np.asarray(group["ignored"], dtype=bool)
            if (not self.width or center.shape != (self.width,) or scale.shape != center.shape
                    or ignored.shape != center.shape or intercept.shape != (outputs,)
                    or slopes.shape != (self.width, outputs) or np.any(scale <= 0.)
                    or not all(np.isfinite(v).all() for v in (center, scale, intercept, slopes))):
                raise ValueError("invalid opening model")
            self.groups.append((center, scale, ignored, intercept, slopes))

    def _values(self, x, ndim):
        x = np.asarray(x, dtype=float)
        if x.ndim != ndim or x.shape[-1] != self.width or not np.isfinite(x).all():
            raise ValueError("invalid proposal features")
        values = np.concatenate([_standardize(x, center, scale, ignored) @ slopes + intercept
                                 for center, scale, ignored, intercept, slopes in self.groups], axis=-1)
        values[..., :2] = _sigmoid(values[..., :2])
        return values

    def __call__(self, x):
        return tuple(self._values(x, 1).tolist())


def predict(model, x):
    """Return p(open), p(win | open), and mean net bp given an opening for each proposal."""
    return Predictor(model)._values(x, 2)
