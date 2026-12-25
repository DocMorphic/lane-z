"""Offline TSLA spread experiment on archived orders, quotes, trades and block clocks."""

import argparse
import hashlib
import json
from collections import Counter
from functools import partial
from pathlib import Path

import numpy as np

from .data import BPS, Book
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_execution import SYMBOL
from .tsla_passive import MAKER_FEE_BPS
from .tsla_v4 import EXEC
from .tsla_v6 import REPORTS, load_day
from .tsla_v7_jitter import SEEDS
from .tsla_v8 import aggregate
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v9_audit import CHECK_SHA256
from .tsla_v10_order import ACK_MS, MakerBook
from .tsla_v10_replay import LocalQuotes, run, signals


CASES = {
    "base": {}, "strict": {"through_only": True}, "cancel": {"include_cancel": True},
    "extra": {"skip_blocks": 1}, "ioc": {},
}
DELAYS = (250, 500)
GROUPS = ("regular", "windows", "days", "trace")


def total(runs):
    """Keep unknowns in the denominator. No aggregate profit on a truncated path."""
    counts = sum((Counter(r["counts"]) for r in runs), Counter())
    trades = [t for r in runs for t in r["trades"]]
    result = {
        "scoreable": all(r["failure"] is None for r in runs),
        "failures": [r["failure"] for r in runs if r["failure"]],
        "counts": dict(counts), "round_trips": len(trades),
        "placements": sum(counts[k] for k in ("entry_orders", "exit_orders", "ioc_orders")),
    }
    if not result["scoreable"]:
        return result
    money = {k: sum(t[k] for t in trades) for k in (
        "entry_usd", "maker_exit_usd", "taker_exit_usd", "gross_usd", "fees_usd", "slippage_usd", "net_usd")}
    turnover = money["entry_usd"] + money["maker_exit_usd"] + money["taker_exit_usd"]
    days = [sum(t["net_usd"] for t in r["trades"]) for r in runs]
    passive = [t for t in trades if t["passive_exit_lots"] == t["entry_lots"]]
    mixed = [t for t in trades if 0 < t["passive_exit_lots"] < t["entry_lots"]]
    result.update(
        **money, turnover_usd=turnover, positive_days=sum(p > 0 for p in days),
        wins=sum(t["net_usd"] > 0 for t in trades), passive_closes=len(passive), mixed_closes=len(mixed),
        net_passive_closes_usd=sum(t["net_usd"] for t in passive),
        net_with_ioc_usd=sum(t["net_usd"] for t in trades if t["taker_exit_usd"]),
        net_at_1bp_slippage_usd=money["gross_usd"] - money["fees_usd"] - turnover / BPS,
        net_at_10x_fees_usd=money["net_usd"] - 9 * money["fees_usd"],
        net_without_best_trade_usd=money["net_usd"] - max((t["net_usd"] for t in trades), default=0),
        net_without_best_day_usd=money["net_usd"] - max(days),
        small_entries=sum(t["entry_usd"] < EXEC.min_order_usd for t in trades),
        hold_ms_median=float(np.median([(t["exit_time"] - t["first_fill"]) / 1000 for t in trades]))
        if trades else None,
    )
    return result


def evaluate(data, bounds, capture, phase=None):
    rows, states, prints, blocks, _ = data
    used = {s: rows[s] for s in (SYMBOL, BN_SYMBOL) if s in rows}
    local = capture.receipts(used, bounds[0], phase or 0, "median" if phase is None else "trace")
    books = {k: Book.observed(q) for k, q in local.items()}
    quotes = LocalQuotes(books[SYMBOL])
    all_quotes = signals(books, bounds, states[-1].venue)
    variants = {"hl": all_quotes}
    if BN_SYMBOL in books:
        variants["v10"] = [q for q in all_quotes if q.calm]
    runs = {}
    for delay in DELAYS:
        for case, options in CASES.items():
            if phase is not None and case != "base":
                continue
            book = MakerBook(states, prints, blocks, outbound_ms=delay, **options)
            for name, candidates in variants.items():
                key = f"{name}_{delay}_{case}"
                runs[key] = run(book, quotes, candidates, passive=case != "ioc")
    return runs, {name: len(candidates) for name, candidates in variants.items()}


def session(day, root, group, capture):
    if group == "windows":
        from .tsla_v10_windows import load_windows
        windows = load_windows(root, day)
    else:
        if group == "days":
            from .tsla_v10_days import load_day as archive_day
            data = archive_day(root, day)
        else:
            base = root / "tsla-next"
            data = load_day(root, base / "v5-new/clock", base / "v6/aws", root / "tsla-fresh-cryptohft", day)
            # Pair this comparison with V9's feeds and published V1 control.
            raw = (REPORTS / "tsla-v9-check.json").read_bytes()
            if hashlib.sha256(raw).hexdigest() != CHECK_SHA256:
                raise ValueError("unexpected V9 reference")
            prior = json.loads(raw)
            if (prior["by_day"][day]["windows"]["regular"]["inputs"] != data[-1]
                    or prior["recordings"][MEDIAN] != capture.audit):
                raise ValueError("unexpected market or delay recording")
        windows = {"regular": (data, window_bounds(day, "regular"))}

    records = {}
    for key, (tape, bounds) in windows.items():
        record = records[key] = {"inputs": tape[-1]}
        if group == "trace":
            record["runs"] = {}
            for phase in range(SEEDS):
                outputs, _ = evaluate(tape, bounds, capture, phase)
                for case, path in outputs.items():
                    r = total([path])
                    fields = ("scoreable", "failures", "round_trips", "placements", "net_usd",
                              "net_at_1bp_slippage_usd")
                    record["runs"].setdefault(case, []).append({k: r[k] for k in fields if k in r})
        else:
            record["runs"], record["signals"] = evaluate(tape, bounds, capture)
    return records


def study(group, root, workers=1):
    if group not in GROUPS:
        raise ValueError("unknown archive group")
    days = TARDIS_CHECK
    if group == "days":
        from .tsla_v10_days import DAYS
        days = DAYS
    capture = recordings(root)[MEDIAN]
    worker = partial(session, root=root, group=group, capture=capture)
    daily = parallel(worker, days, workers)
    summary = {}
    for window in daily[days[0]]:
        periods = {d: r[window] for d, r in daily.items()}
        cases = periods[days[0]]["runs"]
        if group == "trace":
            summary[window] = aggregate(periods, cases)
        else:
            summary[window] = {}
            for case in cases:
                runs = [p["runs"][case] for p in periods.values()]
                summary[window][case] = total(runs)
                for row in runs:
                    # Keep individual trades only for the baseline policies.
                    stats = total([row])
                    if case.endswith("_base"):
                        stats["trades"] = row["trades"]
                    row.clear()
                    row.update(stats)
    return {
        "mode": "paper_only_archive_replay", "group": group, "symbol": "xyz:TSLA",
        "receipt_recording": MEDIAN, "recording": capture.audit, "outbound_ms": list(DELAYS),
        "maker_fee_bps": MAKER_FEE_BPS, "taker_fee_bps": EXEC.fee_bps,
        "slippage_bps": EXEC.slippage_bps, "ack_ms": ACK_MS,
        "summary": summary, "by_day": daily,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=GROUPS, required=True)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    data = study(args.group, args.root, args.workers)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
