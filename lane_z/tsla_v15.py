"""Plan quote windows from earlier dates and replay two-sided TSLA orders offline."""

import argparse
import gzip
import hashlib
import json
from collections import Counter
from copy import copy
from functools import partial
from pathlib import Path

from .data import Book, read_quotes, sample_path
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_execution import SYMBOL
from .tsla_passive import MAKER_FEE_BPS
from .tsla_v4 import EXEC
from .tsla_v5_data import EARLY, file_hash
from .tsla_v6 import REPORTS, TRAINING, TRAINING_SHA256
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_replay import LocalQuotes
from .tsla_v11 import PAPER_BALANCE, frozen, inputs
from .tsla_v11_clock import resolve
from .tsla_v13 import PRIOR, save
from .tsla_v13_order import DELAYS, TimedBook
from .tsla_v15_replay import CADENCE, HALF_WIDTH, REST, run
from .tsla_v15_schedule import SECOND, assessment, profile, schedule


POLICIES = ("planned", "all_day", "join")
STRESS = {"strict": {"through_only": True}, "cancel": {"include_cancel": True},
          "extra": {"skip_blocks": 1}, "refresh": {"refresh": True}}
CASH = PAPER_BALANCE * (1.04 ** (1 / 365) - 1)
MONEY = ("spread_usd", "unwind_usd", "gross_usd", "fees_usd", "slippage_usd", "net_usd", "net_double_usd")


def observe(rows, capture, start):
    quotes = capture.receipts({SYMBOL: rows}, start, 0, "median")[SYMBOL]
    return Book.observed(quotes)


def plan(root, capture):
    expected = frozen(TRAINING, TRAINING_SHA256)["by_day"]
    training = {}
    for day in EARLY:
        path = sample_path(root / "tardis", day, SYMBOL)
        if file_hash(path) != expected[day]["sha256"][path.relative_to(root).as_posix()]:
            raise ValueError(f"{day} training quotes changed")
        _, start, stop, _ = window_bounds(day, "regular")
        raw = read_quotes(path, SYMBOL)
        rows = raw[(raw["receive"] >= start - 10*SECOND) & (raw["receive"] <= stop + 70*SECOND)]
        training[day] = profile(observe(rows, capture, start), start, stop)
    return training, schedule(training)


def evaluate(states, prints, blocks, local, start, stop, selected):
    runs, failures = {}, {}
    for delay in DELAYS:
        books = {"base": TimedBook(states, prints, blocks, outbound_ms=delay)}
        for name in POLICIES:
            for variant in ("base", *STRESS) if delay == 500 else ("base",):
                key = f"{name}_{delay}" if variant == "base" else f"{name}_{variant}_{delay}"
                if variant in ("refresh", "extra") and variant not in books:
                    books[variant] = TimedBook(states, prints, blocks, outbound_ms=delay, **STRESS[variant])
                book = copy(books.get(variant, books["base"]))
                opts = STRESS[variant] if variant in ("strict", "cancel") else {}
                runs[key] = run(book, local, start, stop, selected=selected if name == "planned" else None,
                                join=name == "join", **opts)
                if book.failed:
                    if not runs[key]["failure"]:
                        raise ValueError("unreported clock failure")
                    failures[key] = book.failed
    return runs, failures


def totals(paths):
    counts = sum((Counter(r["counts"]) for r in paths), Counter())
    failures = [r["failure"] for r in paths if r["failure"]]
    result = {"scoreable": not failures, "failures": failures, "counts": dict(counts)}
    if failures:
        return result
    trades = [t for r in paths for t in r["trades"]]
    result.update(active=len(trades), both=sum(t["matched_lots"] > 0 for t in trades),
                  balanced=sum(t["inventory_lots"] == 0 for t in trades),
                  matched_lots=sum(t["matched_lots"] for t in trades),
                  unwind_lots=sum(abs(t["inventory_lots"]) for t in trades),
                  wins=sum(t["net_usd"] > 0 for t in trades))
    result.update({k: sum(t[k] for t in trades) for k in MONEY})
    return result


