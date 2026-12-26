"""Offline TSLA pullback replay, fixed controls and all-period paper decision."""

import argparse
import hashlib
import json
from copy import copy
from dataclasses import asdict, dataclass
from functools import partial
from pathlib import Path

from .data import Book
from .tsla_cadence import window_bounds
from .tsla_execution import SYMBOL
from .tsla_v4 import EXEC
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_replay import LocalQuotes
from .tsla_v11 import GROUPS as CONTROLS, PAPER_BALANCE, frozen, inputs, pack_phase, summary
from .tsla_v11_clock import resolve
from .tsla_v11_replay import replay
from .tsla_v11_v1 import PHASES, trace_summary
from .tsla_v13_days import WEEKS, load_day
from .tsla_v13_order import DELAYS, TimedBook
from .tsla_v13_signal import setups


RESERVED = {"apr20": WEEKS[0], "may04": WEEKS[1]}
GROUPS = {**CONTROLS, **RESERVED}
PRIOR = {
    "regular": "cf5665dea1799e4c037d1eb69b23a69f3cda2db4908a542be05b7617b65f651d",
    "june": "1ab3dd4a2d1648dc40e5d4e1c2985855cea315032ad0a3d8fc7241277dfbd8a5",
    "may11": "d0e2532726897ed52ef6ccf7d1cef9f069dd858f7c245b62ce27a2f1d8d54c12",
    "may18": "3f2a6860bce0e2583cbff315f1084e57b488465046eeebfc6c2d684912d39f92",
}
MIN_TRADES = 10


@dataclass(frozen=True)
class Rule:
    hold_s: int = 600
    cushion_bps: int = 5
    direction: int = 1
    refresh: bool = False
    skip: int = 0


CASES = {
    "base": Rule(), "refresh": Rule(refresh=True), "extra": Rule(skip=1),
    "tight": Rule(cushion_bps=2), "short_hold": Rule(hold_s=180), "opposite": Rule(direction=-1),
}


def decisions(rows, capture, bounds, phase):
    warm, start, stop, _ = bounds
    local = capture.receipts({SYMBOL: rows[SYMBOL]}, warm, phase or 0, "median" if phase is None else "trace")
    book = Book.observed(local[SYMBOL])
    signals, counts = setups(book, start, stop)
    return LocalQuotes(book), signals, counts


def evaluate(states, prints, blocks, phases, flat_by, *, cases=CASES):
    """Share only immutable input tapes. Each portfolio has separate inventory and failure state."""
    books, runs, trace, failures = {}, {}, {}, {}
    for phase, (local, signals, _) in phases.items():
        for speed in DELAYS:
            for name, rule in cases.items():
                if phase is not None and name != "base":
                    continue
                key = speed, rule.refresh, rule.skip
                if key not in books:
                    books[key] = TimedBook(states, prints, blocks, outbound_ms=speed,
                                           refresh=rule.refresh, skip_blocks=rule.skip)
                book = copy(books[key])
                orders = [(s.decision, s.side * rule.direction) for s in signals]
                result = replay(book, local, orders, hold_s=rule.hold_s, flat_by=flat_by,
                                entry_limit_bps=rule.cushion_bps)
                label = f"{name}_{speed}"
                if book.failed:
                    if not result["failure"]:
                        raise ValueError("unreported clock failure")
                    failures[f"{label}_{phase}"] = book.failed
                if book.missing_refresh:
                    if not result["failure"]:
                        raise ValueError("unreported book failure")
                    result["failure"] += "_missing_refresh"
                if phase is None:
                    runs[label] = result
                else:
                    trace.setdefault(str(speed), []).append(pack_phase(result))
    return runs, trace, failures


def session(day, root, group, capture, download):
    if group in RESERVED:
        data = load_day(root, day)
    else:
        data, _ = inputs(root, day, capture)
        prior = frozen(REPORTS / f"tsla-v11-{group}.json", PRIOR[group])
        if prior["by_day"][day]["inputs"] != data[-1] or prior["recording"] != capture.audit:
            raise ValueError("control inputs changed")
    rows, states, prints, blocks, source = data
    bounds = window_bounds(day, "regular")
    phases = {i: decisions(rows, capture, bounds, i) for i in (None, *PHASES)}
    checks = []
    for _ in range(10):
        runs, trace, failures = evaluate(states, prints, blocks, phases, bounds[2])
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("block clock repair failed to converge")
    _, signals, counts = phases[None]
    return {
        "inputs": source, "clock_checks": checks, "filter_counts": counts,
        "signals": [asdict(s) for s in signals], "trace": trace,
        "runs": {k: {**summary([r]), "trades": r["trades"]} for k, r in runs.items()},
    }, runs


