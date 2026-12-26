"""Explain gap changes after V14 trades. These midpoint marks never drive an order."""

from math import fsum, isclose, isfinite

import numpy as np

from .data import BPS, US_PER_MS


FIELDS = ("start_gap_bps", "end_gap_bps", "hl_bps", "ref_bps", "entry_cost_bps", "remaining_move_bps")
TOL = 1e-8  # basis points


def _mids(book, times, age_ms):
    if (not np.array_equal(book.clock, book.rows["receive"]) or np.any(np.diff(book.clock) < 0)
            or np.any(book.rows["venue"] > book.clock)):
        raise ValueError("use receipt-ordered observed quotes")
    q, fresh = book.asof(times, age_ms * US_PER_MS)
    return (q["bid"] + q["ask"]) / 2, fresh


def marks(trades, signals, hl, reference):
    """Match the decision and the 30s timer, independent of the actual exit price.

    Divide reference prices by the original reference/HL ratio. All moves
    are signed in the trade direction and scaled by the initial HL mid.
    HL contributes hl_bps toward closure and the reference contributes
    -ref_bps. Crossing the target only counts if the absolute gap shrinks.
    Entry cost includes the half spread and any change before the fill.
    """
    lookup = {s.decision: s for s in signals}
    if len(lookup) != len(signals):
        raise ValueError("duplicate signal time")
    times = np.array([(t["decision"], t["first_fill"] + 30_000 * US_PER_MS) for t in trades],
                     dtype=np.int64).reshape(-1, 2)
    h, h_ok = _mids(hl, times, 1500)
    r, r_ok = _mids(reference, times, 1000)
    result = []
    for i, t in enumerate(trades):
        decision, timer = map(int, times[i])
        s = lookup.get(decision)
        if (s is None or s.side != t["side"] or s.side not in (-1, 1) or t["first_fill"] < decision
                or not all(isfinite(x) and x > 0 for x in (s.ratio, s.hl_mid, s.ref_mid, t["entry_price"]))):
            raise ValueError("expected a matching signal and valid entry")
        row = dict(decision=decision, timer=timer, observed=False, narrowed=None, hl_led=None, ref_led=None)
        result.append(row)
        if not (h_ok[i].all() and r_ok[i].all()):
            row.update(dict.fromkeys(FIELDS))
            continue
        if not (isclose(h[i, 0], s.hl_mid) and isclose(r[i, 0], s.ref_mid)):
            raise ValueError("decision midpoints disagree with the observed books")
        scale = int(s.side) * BPS / s.hl_mid
        initial = float((s.ref_mid / s.ratio - s.hl_mid) * scale)
        if initial <= 0:
            raise ValueError("expected a trade toward the reference")
        hl_move = float((h[i, 1] - s.hl_mid) * scale)
        ref_move = float((r[i, 1] - s.ref_mid) / s.ratio * scale)
        cost = float((t["entry_price"] - s.hl_mid) * scale)
        final = initial - hl_move + ref_move
        narrowed = abs(final) < initial - TOL
        row.update(observed=True, start_gap_bps=initial, end_gap_bps=final,
                   hl_bps=hl_move, ref_bps=ref_move, entry_cost_bps=cost, remaining_move_bps=hl_move - cost,
                   narrowed=narrowed, hl_led=narrowed and hl_move > -ref_move + TOL,
                   ref_led=narrowed and -ref_move > hl_move + TOL)
    return result


def summarize(records):
    """Equal weight per trade with both marks. Sums of price moves are not trading returns."""
    known = [r for r in records if r["observed"]]
    result = dict(trades=len(records), observed=len(known), unknown=len(records) - len(known))
    for key in ("narrowed", "hl_led", "ref_led"):
        result[key] = sum(r[key] for r in known)
    result["ties"] = result["narrowed"] - result["hl_led"] - result["ref_led"]
    for field in FIELDS:
        total = fsum(r[field] for r in known)
        result["total_" + field] = total if known else None
        result["mean_" + field] = total / len(known) if known else None
    return result
