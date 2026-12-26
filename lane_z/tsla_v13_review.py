"""Read the V13 paper reports offline and explain changes at slower order speeds."""

import argparse
import json
from math import isclose
from pathlib import Path

from .tsla_v6 import REPORTS
from .tsla_v11 import frozen
from .tsla_v13 import DELAYS, GROUPS, RESERVED, verdict


def _index(rows, key):
    orders = {}
    for daily in rows:
        path = daily["runs"][key]
        if not path["scoreable"]:
            return None
        for trade in path["trades"]:
            decision = trade["decision"]
            if decision in orders:
                raise ValueError("two trades for one decision")
            orders[decision] = trade
    return orders


def attribute(rows, alternative):
    """Match only identical decisions with equal size. Attribute the rest separately."""
    before, after = (_index(rows, k) for k in ("base_500", alternative))
    if before is None or after is None:
        return {"scoreable": False}
    common = before.keys() & after.keys()
    if any(before[t]["side"] != after[t]["side"] for t in common):
        raise ValueError("comparison changes the direction of a shared signal")
    paired = sorted(t for t in common if before[t]["entry_lots"] == after[t]["entry_lots"])
    entry = exit_move = cost = 0.0
    for t in paired:
        left, right = before[t], after[t]
        entry += left["side"] * (left["entry_usd"] - right["entry_usd"])
        exit_move += left["side"] * (right["exit_usd"] - left["exit_usd"])
        cost += sum(left[k] - right[k] for k in ("fees_usd", "slippage_usd"))

    def net(ledger, keys):
        return sum(ledger[t]["net_usd"] for t in sorted(keys))

    others = net(after, after.keys() - paired) - net(before, before.keys() - paired)
    delta = net(after, after) - net(before, before)
    if not isclose(entry + exit_move + cost + others, delta, abs_tol=1e-8):
        raise ValueError("attribution does not reconcile to the two portfolios")
    return {
        "scoreable": True, "equal_size": len(paired), "different_size": len(common) - len(paired),
        "only_500": len(before) - len(common), "only_alternative": len(after) - len(common),
        "matched_500_usd": net(before, paired), "matched_alternative_usd": net(after, paired),
        "entry_delta_usd": entry, "exit_delta_usd": exit_move, "cost_delta_usd": cost,
        "other_trades_delta_usd": others, "total_delta_usd": delta,
    }


def review(folder):
    report = json.loads((folder / "summary.json").read_bytes())
    groups = report["groups"]
    if report["mode"] != "paper_only_archive_replay" or verdict(groups) != report["decision"]:
        raise ValueError("expected complete V13 paper results")
    periods = {}
    for name, info in groups.items():
        data = frozen(folder / f"{name}.json", info["ledger_sha256"])
        if (tuple(data["by_day"]) != GROUPS[name] or data["group"] != name or data["mode"] != report["mode"]
                or info["reserved"] != (name in RESERVED)):
            raise ValueError("unexpected ledger or calendar")
        periods[name] = list(data["by_day"].values())
    sets = {"reserved": RESERVED, "all": GROUPS}
    comparison = {}
    for label, days in sets.items():
        rows = [r for g in days for r in periods[g]]
        comparison[label] = {case: attribute(rows, case) for case in ("base_1000", "base_2000", "refresh_500")}
    return report, comparison


def dollars(stats, field="net_usd"):
    return f"{stats[field]:+.4f}" if field in stats else "unknown"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=REPORTS / "tsla-v13")
    parser.add_argument("--json", action="store_true", help="print the exact profit attribution")
    args = parser.parse_args()
    report, attribution = review(args.folder)
    if args.json:
        print(json.dumps(attribution, allow_nan=False, indent=2))
        return
    print("TSLA historical paper replay | net USDC")
    print("Sample              Cash     500 ms   1,000 ms   2,000 ms")
    for group in (*RESERVED, *(k for k in GROUPS if k not in RESERVED)):
        g = report["groups"][group]
        label = "Three dates" if group == "regular" else g["days"][0]
        print(f"{label:<14}{g['cash_usd']:+10.4f}", end="")
        print("".join(f"{dollars(g['summary'][f'base_{d}']):>11}" for d in DELAYS))
    print("Reserved weeks | both weeks combined, net USDC")
    for d in DELAYS:
        stats = [report["groups"][g]["summary"][f"base_{d}"] for g in RESERVED]
        if not all(s["scoreable"] for s in stats):
            print(f"{d} ms | incomplete")
            continue
        print(f"{d} ms | trades {sum(s['round_trips'] for s in stats)}"
              f" | before fees and slippage {sum(s['gross_usd'] for s in stats):+.4f}"
              f" | net {sum(s['net_usd'] for s in stats):+.4f}")
    print("Reserved weeks | paired with 500 ms")
    for k, item in attribution["reserved"].items():
        if not item["scoreable"]:
            print(k, "incomplete")
            continue
        print(k, "| matched", item["equal_size"], "| entry", dollars(item, "entry_delta_usd"),
              "| exit", dollars(item, "exit_delta_usd"), "| costs", dollars(item, "cost_delta_usd"),
              "| other trades", dollars(item, "other_trades_delta_usd"), "| total", dollars(item, "total_delta_usd"))
    print("Strategy assessment |", report["decision"])


if __name__ == "__main__":
    main()
