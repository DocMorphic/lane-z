"""Offline paired ridge forecasts of pre-arrival and subsequent five-second moves."""

import numpy as np


COLUMNS = ["pre_arrival_bps", "post_arrival_5s_bps"]
PENALTY = .1
CLIP = 5.
TARGET_CLIP_BPS = 25.
BATCH_PAIRS = 8192


def _features(x):
    x = np.asarray(x)
    if x.ndim != 3 or x.shape[1] != 2 or not x.shape[2] or x.dtype.kind not in "fiub":
        raise ValueError("expected numeric bid/ask feature pairs")
    return x


def _batches(x):
    # Convert float32 archives and flatten non-contiguous views one slice at a time.
    for start in range(0, len(x), BATCH_PAIRS):
        index = slice(start, start + BATCH_PAIRS)
        values = np.asarray(x[index], dtype=float).reshape(-1, x.shape[2])
        if not np.isfinite(values).all():
            raise ValueError("nonfinite bid/ask features")
        yield index, values


def _stats(x):
    """Merge batch means and centered sums of squares across both mirrored sides."""
    count = 0
    center = np.zeros(x.shape[2])
    squares = np.zeros_like(center)
    for _, values in _batches(x):
        n = len(values)
        # Anchor the within-batch mean to keep constant columns exact.
        residual = values - values[0]
        offset = residual.mean(axis=0)
        residual -= offset
        delta = (values[0] + offset) - center
        squares += np.einsum("ij,ij->j", residual, residual)
        if count:
            squares += delta ** 2 * (count * n / (count + n))
        center += delta * (n / (count + n))
        count += n
    scale = np.sqrt(squares / count)
    if not np.isfinite(center).all() or not np.isfinite(scale).all():
        raise ValueError("nonfinite training statistics")
    ignored = scale < 1e-10
    scale[ignored] = 1.
    return center, scale, ignored


def _standardize(values, center, scale, ignored):
    z = values - center
    z /= scale
    z[:, ignored] = 0.
    return np.clip(z, -CLIP, CLIP, out=z)


def fit(x, y):
    """One shared model across sides, with an unpenalized intercept for each horizon."""
    x, y = _features(x), np.asarray(y)
    if not len(x) or y.shape != (len(x), 2, 2) or y.dtype.kind not in "fiub":
        raise ValueError("expected nonempty paired features and aligned move targets")
    center, scale, ignored = _stats(x)
    rows = 2 * len(x)
    gram = np.zeros((x.shape[2] + 1, x.shape[2] + 1))
    cross = np.zeros((x.shape[2] + 1, 2))
    for index, values in _batches(x):
        targets = np.asarray(y[index], dtype=float).reshape(-1, 2)
        if not np.isfinite(targets).all():
            raise ValueError("nonfinite move targets")
        z = _standardize(values, center, scale, ignored)
        design = np.column_stack((np.ones(len(z)), z))
        gram += design.T @ design
        cross += design.T @ np.clip(targets, -TARGET_CLIP_BPS, TARGET_CLIP_BPS)
    gram[1:, 1:] += rows * PENALTY * np.eye(x.shape[2])
    weights = np.linalg.solve(gram, cross)
    if not np.isfinite(weights).all():
        raise ValueError("nonfinite move model")
    return dict(columns=COLUMNS.copy(), pairs=len(x), rows=rows, penalty=PENALTY,
                clip=CLIP, target_clip_bps=TARGET_CLIP_BPS, constant=(cross[0] / rows).tolist(),
                center=center.tolist(), scale=scale.tolist(), ignored=ignored.tolist(),
                intercept=weights[0].tolist(), slopes=weights[1:].tolist())


def predict(model, x):
    """Return (pairs, sides, horizons) in basis points. Only training targets are capped."""
    x = _features(x)
    center, scale, intercept, slopes = (np.asarray(model[k], dtype=float)
                                        for k in ("center", "scale", "intercept", "slopes"))
    ignored = np.asarray(model["ignored"], dtype=bool)
    f = x.shape[2]
    if (model["columns"] != COLUMNS or model["clip"] != CLIP
            or center.shape != (f,) or scale.shape != (f,) or ignored.shape != (f,)
            or intercept.shape != (2,) or slopes.shape != (f, 2)
            or np.any(scale <= 0.) or not all(np.isfinite(v).all() for v in (center, scale, intercept, slopes))):
        raise ValueError("invalid paired move model or feature count")
    result = np.empty((len(x), 2, 2))
    for index, values in _batches(x):
        z = _standardize(values, center, scale, ignored)
        result[index] = (z @ slopes + intercept).reshape(-1, 2, 2)
    return result
