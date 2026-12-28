"""Review saved TSLA withdrawal decisions, matched order intervals and closing costs offline."""

import json
from bisect import bisect_right
from collections import Counter, defaultdict
from math import isclose
from pathlib import Path

import numpy as np

from .data import BPS
from .tsla_v15 import read_ledger
from .tsla_v15_schedule import SECOND
from .tsla_v16 import summarize, totals
from .tsla_v16_review import pair_fills
from .tsla_v6 import REPORTS
from .tsla_v18 import DAYS, GROUPS
from .tsla_v19 import MAIN, paired
from .tsla_v19_policy import plan


FOLDER = REPORTS / "tsla-v19"


def activity(decisions):
    """Distinguish a decision to stay off the book from a request to cancel a live order."""
    counts = Counter()
    for _, _, mask, *prices in decisions:
        choice = plan(np.asarray(prices).reshape(2, 2))
        counts["eligible_checks"] += 1
        counts["reported_live_sides"] += mask.bit_count()
        counts["pull_both"] += int(len(choice.pull) == 2)
        for side, bit, name in ((1, 1, "bid"), (-1, 2, "ask")):
            if side in choice.pull:
                counts["pull_" + name] += 1
                counts["pull_requests" if mask & bit else "skip_post"] += 1
            if side in choice.widen:
                counts["widen_" + name] += 1
    return counts


def position_time(path):
    """Measure inventory until the recorded last exit fill against actual live quote times."""
    if path["failure"]:
        raise ValueError("unresolved position history")
    changes = defaultdict(Counter)
    for order in path["orders"]:
        changes[order["placed"]][order["side"]] += 1
        changes[order["end"]][order["side"]] -= 1
    for fill in path["fills"]:
        changes[fill["time"]]["lots"] += fill["lots"] * fill["side"]
    prior = path["start"]
    state, times = Counter(), Counter()
    for t, change in sorted(changes.items()):
        if state["lots"]:
            times["held_us"] += t - prior
            if not state[-1 if state["lots"] > 0 else 1]:
                times["no_exit_quote_us"] += t - prior
            if not (state[1] or state[-1]):
                times["held_without_quotes_us"] += t - prior
        state.update(change)
        prior = t
    if any(state.values()):
        raise ValueError("incomplete position or quote lifetime")
    return times


def returns_to_book(paths, decisions):
    """Track actual reposts after a pull request until the same funding interval ends."""
    waits = []
    requests = 0
    decisions = iter(decisions)
    row = next(decisions, None)
    for path in paths:
        posted = {side: sorted(o["placed"] for o in path["orders"] if o["side"] == side)
                  for side in (1, -1)}
        while row and row[0] < path["stop"]:
            t, _, mask, *values = row
            if t < path["start"]:
                raise ValueError("out-of-order decisions")
            for side, bit, pair in ((1, 1, values[:2]), (-1, 2, values[2:])):
                if mask & bit and max(pair) < 0:
                    requests += 1
                    i = bisect_right(posted[side], t)
                    if i < len(posted[side]):
                        waits.append(posted[side][i] - t)
            row = next(decisions, None)
    if row:
        raise ValueError("decision outside intervals")
    return requests, waits


