"""Reconcile TSLA V20 predictions, returns to the book and realized paper cash offline."""

import json
from bisect import bisect_left
from collections import Counter
from math import isclose
from pathlib import Path

from .data import BPS
from .tsla_v11 import frozen
from .tsla_v15 import read_ledger
from .tsla_v15_schedule import SECOND
from .tsla_v16 import summarize, totals
from .tsla_v16_review import pair_fills
from .tsla_v19_review import position_time
from .tsla_v20 import (BASE, CONTROLS, DAYS, DELAY_MS, DIGEST, FOLDER, GROUPS, MAIN, MODEL, PREVIOUS,
                       PRIOR_DIGEST, assess, grouped)


def training(fitted):
    states = {}
    for day in fitted["days"].values():
        for key, counts in day["states"].items():
            states.setdefault(key, Counter()).update(counts)
    if sum(s["rows"] for s in states.values()) != 2 * fitted["model"]["pairs"]:
        raise ValueError("unreconciled training rows")
    return states


def returned_orders(path, decisions):
    """Mark a resting order placed from flat after a flat withdrawal at the prior check."""
    after, previous = set(), set()
    for t, pos, mask, _, _, bn, bw, an, aw in decisions:
        if not path["start"] <= t < path["stop"]:
            raise ValueError("decision outside interval")
        current = set()
        if not pos:
            for side, bit, best in ((1, 1, max(bn, bw)), (-1, 2, max(an, aw))):
                if best < 0:
                    current.add(side)
                elif side in previous and not (mask & bit):
                    after.add((t, side))
        previous = current
    result = set()
    for order in path["orders"]:
        sent = (order["placed"] - DELAY_MS * 1000) // SECOND * SECOND
        if (sent, order["side"]) in after:
            result.add((order["placed"], order["side"]))
    return result


def entries(path, decisions, costs):
    """Assign the cash of each matched lot to the order that opened it, including exit costs."""
    if path["failure"]:
        raise ValueError("cannot attribute a failed interval")
    returns = returned_orders(path, decisions)
    placed = {s: [o["placed"] for o in path["orders"] if o["side"] == s] for s in (1, -1)}
    by_side = {1: [], -1: []}
    stats = Counter(returned_orders=len(returns))
    for o in path["orders"]:
        if o["filled"] and (o["placed"], o["side"]) in returns:
            stats["returned_filled_orders"] += 1
    for i, f in enumerate(path["fills"]):
        side, lots = f["side"], f["lots"]
        returning = False
        if f["maker"]:
            index = bisect_left(placed[side], f["time"]) - 1
            if index < 0:
                raise ValueError("maker fill before order")
            returning = (placed[side][index], side) in returns
        fee = costs["maker_fee_bps" if f["maker"] else "taker_fee_bps"]
        cash = (f["usd"] / lots) * (-side - (fee + costs["slippage_bps"]) / BPS)
        by_side[side].extend([(i, returning, cash)] * lots)
    # Flat endpoints allow FIFO pairing by matching the nth buy to the nth sell.
    for buy, sell in zip(by_side[1], by_side[-1], strict=True):
        opening = min(buy, sell)
        kind = "returned" if opening[1] else "other"
        stats[kind + "_lots"] += 1
        stats[kind + "_net_usd"] += buy[2] + sell[2]
    return stats


def matched(daily, days, control):
    return common(daily, days, (MAIN, control))


def common(daily, days, names):
    """Compare several strategies on one identical set, without treating gaps as zero P&L."""
    parts = {k: [] for k in names}
    for day in days:
        rows = daily[day]["intervals"]
        for aligned in zip(*(rows[k] for k in names), strict=True):
            if len({(row["start"], row["stop"]) for row in aligned}) != 1:
                raise ValueError("misaligned intervals")
            if all(not row["failure"] for row in aligned):
                for key, row in zip(names, aligned, strict=True):
                    parts[key].append(row)
    fields = ("intervals", "net_usd", "net_bps", "turnover_usd", "both_share", "filled_orders")
    return {key: {k: value for k, value in totals(rows).items() if k in fields}
            for key, rows in parts.items() if rows}


def review(folder=FOLDER):
    folder = Path(folder)
    report = json.loads((folder / "summary.json").read_bytes())
    daily = report["daily"]
    old = frozen(PREVIOUS / "summary.json", PRIOR_DIGEST)
    if report["model_sha256"] != DIGEST or report["v19_sha256"] != PRIOR_DIGEST:
        raise ValueError("unexpected models or controls")
    costs = report["assumptions"]
    groups = {name: grouped(daily, dates) for name, dates in GROUPS.items()}
    if report["groups"] != groups or report["assessment"] != assess(daily, groups):
        raise ValueError("group summary mismatch")
    days, failed, finished = {}, {}, []
    clocks = {k: Counter() for k in (MAIN, *CONTROLS)}
    opening, closing, first = Counter(), Counter(), Counter()
    for d, info in daily.items():
        ledger = read_ledger(folder / f"{d}.json.gz", info["ledger_sha256"])
        runs = ledger["runs"]
        if info["reused"]:
            if info["reused"] != [BASE] or BASE in runs:
                raise ValueError("unexpected reference")
            prior = read_ledger(PREVIOUS / f"{d}.json.gz", old["daily"][d]["ledger_sha256"])
            runs[BASE] = prior["runs"][BASE]
        if set(runs) != set(info["intervals"]):
            raise ValueError("missing policies")
        for key, paths in runs.items():
            parts = [summarize(path) for path in paths]
            if parts != info["intervals"][key] or totals(parts) != info["summary"][key]:
                raise ValueError(f"{d} unreconciled {key} results")
            if d in GROUPS["comparison"] and key in clocks and info["summary"][key]["scoreable"]:
                for path in paths:
                    clocks[key].update(position_time(path))
        score = info["summary"][MAIN]
        if not score["scoreable"]:
            failed[d] = score["failures"]
            continue
        days[d] = score["net_usd"]
        finished.extend(info["intervals"][MAIN])
        for path in runs[MAIN]:
            rows = [r for r in ledger["decisions"] if path["start"] <= r[0] < path["stop"]]
            entry = entries(path, rows, costs)
            opening.update(entry)
            if d in GROUPS["comparison"]:
                first.update(entry)
            closing.update(pair_fills(path["fills"], costs))
    complete = totals(finished) if finished else {}
    if finished:
        for combined in (opening["returned_net_usd"] + opening["other_net_usd"],
                         closing["resting_net_usd"] + closing["forced_net_usd"]):
            if not isclose(combined, complete["net_usd"], abs_tol=1e-9):
                raise ValueError("cash attribution mismatch")
    times = {key: dict(values) for key, values in clocks.items()
             if groups["comparison"]["summary"][key]["scoreable"]}
    return dict(training=training(frozen(MODEL, DIGEST)), comparison_times=times,
                daily_net_usdc=days, incomplete=failed, complete_dates_only=complete,
                by_entry=dict(opening), by_close=dict(closing),
                comparison_entries=dict(first) if MAIN in times else None,
                common_intervals=common(daily, DAYS, (MAIN, *CONTROLS)),
                matched_all={key: matched(daily, DAYS, key) for key in CONTROLS})


if __name__ == "__main__":
    print(json.dumps(review(), indent=2))
