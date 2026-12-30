"""Additive errors for unmirrored TSLA price and displayed-depth forecasts."""

import numpy as np

from .tsla_v23_labels import HORIZONS


SIDES = ("bid", "ask")
OUTPUTS = ("price", "depth")
MODELS = ("full", "simple", "static")


def counts(actual, full, simple, valid):
    """Accumulate raw squared errors and sign matches for each available horizon."""
    actual, full, simple = (np.asarray(a, dtype=float) for a in (actual, full, simple))
    valid = np.asarray(valid)
    if (valid.dtype.kind != "b" or valid.ndim != 2 or valid.shape[1] != len(HORIZONS)
            or actual.shape != (len(valid), len(SIDES), len(HORIZONS), len(OUTPUTS))
            or full.shape != actual.shape or simple.shape != actual.shape):
        raise ValueError("invalid liquidity forecast dimensions or mask")
    result = dict(samples=len(valid))
    for h, seconds in enumerate(HORIZONS):
        rows = valid[:, h]
        observed, entire, baseline = (a[rows, :, h, :] for a in (actual, full, simple))
        if not all(np.isfinite(a).all() for a in (observed, entire, baseline)):
            raise ValueError("nonfinite outcome or forecast for a known horizon")
        result[f"{seconds}_known"] = len(observed)
        for name, predicted in zip(MODELS, (entire, baseline, np.zeros_like(observed)), strict=True):
            sse = ((predicted - observed) ** 2).sum(axis=0)
            if not np.isfinite(sse).all():
                raise ValueError("nonfinite squared error")
            hits = (np.sign(predicted) == np.sign(observed)).sum(axis=(0, 1))
            for j, output in enumerate(OUTPUTS):
                prefix = f"{seconds}_{output}_{name}"
                result[prefix + "_hits"] = int(hits[j])
                for i, side in enumerate(SIDES):
                    result[f"{prefix}_{side}_sse"] = float(sse[i, j])
    return result


def _ratio(value, n):
    return value / n if n else None


def summary(counts):
    """Pool side errors after squaring. A zero move scores a hit only for a zero forecast."""
    samples = counts.get("samples", 0)
    horizons = {}
    for seconds in HORIZONS:
        n = counts.get(f"{seconds}_known", 0)
        row = dict(known=n, coverage=_ratio(n, samples))
        for output in OUTPUTS:
            prefix = f"{seconds}_{output}_"
            errors = {}
            for side in (*SIDES, "pooled"):
                group = SIDES if side == "pooled" else (side,)
                mse = {m: _ratio(sum(counts.get(f"{prefix}{m}_{s}_sse", 0.) for s in group), len(group)*n)
                       for m in MODELS}
                mse["improved"] = bool(n and mse["full"] < min(mse["simple"], mse["static"]))
                errors[side] = mse
            errors["sign_accuracy"] = {m: _ratio(counts.get(f"{prefix}{m}_hits", 0), 2*n) for m in MODELS}
            row[output] = errors
        horizons[str(seconds)] = row
    return dict(samples=samples, horizons=horizons)
