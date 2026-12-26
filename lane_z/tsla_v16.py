"""Measure persistent two-sided TSLA paper quoting on archived sessions."""

import argparse
import json
from collections import Counter
from copy import copy
from functools import partial
from math import fsum
from pathlib import Path

from .data import BPS, US_PER_HOUR
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_execution import SYMBOL
from .tsla_passive import MAKER_FEE_BPS
from .tsla_touch import touch_states
from .tsla_v4 import EXEC
from .tsla_v5_data import EARLY
from .tsla_v6 import REPORTS, TRAINING, TRAINING_SHA256, load_day
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_replay import ACK, LocalQuotes
from .tsla_v11 import PAPER_BALANCE, frozen, inputs
from .tsla_v11_clock import resolve
from .tsla_v13 import PRIOR, save
from .tsla_v13_order import DELAYS, TimedBook
from .tsla_v15 import CASH, STRESS, observe, save_ledger
from .tsla_v16_replay import HALF_WIDTH, LIMIT, SIZE, STOP_LOTS, TOLERANCE, run

GROUPS = {"comparison": TARDIS_CHECK, "early": EARLY}
CASES = {f"base_{delay}": (delay, {}, {}) for delay in DELAYS}
for name, options in STRESS.items():
    book_test = name in ("extra", "refresh")
    CASES[name + "_500"] = (500, options if book_test else {}, {} if book_test else options)
CASES.update(separate_500=(500, {}, {"separate": True}), unskewed_500=(500, {}, {"skew": False}))
DURATIONS = ("both_us", "bid_us", "ask_us", "idle_us")
AMOUNTS = ("maker_usd", "taker_usd", "gross_usd")


def summarize(path):
    result = {k: path[k] for k in ("start", "stop", "failure", "counts", "peak_lots")}
    if path["failure"]:
        return result
    fills = path["fills"]
    if sum(f["side"] * f["lots"] for f in fills):
        raise ValueError("cannot score unclosed positions")
    if sum(path[k] for k in DURATIONS) != path["stop"] - path["start"] or min(path[k] for k in DURATIONS) < 0:
        raise ValueError("unreconciled quote coverage")
    result.update({k: path[k] for k in DURATIONS})
    result.update(maker_usd=fsum(f["usd"] for f in fills if f["maker"]),
                  taker_usd=fsum(f["usd"] for f in fills if not f["maker"]),
                  gross_usd=-fsum(f["side"] * f["usd"] for f in fills),
                  filled_orders=sum(o["filled"] > 0 for o in path["orders"]))
    return result


def totals(intervals):
    if not intervals:
        raise ValueError("expected at least one funding interval")
    failures = [r["failure"] for r in intervals if r["failure"]]
    result = dict(scoreable=not failures, failures=failures, intervals=len(intervals))
    if failures:
        return result
    result.update({k: sum(r[k] for r in intervals) for k in (*DURATIONS, "filled_orders")})
    result.update({k: fsum(r[k] for r in intervals) for k in AMOUNTS})
    duration = sum(r["stop"] - r["start"] for r in intervals)
    turnover = result["maker_usd"] + result["taker_usd"]
    fees = (result["maker_usd"] * MAKER_FEE_BPS + result["taker_usd"] * EXEC.fee_bps) / BPS
    slippage = turnover * EXEC.slippage_bps / BPS
    net = result["gross_usd"] - fees - slippage
    result.update(counts=dict(sum((Counter(r["counts"]) for r in intervals), Counter())),
                  peak_lots=max(r["peak_lots"] for r in intervals), both_share=result["both_us"]/duration,
                  one_share=(result["bid_us"] + result["ask_us"])/duration, idle_share=result["idle_us"]/duration,
                  turnover_usd=turnover, fees_usd=fees, slippage_usd=slippage, net_usd=net,
                  net_double_usd=net-slippage, net_bps=net*BPS/turnover if turnover else None)
    return result


