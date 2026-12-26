"""Rebuild V14 weekly results from published ledgers, offline. Never pool overlapping dates."""

import argparse
import json
from pathlib import Path

from .tsla_v6 import REPORTS
from .tsla_v11 import frozen
from .tsla_v13_order import DELAYS
from .tsla_v14 import MODE, period, verdict
from .tsla_v14_attribution import summarize
from .tsla_v14_days import DIGEST, FINE, GROUPS, MANIFEST, REFERENCES, RESERVED, WEEKLY


def review(folder):
    report = json.loads((folder / "summary.json").read_bytes())
    groups = report["groups"]
    if (report["mode"] != MODE or report["version"] != 14 or report["decision"] != verdict(groups)
            or report["additional_inputs_sha256"] != DIGEST):
        raise ValueError("unexpected V14 paper results")
    frozen(MANIFEST, DIGEST)
    daily = {}
    for group, stats in groups.items():
        digest = stats["ledger_sha256"]
        ledger = frozen(folder / f"{group}.json", digest)
        if ledger["group"] != group or ledger["mode"] != MODE or ledger["version"] != 14:
            raise ValueError("unexpected V14 ledger")
        days = ledger["by_day"]
        if dict(period(group, days), ledger_sha256=digest) != stats:
            raise ValueError("period totals disagree with the ledger")
        daily[group] = days
    return report, daily


def combine(daily, groups, speed):
    dates = [day for g in groups for day in daily[g]]
    if not dates or len(dates) != len(set(dates)):
        raise ValueError("need non-overlapping dates")
    days = [row for g in groups for row in daily[g].values()]
    paths = [r["runs"][f"base_{speed}"] for r in days]
    if not all(p["scoreable"] for p in paths):
        return {"scoreable": False}
    trades = [t for p in paths for t in p["trades"]]
    result = {k: sum(t[k] for t in trades) for k in ("gross_usd", "fees_usd", "slippage_usd", "net_usd")}
    return dict(result, scoreable=True, sessions=len(days), fills=len(trades),
                orders=sum(p["counts"]["entry_orders"] for p in paths),
                marks=summarize([m for r in days for m in r["marks"][str(speed)]]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=REPORTS / "tsla-v14")
    parser.add_argument("--json", action="store_true", help="show costs and attribution by price source")
    args = parser.parse_args()
    report, daily = review(args.folder)
    sets = {"Binance": REFERENCES, "Bybit": RESERVED, "five_weeks": WEEKLY, **{g: [g] for g in FINE}}
    totals = {name: {d: combine(daily, groups, d) for d in DELAYS} for name, groups in sets.items()}
    if args.json:
        print(json.dumps(totals, allow_nan=False, indent=2))
        return
    print("TSLA historical paper replay | net USDC")
    print("Reference      Period           Cash     500 ms   1,000 ms   2,000 ms")
    for g in GROUPS:
        info = report["groups"][g]
        label = "Three dates" if g in FINE else info["days"][0]
        print(f"{info['reference']:<15}{label:<13}{info['cash_usd']:+8.4f}", end="")
        for d in DELAYS:
            item = info["summary"][f"base_{d}"]
            print(f"{item['net_usd']:+11.4f}" if item["scoreable"] else "    unknown", end="")
        print()
    print("Five weeks only | three-date controls excluded")
    for d, t in totals["five_weeks"].items():
        if not t["scoreable"]:
            print(d, "ms | incomplete")
            continue
        print(f"{d} ms | filled {t['fills']}/{t['orders']} | gross {t['gross_usd']:+.4f}"
              f" | fees {t['fees_usd']:.4f} | slippage {t['slippage_usd']:.4f} | net {t['net_usd']:+.4f}")
    print("Strategy assessment |", report["decision"])


if __name__ == "__main__":
    main()
