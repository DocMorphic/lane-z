"""Reconcile earlier joins to completed primary TSLA ledgers and retrospective marks."""

from bisect import bisect_right
from math import isclose, isfinite

from .data import US_PER_MS
from .tsla_v5 import WAIT_MS
from .tsla_v10_order import _integer
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import SIDES
from .tsla_v19 import DELAY_MS
from .tsla_v21_labels import _index, labels


def _requests(paths, requested):
    starts = [p["start"] for p in paths]
    if any(p["start"] >= p["stop"] or (i and p["start"] < paths[i-1]["stop"])
           for i, p in enumerate(paths)):
        raise ValueError("invalid or overlapping replay intervals")
    grouped = [[] for _ in paths]
    for key, price in requested.items():
        t, side = key
        if (not _integer(t) or t % SECOND or not _integer(side) or side not in SIDES
                or not isfinite(price) or price <= 0):
            raise ValueError("invalid earlier join")
        i = bisect_right(starts, t) - 1
        if i < 0 or t >= paths[i]["stop"]:
            raise ValueError("join outside replay intervals")
        grouped[i].append(key)
    return grouped


def _mark(key, price, mark, order, stop):
    t, side = key
    arrival, bid, ask, move = mark
    wait = arrival - t - DELAY_MS * US_PER_MS
    if (not _integer(arrival) or not 0 <= wait <= WAIT_MS * US_PER_MS or arrival >= stop
            or (order is not None and order["placed"] != arrival)):
        raise ValueError("join arrival mismatch")
    if not (0 < bid < ask and isfinite(ask) and isfinite(move)):
        raise ValueError("invalid arrival book or price move")
    touch, opposite = (bid, ask) if side == 1 else (ask, bid)
    crossed = side * (price - opposite) >= 0
    if crossed != (order is None):
        raise ValueError("post-only outcome disagrees with arrival book")
    return side * (price - touch) >= 0, float(side * move)


def audit(paths, requested, marks, costs):
    """Count each joined order once per group. Only its opening lots earn attributed cash.

    Missing five-second marks leave order counts and cash intact. Failed intervals
    contribute only skipped_requests. All fields are additive across days.
    """
    totals = dict(requested=0, rejected=0, rested=0, filled=0, filled_lots=0,
                  unknown_marks=0, skipped_requests=0, openings=0, opened_lots=0, forced_lots=0,
                  passive_net_usd=0., forced_net_usd=0.)
    for group in ("rested", "filled"):
        totals.update({group + suffix: 0 for suffix in ("_marked", "_at_touch_or_better", "_favorable")})
        totals[group + "_move_bps_sum"] = 0.

    for path, keys in zip(paths, _requests(paths, requested), strict=True):
        if path["failure"]:
            totals["skipped_requests"] += len(keys)
            continue
        if not keys:
            continue
        _, resting = _index(path)
        rejected = 0
        for key in keys:
            order, price = resting.get(key), requested[key]
            if order is not None and not isclose(price, order["price"], rel_tol=0, abs_tol=1e-8):
                raise ValueError("joined order price mismatch")
            totals["requested"] += 1
            mark = _mark(key, price, marks[key], order, path["stop"]) if key in marks else None
            totals["unknown_marks"] += int(mark is None)
            if order is None:
                rejected += 1
                continue
            totals["filled_lots"] += int(order["filled"])
            for group in (("rested", "filled") if order["filled"] else ("rested",)):
                totals[group] += 1
                if mark is not None:
                    competitive, move = mark
                    totals[group + "_marked"] += 1
                    totals[group + "_at_touch_or_better"] += int(competitive)
                    totals[group + "_favorable"] += int(move > 0)
                    totals[group + "_move_bps_sum"] += move
        if "counts" in path and rejected > path["counts"].get("rejected", 0):
            raise ValueError("missing joined orders exceed recorded rejections")
        totals["rejected"] += rejected
        for row in labels(path, costs):
            if (row["sent"], row["side"]) in requested:
                totals["openings"] += 1
                totals["opened_lots"] += int(row["opened_lots"])
                totals["forced_lots"] += int(row["forced_lots"])
                totals["passive_net_usd"] += float(row["passive_net_usd"])
                totals["forced_net_usd"] -= float(row["forced_cost_usd"])
    totals["net_usd"] = totals["passive_net_usd"] + totals["forced_net_usd"]
    return totals