def evaluate_cases(states, prints, blocks, local, start, stop, cases, keep):
    """Use one timing implementation for the original replay and paired warning tests."""
    cuts = [start, *range((start // US_PER_HOUR + 1) * US_PER_HOUR, stop, US_PER_HOUR), stop]
    books, intervals, failures, ledger = {}, {}, {}, {name: [] for name in keep}
    for case, (delay, timing, policy) in cases.items():
        key = (delay, tuple(timing.items()))
        if key not in books:
            books[key] = TimedBook(states, prints, blocks, outbound_ms=delay, **timing)
        intervals[case] = []
        for i, (left, right) in enumerate(zip(cuts, cuts[1:])):
            book = copy(books[key])
            path = run(book, local, left, right, **policy)
            if book.failed:
                if not path["failure"]:
                    raise ValueError("unreported clock failure")
                failures[f"{case}_{i}"] = book.failed
            if book.missing_refresh and path["failure"]:
                path["failure"] = "missing_refresh"
            intervals[case].append(summarize(path))
            if case in ledger:
                ledger[case].append(path)
    return intervals, ledger, failures


def evaluate(states, prints, blocks, local, start, stop):
    paths, ledger, failures = evaluate_cases(states, prints, blocks, local, start, stop, CASES, ("base_500",))
    return paths, ledger["base_500"], failures


def session(day, root, capture, download, *, extra=None):
    if day in EARLY:
        base = root / "tsla-next"
        data = load_day(root, base / "v5-new/clock", base / "v6/aws", None, day)
        previous = frozen(TRAINING, TRAINING_SHA256)["by_day"][day]
        expected = {k: v for k, v in previous.items() if k != "coverage"}
    else:
        data, _ = inputs(root, day, capture)
        expected = frozen(REPORTS / "tsla-v11-regular.json", PRIOR["regular"])["by_day"][day]["inputs"]
    rows, states, prints, blocks, source = data
    if source != expected:
        raise ValueError(f"{day} market inputs changed")
    if extra is not None:
        if day not in EARLY:
            raise ValueError("execution cross-check is only for early sessions")
        states = touch_states(states, extra)
    _, start, stop, _ = window_bounds(day, "regular")
    local = LocalQuotes(observe(rows[SYMBOL], capture, start))
    checks = []
    for _ in range(10):
        intervals, ledger, failures = evaluate(states, prints, blocks, local, start, stop)
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    print(day, "finished", flush=True)
    return dict(intervals=intervals, clock_checks=checks, ledger=ledger,
                summary={key: totals(parts) for key, parts in intervals.items()})


def assess(daily):
    if set(daily) != set(TARDIS_CHECK + EARLY):
        raise ValueError("expected seven evaluation dates")
    days = [row["summary"] for row in daily.values()]
    coverage = all(r["base_500"].get("both_share", 0) >= 0.8 for r in days)
    checks = {case: all(r[case]["scoreable"] and r[case]["net_usd"] > CASH for r in days)
              for case in CASES if case != "unskewed_500"}
    checks["double_slippage_500"] = all(r["base_500"].get("net_double_usd", 0) > CASH for r in days)
    return dict(coverage_each_day=coverage, profit_each_day=checks,
                decision="needs_confirmation" if coverage and all(checks.values()) else "failed")


def study(root, output, workers, download):
    capture = recordings(root)[MEDIAN]
    if capture.audit != frozen(REPORTS / "tsla-v11-regular.json", PRIOR["regular"])["recording"]:
        raise ValueError("changed delay recording")
    worker = partial(session, root=root, capture=capture, download=download)
    daily = parallel(worker, TARDIS_CHECK + EARLY, workers)
    verdict = assess(daily)
    groups = {name: {key: totals([p for day in days for p in daily[day]["intervals"][key]])
                     for key in CASES} for name, days in GROUPS.items()}
    output.mkdir(parents=True, exist_ok=False)
    for day, record in daily.items():
        record["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", record.pop("ledger"))
    save(output / "summary.json", {
        "mode": "paper_only_archive_replay", "version": 16, "symbol": "xyz:TSLA",
        "assumptions": {"capital_usd": PAPER_BALANCE, "daily_cash_usd": CASH, "size_lots": SIZE,
                        "lot_size": EXEC.lot_size, "stop_lots": STOP_LOTS, "limit_lots": LIMIT,
                        "delays_ms": DELAYS, "ack_us": ACK, "half_width_bps": HALF_WIDTH,
                        "tolerance_bps": TOLERANCE, "maker_fee_bps": MAKER_FEE_BPS,
                        "taker_fee_bps": EXEC.fee_bps, "slippage_bps": EXEC.slippage_bps},
        "early_inputs_sha256": TRAINING_SHA256, "later_inputs_sha256": PRIOR["regular"],
        "recording": capture.audit, "dates": GROUPS, "daily": daily, "groups": groups, "assessment": verdict,
    })
    print(json.dumps(verdict))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 8), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public clock evidence only")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output path")
    study(args.root, args.output_dir, args.workers, args.download)


if __name__ == "__main__":
    main()
