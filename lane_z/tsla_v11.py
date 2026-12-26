"""Frozen V11 minute reversal. Archived paper data only. No account or order clients."""

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import asdict
from functools import partial
from pathlib import Path
from statistics import median

import numpy as np

from .data import BPS, Book
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_events import polling_signals
from .tsla_execution import SYMBOL, published_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC
from .tsla_v6 import REPORTS, load_day as tardis_day
from .tsla_v7_jitter import SEEDS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v9_audit import CHECK_SHA256
from .tsla_v10_days import DAYS as JUNE, load_day as june_day
from .tsla_v10_gaps import FIRST, GapBook
from .tsla_v10_replay import LocalQuotes
from .tsla_v11_days import WEEKS, load_day as may_day
from .tsla_v11_replay import replay
from .tsla_v11_signal import entries, local_quotes, receipt_order, shocks


GROUPS = {"regular": TARDIS_CHECK, "june": JUNE, "may11": WEEKS[0], "may18": WEEKS[1]}
DELAYS = (250, 500)
PAPER_BALANCE = 200
MIN_TRADES = 20
CASES = {
    # input, time after actual entry fill in seconds, extra block count
    "v11": ("reversal", 180, 0), "short_hold": ("reversal", 30, 0),
    "long_hold": ("reversal", 300, 0), "follow": ("follow", 180, 0),
    "price_only": ("price_only", 180, 0), "extra": ("reversal", 180, 1),
    "v1_long": ("v1", 180, 0),
}


def frozen(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"{path.name} changed")
    return json.loads(raw)


def inputs(root, day, capture):
    if day in TARDIS_CHECK:
        base = root / "tsla-next"
        data = tardis_day(root, base / "v5-new/clock", base / "v6/aws", root / "tsla-fresh-cryptohft", day)
        previous = frozen(REPORTS / "tsla-v9-check.json", CHECK_SHA256)
        if (previous["by_day"][day]["windows"]["regular"]["inputs"] != data[-1]
                or previous["recordings"][MEDIAN] != capture.audit):
            raise ValueError("unmatched V9 inputs")
        _, model, _ = published_model(frozen(Path("results/tsla-execution-500ms.json"), TSLA_MODEL_SHA256))
        return data, model
    if day in JUNE:
        data = june_day(root, day)
        previous = frozen(REPORTS / "tsla-v10-days.json", FIRST)
        if data[-1] != previous["by_day"][day]["regular"]["inputs"] or previous["recording"] != capture.audit:
            raise ValueError("unmatched V10 inputs")
        return data, None
    return may_day(root, day), None


def summary(paths):
    """No pooling of incomplete or unknown order outcomes."""
    counts = Counter()
    for path in paths:
        counts.update(path["counts"])
    trades = [t for path in paths for t in path["trades"]]
    failures = [p["failure"] for p in paths if p["failure"]]
    result = {"scoreable": not failures, "failures": failures, "counts": dict(counts), "round_trips": len(trades)}
    if failures:
        return result
    money = {k: sum(t[k] for t in trades) for k in (
        "entry_usd", "exit_usd", "gross_usd", "fees_usd", "slippage_usd", "net_usd")}
    profits = [t["net_usd"] for t in trades]
    daily = [sum(t["net_usd"] for t in p["trades"]) for p in paths]
    equity = np.r_[0., np.cumsum(profits)]
    result.update(
        **money, wins=sum(p > 0 for p in profits), positive_days=sum(p > 0 for p in daily),
        losing_days=sum(p < 0 for p in daily), flat_days=sum(not p["trades"] for p in paths),
        drawdown_closed_usd=float(np.max(np.maximum.accumulate(equity) - equity)),
        net_at_1bp_slippage_usd=money["gross_usd"] - money["fees_usd"] - (money["entry_usd"] + money["exit_usd"]) / BPS,
        net_at_10x_fees_usd=money["net_usd"] - 9 * money["fees_usd"],
        net_without_best_trade_usd=money["net_usd"] - max(profits, default=0),
        net_without_best_day_usd=money["net_usd"] - max(daily),
    )
    return result


def pack_phase(path):
    stats = summary([path])
    return {k: stats[k] for k in ("scoreable", "failures", "round_trips", "net_usd") if k in stats}


def signals(day, rows, tape, bounds, capture, model, phase):
    source = rows if phase is None and model is not None else {SYMBOL: rows[SYMBOL]}
    local, delayed = local_quotes(capture, source, tape, bounds[0], phase)
    book = Book.observed(local[SYMBOL])
    decisions = shocks(book, delayed, *bounds[1:3])
    orders = entries(decisions)
    if phase is None and model is not None:
        v1 = polling_signals(day, local, model, EXEC, *bounds[:3])
        orders["v1"] = list(zip(v1.times, v1.direction, strict=True))
    return LocalQuotes(book), orders, decisions


