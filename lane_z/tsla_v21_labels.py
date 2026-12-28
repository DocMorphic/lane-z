"""Offline forced-exit labels for opening orders in the 500 ms primary TSLA replay."""

from bisect import bisect_left
from collections import Counter
from math import fsum, isclose, isfinite
from operator import itemgetter

from .data import BPS, US_PER_MS
from .tsla_v4 import EXEC
from .tsla_v5 import WAIT_MS
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import SIDES, SIZE
from .tsla_v16_review import pair_fills
from .tsla_v19 import DELAY_MS


def _index(path):
    """Invert only the primary one-trip, whole-second posting clock."""
    orders = {s: [] for s in SIDES}
    sent = {}
    for o in path["orders"]:
        side, placed = o["side"], o["placed"]
        nominal = placed - DELAY_MS * US_PER_MS
        t = nominal // SECOND * SECOND
        if (side not in orders or not path["start"] <= t < placed <= o["end"] <= path["stop"]
                or nominal - t > WAIT_MS * US_PER_MS or (t, side) in sent
                or not 0 <= o["filled"] <= o.get("size", SIZE)):
            raise ValueError("invalid resting order or posting time")
        if orders[side] and placed < orders[side][-1]["end"]:
            raise ValueError("overlapping resting orders")
        orders[side].append(o)
        sent[t, side] = o
    return orders, sent


def labels(path, costs):
    """One row per opening order. Positive forced cost means a loss on the forced lots."""
    if path["failure"]:
        raise ValueError("cannot label an unresolved interval")
    orders, sent = _index(path)
    keys = {(o["placed"], o["side"]): key for key, o in sent.items()}
    legs, filled = {s: [] for s in SIDES}, Counter()
    prior = path["start"]
    for i, f in enumerate(path["fills"]):
        side, lots, stamp = f["side"], f["lots"], f["time"]
        if (side not in legs or not isinstance(lots, int) or lots <= 0 or not prior <= stamp < path["stop"]
                or not isfinite(f["usd"]) or f["usd"] <= 0):
            raise ValueError("invalid fill")
        prior, key = stamp, None
        if f["maker"]:
            # An old order can fill on the block retiring it. Its replacement cannot.
            j = bisect_left(orders[side], stamp, key=itemgetter("placed")) - 1
            if j < 0 or stamp > orders[side][j]["end"]:
                raise ValueError("maker fill outside resting lifetime")
            order = orders[side][j]
            key = keys[order["placed"], side]
            if not isclose(f["usd"], lots * costs.get("lot_size", EXEC.lot_size) * order["price"], abs_tol=1e-10):
                raise ValueError("maker fill price mismatch")
            filled[key] += lots
        fee = costs["maker_fee_bps" if f["maker"] else "taker_fee_bps"]
        cash = f["usd"] / lots * (-side - (fee + costs["slippage_bps"]) / BPS)
        legs[side].extend([(i, key, cash)] * lots)
    if any(filled[key] != o["filled"] for key, o in sent.items()):
        raise ValueError("resting order fill count mismatch")

    reference = pair_fills(path["fills"], costs)
    result = {}
    # Flat endpoints make the nth buy and nth sell FIFO counterparts. Ledger index
    # determines which opened exposure, including simultaneous and reversing fills.
    for buy, sell in zip(legs[1], legs[-1], strict=True):
        entry, exit_leg = (buy, sell) if buy[0] < sell[0] else (sell, buy)
        key = entry[1]
        if key not in result:
            result[key] = dict(sent=key[0], side=key[1], price=sent[key]["price"], opened_lots=0,
                               forced_lots=0, forced_cost_usd=0., passive_net_usd=0.)
        row = result[key]
        row["opened_lots"] += 1
        net = entry[2] + exit_leg[2]
        if exit_leg[1] is None:
            row["forced_lots"] += 1
            row["forced_cost_usd"] -= net
        else:
            row["passive_net_usd"] += net
    rows = [result[key] for key in sorted(result)]
    if (sum(r["forced_lots"] for r in rows) != reference["forced_lots"]
            or sum(r["opened_lots"] - r["forced_lots"] for r in rows) != reference["resting_lots"]
            or not isclose(fsum(r["forced_cost_usd"] for r in rows), -reference["forced_net_usd"], abs_tol=1e-9)
            or not isclose(fsum(r["passive_net_usd"] for r in rows), reference["resting_net_usd"], abs_tol=1e-9)):
        raise ValueError("exit labels disagree with FIFO cash or quantity")
    return rows
