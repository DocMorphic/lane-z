"""Additive V22 forecast errors and signal direction on eligible seconds."""

import numpy as np


SIDES = ("bid", "ask")
PHASES = ("pre", "post", "total")
# Equal and opposite cent moves can differ by roundoff after conversion to bp.
FLAT_BPS = 1e-9


def counts(actual, prediction, valid, signals):
    """Accumulate unmirrored, unclipped [second, side, phase] moves for Counter.update."""
    actual, prediction = np.asarray(actual, dtype=float), np.asarray(prediction, dtype=float)
    valid, signals = np.asarray(valid), np.asarray(signals)
    if (valid.ndim != 1 or valid.dtype.kind != "b" or actual.shape != (len(valid), 2, 2)
            or prediction.shape != actual.shape or signals.shape != valid.shape
            or signals.dtype.kind not in "iu" or not np.isin(signals, [-1, 0, 1]).all()
            or not np.isfinite(prediction).all() or not np.isfinite(actual[valid]).all()
            or np.isinf(actual).any()):
        raise ValueError("invalid paired moves, outcome mask or signals")

    y, p = actual[valid], prediction[valid]
    result = dict(samples=len(valid), known=len(y))
    for phase, observed, forecast in (("pre", y[:, :, 0], p[:, :, 0]),
                                      ("post", y[:, :, 1], p[:, :, 1]),
                                      ("total", y.sum(axis=2), p.sum(axis=2))):
        for side, model, static in zip(SIDES, ((forecast - observed) ** 2).sum(axis=0),
                                       (observed ** 2).sum(axis=0), strict=True):
            result[f"{side}_{phase}_model_sse"] = float(model)
            result[f"{side}_{phase}_static_sse"] = float(static)

    known = signals[valid]
    triggered = known != 0
    direction = known[triggered, None]
    signed = direction * y[triggered, :, 1]
    midpoint = signed.mean(axis=1)
    result.update(up=int((signals == 1).sum()), down=int((signals == -1).sum()),
                  known_up=int((known == 1).sum()), known_down=int((known == -1).sum()),
                  right=int((midpoint > FLAT_BPS).sum()), wrong=int((midpoint < -FLAT_BPS).sum()),
                  flat=int((np.abs(midpoint) <= FLAT_BPS).sum()),
                  both_right=int((signed > FLAT_BPS).all(axis=1).sum()),
                  signed_actual_bps=float(midpoint.sum()),
                  signed_predicted_bps=float((direction * p[triggered, :, 1]).mean(axis=1).sum()))
    return result


def _ratio(value, n):
    return value / n if n else None


def summary(counts):
    """Pool squared errors by second. Stationary moves remain in the hit-rate denominator."""
    def value(key):
        return counts.get(key, 0)

    samples, known = value("samples"), value("known")
    errors = {side: {} for side in SIDES}
    for side in SIDES:
        for phase in PHASES:
            model = _ratio(value(f"{side}_{phase}_model_sse"), known)
            static = _ratio(value(f"{side}_{phase}_static_sse"), known)
            errors[side][phase] = dict(model=model, static=static, improved=bool(known and model < static))

    signals = {k: value(k) for k in ("up", "down", "known_up", "known_down", "right", "wrong",
                                      "flat", "both_right")}
    total = signals["up"] + signals["down"]
    seen = signals["known_up"] + signals["known_down"]
    signals.update(total=total, known=seen, share=_ratio(total, samples), coverage=_ratio(seen, total),
                   right_rate=_ratio(signals["right"], seen),
                   both_right_share=_ratio(signals["both_right"], seen),
                   mean_signed_actual_bps=_ratio(value("signed_actual_bps"), seen),
                   mean_signed_predicted_bps=_ratio(value("signed_predicted_bps"), seen))
    return dict(samples=samples, known=known, coverage=_ratio(known, samples), errors=errors,
                signals=signals)