def grade(base, extra, refresh, timing, cash):
    """Report each condition. No replacing the main rule with a good-looking control."""
    complete = (all(r["scoreable"] for r in (base, extra, refresh))
                and timing["scoreable"] == len(PHASES))
    checks = {"complete": complete, "trade_count": base["round_trips"] >= MIN_TRADES}
    for key, source, field in (
        ("base", base, "net_usd"), ("double_slippage", base, "net_at_1bp_slippage_usd"),
        ("without_best_day", base, "net_without_best_day_usd"), ("extra_block", extra, "net_usd"),
        ("refreshed_book", refresh, "net_usd"), ("median_timing", timing, "median_net_usd"),
    ):
        checks[key] = source[field] > cash if field in source else None
    return {"passed": all(checks.values()), "checks": checks}


def period(root, group, capture, workers, download):
    worker = partial(session, root=root, group=group, capture=capture, download=download)
    days = GROUPS[group]
    results = parallel(worker, days, workers)
    if tuple(results) != days:
        raise ValueError("missing or reordered sessions")
    daily = {day: r for day, (r, _) in results.items()}
    keys = [f"{name}_{speed}" for speed in DELAYS for name in CASES]
    totals = {k: summary([paths[k] for _, paths in results.values()]) for k in keys}
    calendar = len(days) if group == "regular" else 7
    cash = PAPER_BALANCE * (1.04 ** (calendar / 365) - 1)
    timing = {str(d): trace_summary([r["trace"][str(d)] for r in daily.values()], cash) for d in DELAYS}
    checks = {d: grade(totals["base_" + d], totals["extra_" + d], totals["refresh_" + d], t, cash)
              for d, t in timing.items()}
    return {"group": group, "reserved": group in RESERVED, "days": days, "calendar_days": calendar,
            "cash_usd": cash, "summary": totals, "timing": timing, "grades": checks}, daily


def verdict(groups):
    if set(groups) != set(GROUPS):
        raise ValueError("need every control and reserved week")
    passed = all(groups[g]["grades"][str(d)]["passed"] for g in RESERVED for d in DELAYS)
    return "needs_finer_confirmation" if passed else "failed"


def save(path, data):
    raw = (json.dumps(data, indent=2, allow_nan=False) + "\n").encode()
    with path.open("xb") as stream:
        stream.write(raw)
    return hashlib.sha256(raw).hexdigest()


def study(root, output, workers=1, download=False):
    capture = recordings(root)[MEDIAN]
    prior = frozen(REPORTS / "tsla-v11-regular.json", PRIOR["regular"])
    if capture.audit != prior["recording"]:
        raise ValueError("changed delay recording")
    output.mkdir(parents=True, exist_ok=False)
    groups = {}
    for group in GROUPS:
        stats, daily = period(root, group, capture, workers, download)
        stats["ledger_sha256"] = save(output / f"{group}.json", {
            "mode": "paper_only_archive_replay", "group": group, "by_day": daily})
        groups[group] = stats
        print(group, "replayed", len(daily), "days", flush=True)
    decision = verdict(groups)
    save(output / "summary.json", {
        "mode": "paper_only_archive_replay", "symbol": "xyz:TSLA", "decision": decision,
        "assumptions": {"balance_usd": PAPER_BALANCE, "order_usd": EXEC.notional_usd,
                        "fee_bps": EXEC.fee_bps, "slippage_bps": EXEC.slippage_bps,
                        "delays_ms": DELAYS, "phases": PHASES, "minimum_trades": MIN_TRADES,
                        "cases": {k: asdict(v) for k, v in CASES.items()}},
        "recording": capture.audit, "groups": groups,
    })
    print("Paper decision", decision)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve public clock evidence for missing blocks")
    parser.add_argument("--output-dir", type=Path, required=True, help="new directory for the six ledgers and summary")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output directory")
    study(args.root, args.output_dir, args.workers, args.download)


if __name__ == "__main__":
    main()