def in_flight(paths, decisions, costs):
    """Split FIFO P&L by whether the opening lot filled during a model cancellation."""
    # Checks are on whole seconds. A cancel arrives within 500 ms travel + 500 ms block
    # wait, excluding trades in its arrival block. No replacement can post in that second.
    pulls = {(t, side) for t, _, mask, *v in decisions
             for side, bit, pair in ((1, 1, v[:2]), (-1, 2, v[2:])) if mask & bit and max(pair) < 0}
    out = Counter()
    for path in paths:
        orders = {1: [], -1: []}
        late_lots = 0
        for i, fill in enumerate(path["fills"]):
            side = fill["side"]
            late = fill["maker"] and (fill["time"] // SECOND * SECOND, side) in pulls
            late_lots += fill["lots"] if late else 0
            fee = costs["maker_fee_bps" if fill["maker"] else "taker_fee_bps"]
            cash = (fill["usd"] / fill["lots"]) * (-side - (fee + costs["slippage_bps"]) / BPS)
            orders[side].extend([(i, late, cash)] * fill["lots"])
        if late_lots != path["counts"].get("pull_late_lots", 0):
            raise ValueError("unreconciled cancellation fills")
        # With flat endpoints the nth buy matches the nth sell, regardless of which came first.
        for buy, sell in zip(orders[1], orders[-1], strict=True):
            entry, exit_fill = sorted((buy, sell))
            key = "late_entry" if entry[1] else "other_entry"
            out[key + "_lots"] += 1
            out[key + "_net_usd"] += entry[2] + exit_fill[2]
            out["late_exit_lots"] += int(exit_fill[1])
    return out


def review(folder=FOLDER):
    report = json.loads((Path(folder) / "summary.json").read_bytes())
    closed, checks, daily, waits = Counter(), Counter(), {}, []
    keep, late = Counter(), Counter()
    for d in DAYS:
        info = report["daily"][d]
        ledger = read_ledger(Path(folder) / f"{d}.json.gz", info["ledger_sha256"])
        paths = ledger["runs"][MAIN]
        score = totals([summarize(path) for path in paths])
        if score != info["summary"][MAIN]:
            raise ValueError(f"{d} ledger mismatch")
        if not score["scoreable"]:
            continue
        daily[d] = score["net_usd"]
        counts = activity(ledger["decisions"])
        for key in ("eligible_checks", "pull_bid", "pull_ask", "pull_both", "pull_requests",
                    "widen_bid", "widen_ask"):
            if counts[key] != score["counts"].get(key, 0):
                raise ValueError(f"{d} {key} mismatch")
        if d in GROUPS["comparison"]:
            checks.update(counts)
            requests, times = returns_to_book(paths, ledger["decisions"])
            if requests != counts["pull_requests"]:
                raise ValueError(f"{d} unaccounted withdrawals")
            waits.extend(times)
            late.update(in_flight(paths, ledger["decisions"], report["assumptions"]))
            for path in paths:
                checks.update(position_time(path))
                closed.update(pair_fills(path["fills"], report["assumptions"]))
                checks["maker_lots"] += sum(o["filled"] for o in path["orders"])
            if info["summary"]["keep_500"]["scoreable"]:
                for path in ledger["runs"]["keep_500"]:
                    keep.update(position_time(path))
    complete = all(day in daily for day in GROUPS["comparison"])
    comparison = report["groups"]["comparison"]["summary"]
    if complete:
        if not isclose(closed["resting_net_usd"] + closed["forced_net_usd"],
                       comparison[MAIN]["net_usd"], abs_tol=1e-9):
            raise ValueError("unreconciled net cash")
        if not isclose(late["late_entry_net_usd"] + late["other_entry_net_usd"],
                       comparison[MAIN]["net_usd"], abs_tol=1e-9):
            raise ValueError("unreconciled cancellation P&L")
        checks["reposted_same_interval"] = len(waits)
        if waits:
            checks["median_request_to_repost_us"] = float(np.median(waits))
    later = [d for d in DAYS if d not in GROUPS["comparison"]]
    same = paired(report["daily"], later, "keep_500")["matched_intervals"]
    fields = ("intervals", "turnover_usd", "net_usd", "net_bps", "both_share")
    return dict(complete_day_net_usdc=daily, incomplete=[d for d in DAYS if d not in daily],
                later_matched={k: {field: row[field] for field in fields} for k, row in same.items()},
                comparison_activity=dict(checks) if complete else None,
                comparison_in_flight=dict(late) if complete else None,
                comparison_keep_times=dict(keep) if comparison["keep_500"]["scoreable"] else None,
                comparison_closes=dict(closed) if complete else None)


if __name__ == "__main__":
    print(json.dumps(review(), indent=2))