def session(day, root, capture, selected, download):
    (rows, states, prints, blocks, source), _ = inputs(root, day, capture)
    previous = frozen(REPORTS / "tsla-v11-regular.json", PRIOR["regular"])
    if previous["by_day"][day]["inputs"] != source or previous["recording"] != capture.audit:
        raise ValueError("unexpected market inputs")
    _, start, stop, _ = window_bounds(day, "regular")
    local = LocalQuotes(observe(rows[SYMBOL], capture, start))
    measured = profile(local.book, start, stop)
    checks = []
    for _ in range(10):
        runs, failures = evaluate(states, prints, blocks, local, start, stop, selected)
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    return {"profile": measured, "forecast": assessment(measured, selected), "clock_checks": checks,
            "runs": runs, "summary": {k: totals([r]) for k, r in runs.items()}}


def assess(daily):
    if tuple(daily) != TARDIS_CHECK:
        raise ValueError("expected all three evaluation dates")
    days = list(daily.values())
    timing = all(r["forecast"]["inside"]["rate"] > r["forecast"]["outside"]["rate"] for r in days)
    checks = {}
    for policy in POLICIES:
        names = [f"{policy}_{d}" for d in DELAYS] + [f"{policy}_{s}_500" for s in STRESS]
        cases = [row["summary"][k] for row in days for k in names]
        checks[policy] = all(t["scoreable"] and t["active"] >= 10 and t["net_usd"] > CASH for t in cases)
        checks[policy] &= all(r["summary"][policy + "_500"].get("net_double_usd", 0) > CASH for r in days)
    return {"more_wide_spreads_each_day": timing, "profit_checks": checks,
            "decision": "needs_confirmation" if timing and checks["planned"] else "failed"}


def save_ledger(path, runs):
    """Compress the verbose per-cycle audit. Hash the original JSON for portability."""
    raw = (json.dumps(runs, indent=2, allow_nan=False) + "\n").encode()
    with path.open("xb") as file:
        with gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as stream:
            stream.write(raw)
    return hashlib.sha256(raw).hexdigest()


def read_ledger(path, digest):
    raw = gzip.decompress(path.read_bytes())
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"{path.name} changed")
    return json.loads(raw)


def study(root, output, workers, download):
    capture = recordings(root)[MEDIAN]
    training, selected = plan(root, capture)
    print("Preselected five-minute slots", selected, flush=True)
    worker = partial(session, root=root, capture=capture, selected=selected, download=download)
    daily = parallel(worker, TARDIS_CHECK, workers)
    verdict = assess(daily)
    summary = {k: totals([r["runs"][k] for r in daily.values()]) for k in daily[TARDIS_CHECK[0]]["runs"]}
    output.mkdir(parents=True, exist_ok=False)
    for day, record in daily.items():
        record["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", record.pop("runs"))
    save(output / "summary.json", {
        "mode": "paper_only_archive_replay", "version": 15, "symbol": "xyz:TSLA",
        "assumptions": {"capital_usd": PAPER_BALANCE, "per_side_usd": EXEC.notional_usd,
                        "daily_cash_usd": CASH, "cadence_us": CADENCE, "rest_us": REST,
                        "delays_ms": DELAYS, "half_width_bps": HALF_WIDTH, "maker_fee_bps": MAKER_FEE_BPS,
                        "taker_fee_bps": EXEC.fee_bps, "slippage_bps": EXEC.slippage_bps},
        "early_inputs_sha256": TRAINING_SHA256, "later_inputs_sha256": PRIOR["regular"],
        "recording": capture.audit, "training": training, "selected": selected,
        "daily": daily, "summary": summary, "assessment": verdict,
    })
    print(json.dumps(verdict))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 4), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public clock evidence only")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output path")
    study(args.root, args.output_dir, args.workers, args.download)


if __name__ == "__main__":
    main()
