"""Evaluate full and short forecasts on the same unfiltered V20 flat proposals."""

from math import fsum

import numpy as np


def _mean(values):
    return float(values.mean()) if values.size else None


def _forecasts(values, n):
    """Expand conditional estimates into targets scored on all submissions."""
    a = np.asarray(values, dtype=float) if n else np.empty((0, 3))
    if (a.shape != (n, 3) or not np.isfinite(a).all()
            or np.any((a[:, :2] < 0) | (a[:, :2] > 1))):
        raise ValueError("invalid proposal forecasts")
    p, win, net = a.T
    return p, win, p * win, net, p * net


def _error(actual, forecast, short, baseline):
    model = _mean((forecast - actual) ** 2)
    other = _mean((short - actual) ** 2)
    constant = _mean((baseline - actual) ** 2)
    beats_short = model is not None and model < other
    beats_constant = model is not None and model < constant
    return dict(model=model, short=other, constant=constant, beats_short=beats_short,
                beats_constant=beats_constant, improved=beats_short and beats_constant)


def metrics(rows, constant):
    """One vote per proposal. Conditional means and errors use only actual openings."""
    n = len(rows)
    data = np.asarray(rows, dtype=object) if n else np.empty((0, 10), dtype=object)
    if data.shape != (n, 10):
        raise ValueError("expected ten fields per proposal")
    opened, usd, net, keep, short_keep = data[:, [3, 4, 5, 8, 9]].astype(float).T
    if (not np.isin([opened, keep, short_keep], [0., 1.]).all()
            or not np.isfinite([usd, net]).all() or np.any(np.sign(usd) != np.sign(net))
            or np.any((opened == 0) & (net != 0))):
        raise ValueError("invalid proposal outcome or decision")
    model = _forecasts(data[:, 6].tolist(), n)
    short = _forecasts(data[:, 7].tolist(), n)
    base = _forecasts([constant], 1)
    active, won = opened.astype(bool), usd > 0.
    keep, short_keep = keep.astype(bool), short_keep.astype(bool)
    all_rows = np.ones(n, dtype=bool)
    targets = (("open", "open_brier", opened, all_rows),
               ("conditional_win", "conditional_win_brier", won, active),
               ("joint", "joint_brier", won, all_rows),
               ("conditional_net_bps", "conditional_net_mse", net, active),
               ("expected_net_bps", "expected_net_mse", net, all_rows))
    errors = {key: _error(y[use], model[i][use], short[i][use], base[i][0])
              for i, (_, key, y, use) in enumerate(targets)}

    def summary(mask, predictions):
        result = dict(proposals=int(mask.sum()), openings=int((mask & active).sum()),
                      wins=int((mask & won).sum()), net_usd=fsum(usd[mask]))
        for i, (name, _, y, use) in enumerate(targets):
            group = mask & use
            result["predicted_" + name] = _mean(predictions[i][group])
            result["observed_" + name] = _mean(y[group])
        return result

    # A descriptive slice only. Include all ties at the 90th percentile.
    cutoff = float(np.quantile(model[2], .9)) if n else None
    top = model[2] >= cutoff if n else all_rows
    return dict(errors=errors, forecast_pass=all(errors[k]["improved"] for k in
                                                 ("joint_brier", "expected_net_mse")),
                all=summary(all_rows, model), acceptance=_mean(keep),
                by_primary=dict(accept=summary(keep, model), veto=summary(~keep, model)),
                short_all=summary(all_rows, short), short_acceptance=_mean(short_keep),
                by_short=dict(accept=summary(short_keep, short), veto=summary(~short_keep, short)),
                top_decile_cutoff=cutoff, top_decile=summary(top, model))