def evaluate(day, data, capture, model, blocks):
    rows, states, prints, _, _ = data
    bounds = window_bounds(day, "regular")
    tape = receipt_order(prints)
    failures, runs = {}, {}
    trace = {str(d): [] for d in DELAYS}
    for phase in (None, *range(SEEDS)):
        local, orders, decisions = signals(day, rows, tape, bounds, capture, model, phase)
        if phase is None:
            record = {"shocks": [asdict(t) for t in decisions],
                      "signals": {k: len(v) for k, v in orders.items()}}
        for name, (source, hold, skip) in CASES.items():
            if source not in orders or (phase is not None and name != "v11"):
                continue
            for speed in DELAYS:
                key = f"{name}_{speed}"
                book = GapBook(states, prints, blocks, outbound_ms=speed, skip_blocks=skip)
                path = replay(book, local, orders[source], hold_s=hold, flat_by=bounds[2])
                if book.failed:
                    if not path["failure"]:
                        raise ValueError("unreported unknown order")
                    failures[key if phase is None else f"{key}_phase_{phase}"] = book.failed
                if phase is None:
                    runs[key] = path
                else:
                    trace[str(speed)].append(pack_phase(path))
    return record, runs, trace, failures


def session(day, root, capture, download):
    from .tsla_v11_clock import resolve

    data, model = inputs(root, day, capture)
    blocks = data[3]
    checks = []
    for _ in range(10):
        record, runs, trace, failures = evaluate(day, data, capture, model, blocks)
        if not failures:
            break
        updated, audit = resolve(root, blocks, data[-1]["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("unresolved clock repair loop")
    record.update(inputs=data[-1], clock_checks=checks, trace=trace, runs={})
    for key, path in runs.items():
        stats = summary([path])
        # Every portfolio contains its own submitted order counts. Save the
        # individual trade ledger for fixed clocks, never as independent trials.
        record["runs"][key] = {**stats, "trades": path["trades"]}
    return record, runs


def trace_summary(periods, cash):
    """Keep the same phase across dates. Each group uses its actual number of days."""
    if any(len(period) != SEEDS for period in periods):
        raise ValueError("incomplete timing phases")
    paths = []
    for rows in zip(*periods, strict=True):
        if all(r["scoreable"] for r in rows):
            paths.append(sum(r["net_usd"] for r in rows))
    stats = {"paths": SEEDS, "scoreable": len(paths)}
    if len(paths) == SEEDS:
        stats.update(positive=sum(p > 0 for p in paths), beat_cash=sum(p > cash for p in paths),
                     min_net_usd=min(paths), median_net_usd=median(paths), max_net_usd=max(paths))
    return stats


def passed(base, extra, trace, cash):
    return bool(base["scoreable"] and extra["scoreable"] and trace["scoreable"] == SEEDS
                and base["round_trips"] >= MIN_TRADES and trace["median_net_usd"] > 0
                and min(base["net_usd"], base["net_at_1bp_slippage_usd"],
                        base["net_without_best_day_usd"], extra["net_usd"]) > cash)


def study(root, group, workers=1, download=False):
    dates = GROUPS[group]
    capture = recordings(root)[MEDIAN]
    worker = partial(session, root=root, capture=capture, download=download)
    results = parallel(worker, dates, workers)
    days = {day: r for day, (r, _) in results.items()}
    combined = {k: summary([paths[k] for _, paths in results.values()]) for k in results[dates[0]][1]}
    calendar = 3 if group == "regular" else 7
    cash = PAPER_BALANCE * (1.04 ** (calendar / 365) - 1)
    timing = {str(d): trace_summary([r["trace"][str(d)] for r in days.values()], cash) for d in DELAYS}
    gates = {str(d): passed(combined[f"v11_{d}"], combined[f"extra_{d}"], timing[str(d)], cash)
             for d in DELAYS} if group.startswith("may") else None
    return {
        "mode": "paper_only_archive_replay", "symbol": "xyz:TSLA", "group": group,
        "recording": capture.audit, "v1_model_sha256": TSLA_MODEL_SHA256 if group == "regular" else None,
        "entry_notional_usd": EXEC.notional_usd, "fee_bps": EXEC.fee_bps, "slippage_bps": EXEC.slippage_bps,
        "paper_balance_usd": PAPER_BALANCE, "calendar_days": calendar, "cash_usd": cash,
        "weekly_checks": gates, "summary": combined, "timing": timing, "by_day": days,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--group", required=True, choices=GROUPS)
    parser.add_argument("--download", action="store_true", help="fetch public block evidence for missing matches")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    data = study(args.root, args.group, args.workers, args.download)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
