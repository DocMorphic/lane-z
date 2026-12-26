"""Exploratory one-second wide quotes on later dates and a trade-print cross-check."""

import argparse
from collections import Counter
from functools import partial
from pathlib import Path

from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_execution import SYMBOL
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_replay import LocalQuotes
from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v15 import CASH, observe, save_ledger
from .tsla_v16 import totals
from .tsla_v17 import replay_cases
from .tsla_v18 import DAYS, GROUPS, MODEL, market
from .tsla_v18_wide import alternate, wide


WIDE = MODEL.parent / "wide"
HASH = "5065deeb32bb3943189f7b7b381125d7461d87084b3ab59aa3280abc9d42908f"


def session(day, root, capture, download):
    data = market(root, day, capture)
    rows, states, prints, blocks, source = data
    _, start, stop, _ = window_bounds(day, "regular")
    local = LocalQuotes(observe(rows[SYMBOL], capture, start))
    audit = {}
    if day in TARDIS_CHECK:
        other = alternate(root, day, capture)[2]

        def events(trades):
            return Counter((p.venue, p.side, p.price, p.lots) for p in trades if start <= p.venue < stop)

        a, b = events(prints), events(other)
        audit = dict(original=a.total(), alternate=b.total(), identical=(a & b).total())
        data = rows, states, other, blocks, source
    delays = (500, 1000) if audit else (1000,)
    cases = {f"wide_{ms}": (ms, {}, {"choose": wide}) for ms in delays}
    intervals, runs, checks = replay_cases(root, data, local, start, stop, cases, tuple(cases), download)
    print(day, "finished", flush=True)
    return dict(trade_comparison=audit, intervals=intervals, clock_checks=checks, ledger=runs,
                summary={k: totals(parts) for k, parts in intervals.items()})


def evaluate(daily):
    if tuple(daily) != DAYS:
        raise ValueError("unexpected dates")
    group_results = {}
    for name, days in GROUPS.items():
        key = "trades_only" if name == "comparison" else name
        group_results[key] = {case: totals([p for d in days for p in daily[d]["intervals"][case]])
                              for case in daily[days[0]]["intervals"]}
    later = [row["summary"]["wide_1000"] for d, row in daily.items() if d not in TARDIS_CHECK]
    return dict(groups=group_results, complete=sum(r["scoreable"] for r in later),
                beats_cash=sum(r.get("net_usd", 0) > CASH for r in later),
                double_beats_cash=sum(r.get("net_double_usd", 0) > CASH for r in later))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public clock evidence only")
    args = parser.parse_args()
    output = args.output_dir
    if output.exists():
        parser.error("use an unused output path")
    frozen(WIDE / "summary.json", HASH)
    worker = partial(session, root=args.root, capture=recordings(args.root)[MEDIAN], download=args.download)
    daily = parallel(worker, DAYS, args.workers)
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", dict(mode="paper_only_archive_replay", version=18, exploratory=True,
         symbol="xyz:TSLA", wide_sha256=HASH, daily=daily, **evaluate(daily)))


if __name__ == "__main__":
    main()
