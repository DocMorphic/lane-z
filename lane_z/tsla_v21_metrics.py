"""Score V21 forecasts on unchanged V20 openings, including would-be vetoes."""

from math import fsum

import numpy as np


def _mean(values):
    return float(values.mean()) if values.size else None


def _error(actual, forecast, constant):
    model = _mean((forecast - actual) ** 2)
    baseline = _mean((constant - actual) ** 2)
    return dict(model=model, constant=baseline, improved=model is not None and model < baseline)


def metrics(rows, constant):
    """One vote per opening order. Both baselines and the bin cut come from training."""
    base_p, base_cost, base_passive = map(float, constant)
    if not 0 <= base_p <= 1 or not np.isfinite([base_cost, base_passive]).all():
        raise ValueError("invalid training estimates")
    data = np.asarray([[*r["forecast"], r["forced_lots"], r["cost_bps"], r["passive_bps"],
                        r["forced_cost_usd"], r["passive_net_usd"]] for r in rows], dtype=float)
    if not len(rows):
        data = np.empty((0, 8))
    if data.shape != (len(rows), 8) or not np.isfinite(data).all():
        raise ValueError("invalid forecast or opening outcome")
    p, conditional, passive, lots, cost, realized, cost_usd, passive_usd = data.T
    forced = lots > 0
    if (np.any((p < 0) | (p > 1)) or np.any((lots < 0) | (lots != np.floor(lots)))
            or np.any((~forced) & ((cost != 0) | (cost_usd != 0)))):
        raise ValueError("invalid probability, forced lot count or cost")

    expected = p * conditional
    errors = dict(brier=_error(forced, p, base_p),
                  conditional_cost_mse=_error(cost[forced], conditional[forced], base_cost),
                  expected_cost_mse=_error(cost, expected, base_p * base_cost))

    def summary(mask):
        affected = mask & forced
        return dict(openings=int(mask.sum()), forced_openings=int(affected.sum()),
                    predicted_probability=_mean(p[mask]), observed_probability=_mean(forced[mask]),
                    predicted_conditional_cost_bps=_mean(conditional[affected]),
                    observed_conditional_cost_bps=_mean(cost[affected]),
                    predicted_expected_cost_bps=_mean(expected[mask]), observed_cost_bps=_mean(cost[mask]),
                    predicted_passive_bps=_mean(passive[mask]), observed_passive_bps=_mean(realized[mask]),
                    net_usd=fsum(passive_usd[mask] - cost_usd[mask]))

    low, accept = p < base_p, passive > expected
    return dict(all=summary(np.ones(len(rows), dtype=bool)), errors=errors,
                all_improved=all(v["improved"] for v in errors.values()),
                probability_cut=base_p, by_probability=dict(low=summary(low), high=summary(~low)),
                by_primary=dict(accept=summary(accept), veto=summary(~accept)))
