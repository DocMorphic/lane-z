"""Reconcile paired fills versus forced closes from the saved 500 ms ledgers."""

import json
from collections import Counter, deque
from math import isclose

from .data import BPS
from .tsla_v6 import REPORTS
from .tsla_v15 import read_ledger
from .tsla_v16 import summarize, totals


def pair_fills(fills, costs):
    """Match the oldest open lot first, prorating both legs' costs and any exit retries."""
    opened, result = deque(), Counter()
    for f in fills:
        side, lots = f["side"], f["lots"]
        value = f["usd"] / lots
        kind = "resting" if f["maker"] else "forced"
        fee = costs["maker_fee_bps" if f["maker"] else "taker_fee_bps"]
        cost = value * (costs["slippage_bps"] + fee) / BPS
        while lots and opened and opened[0][0] != side:
            _, available, entry, entry_cost = opened.popleft()
            matched = min(available, lots)
            gross = matched * side * (entry - value)
            result[kind + "_lots"] += matched
            result[kind + "_gross_usd"] += gross
            result[kind + "_net_usd"] += gross - matched * (entry_cost + cost)
            lots -= matched
            if matched < available:
                opened.appendleft((-side, available - matched, entry, entry_cost))
        if not f["maker"] and (lots or opened):
            raise ValueError("forced exit must close the exact position")
        if lots:
            opened.append((side, lots, value, cost))
    if opened:
        raise ValueError("unclosed lots")
    return result


def review(folder):
    report = json.loads((folder / "summary.json").read_bytes())
    summary = Counter()
    scored, skipped = [], []
    for day, row in report["daily"].items():
        ledger = read_ledger(folder / f"{day}.json.gz", row["ledger_sha256"])
        paths = [summarize(p) for p in ledger]
        result = totals(paths)
        if result != row["summary"]["base_500"] or paths != row["intervals"]["base_500"]:
            raise ValueError(f"{day} summary disagrees with ledger")
        if not result["scoreable"]:
            skipped.append(day)
            continue
        matched = Counter()
        for p in ledger:
            matched.update(pair_fills(p["fills"], report["assumptions"]))
        for key in ("gross_usd", "net_usd"):
            if not isclose(result[key], matched["resting_" + key] + matched["forced_" + key], abs_tol=1e-9):
                raise ValueError(f"{day} profit mismatch")
        if 2 * (matched["resting_lots"] + matched["forced_lots"]) != sum(
                f["lots"] for p in ledger for f in p["fills"]):
            raise ValueError(f"{day} volume mismatch")
        scored.append(day)
        summary.update(matched)
    return dict(scored=scored, skipped=skipped, paired=summary)


if __name__ == "__main__":
    for name in ("tsla-v16", "tsla-v16-supplement"):
        print(name, json.dumps(review(REPORTS / name), indent=2))
