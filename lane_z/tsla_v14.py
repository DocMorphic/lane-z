"""Cross-market price gaps with V13 paper execution. No orders or live subscriptions."""

import argparse
from dataclasses import asdict
from functools import partial
from pathlib import Path

from .tsla_cadence import window_bounds
from .tsla_v4 import EXEC
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v11 import PAPER_BALANCE, frozen, summary
from .tsla_v11_clock import resolve
from .tsla_v11_replay import replay
from .tsla_v11_v1 import PHASES, trace_summary
from .tsla_v12_overlap import audit_entries
from .tsla_v13 import MIN_TRADES, PRIOR, Rule, evaluate, grade, save
from .tsla_v13_order import DELAYS, TimedBook
from .tsla_v14_attribution import marks, summarize
from .tsla_v14_days import BYBIT, DIGEST, GROUPS, RESERVED, WEEKLY, load_day
from .tsla_v14_signal import GAP_BP, LAG, LOOKBACK, MIN_PAIRS, RESET_BP, decisions, observed


MODE = "paper_only_archive_replay"
CASES = {
    "base": Rule(hold_s=30), "refresh": Rule(hold_s=30, refresh=True),
    "extra": Rule(hold_s=30, skip=1), "tight": Rule(hold_s=30, cushion_bps=2),
    "hold180": Rule(hold_s=180), "hold600": Rule(hold_s=600), "opposite": Rule(hold_s=30, direction=-1),
}
REFERENCE_STRESS_US = 500_000


def _overlap(states, alternate, prints, blocks, phase, stop, runs, failures):
    """Only execution quotes change. Reprice the submitted orders and rerun inventory separately."""
    local, signals, _ = phase
    orders = [(s.decision, s.side) for s in signals]
    comparison = {}
    for d in DELAYS:
        original, finer = (TimedBook(tape, prints, blocks, outbound_ms=d) for tape in (states, alternate))
        log = []
        kwargs = dict(hold_s=CASES["base"].hold_s, flat_by=stop, entry_limit_bps=CASES["base"].cushion_bps)
        prior = replay(original, local, orders, entry_log=log, **kwargs)
        if prior != runs[f"base_{d}"]:
            raise ValueError("paired audit changed the primary path")
        after = replay(finer, local, orders, **kwargs)
        if finer.failed:
            failures[f"finer_{d}"] = finer.failed
        row = {"finer": {**summary([after]), "trades": after["trades"]}}
        if not prior["failure"]:
            row["matched"] = audit_entries(log, finer, prior["trades"])
        comparison[str(d)] = row
    return comparison


def session(day, root, group, capture, download, *, postprocess=None):
    rows, states, prints, blocks, source, alternate = load_day(root, group, day, capture)
    bounds = window_bounds(day, "regular")
    warm, _, stop, _ = bounds
    observe = partial(observed, rows, capture, warm, bybit=group in BYBIT)
    hl, ref = observe(None)
    phases = {None: decisions(hl, ref, bounds)}
    for phase in PHASES:
        phases[phase] = decisions(*observe(phase), bounds)
    slow = decisions(*observe(None, extra_us=REFERENCE_STRESS_US), bounds)
    checks, overlap = [], {}
    for _ in range(10):
        runs, trace, failures = evaluate(states, prints, blocks, phases, stop, cases=CASES)
        stressed, _, missing = evaluate(states, prints, blocks, {None: slow}, stop,
                                        cases={"lag": CASES["base"]})
        runs.update(stressed)
        failures.update(missing)
        if alternate is not None:
            overlap = _overlap(states, alternate, prints, blocks, phases[None], stop, runs, failures)
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("block clock repair did not converge")
    _, signals, counts = phases[None]
    record = {
        "inputs": source, "clock_checks": checks, "filter_counts": counts,
        "signals": [asdict(s) for s in signals], "lag_signals": [asdict(s) for s in slow[1]],
        "trace": trace, "overlap": overlap,
        "marks": {str(d): marks(runs[f"base_{d}"]["trades"], signals, hl, ref) for d in DELAYS},
        "runs": {k: {**summary([r]), "trades": r["trades"]} for k, r in runs.items()},
    }
    if postprocess is not None:
        return postprocess(record, states, prints, blocks, phases[None], stop)
    return record


def assess(totals, timing, delay, cash):
    checks = grade(totals["base_" + delay], totals["extra_" + delay], totals["refresh_" + delay],
                   timing, cash)["checks"]
    lag = totals["lag_" + delay]
    checks["complete"] &= lag["scoreable"]
    checks["delayed_reference"] = lag["net_usd"] > cash if lag["scoreable"] else None
    return {"passed": all(checks.values()), "checks": checks}


def period(group, daily):
    """Build the same period totals from either a replay or its offline trade ledger."""
    days = GROUPS[group]
    if tuple(daily) != days:
        raise ValueError("missing or reordered sessions")
    calendar = 7 if group in WEEKLY else len(days)
    cash = PAPER_BALANCE * (1.04 ** (calendar / 365) - 1)
    totals = {}
    for d in DELAYS:
        for name in (*CASES, "lag"):
            key = f"{name}_{d}"
            paths = [row["runs"][key] for row in daily.values()]
            if any(r["scoreable"] != (not r["failures"]) or len(r["failures"]) > 1 for r in paths):
                raise ValueError("invalid daily path status")
            totals[key] = summary([dict(r, failure=next(iter(r["failures"]), None)) for r in paths])
    timing = {str(d): trace_summary([r["trace"][str(d)] for r in daily.values()], cash) for d in DELAYS}
    checks = {d: assess(totals, t, d, cash) for d, t in timing.items()}
    attribution = {d: summarize([m for r in daily.values() for m in r["marks"][d]]) for d in timing
                   if totals["base_" + d]["scoreable"]}
    return {"group": group, "reserved": group in RESERVED, "reference": "Bybit" if group in BYBIT else "Binance",
            "days": list(days), "calendar_days": calendar, "cash_usd": cash, "summary": totals,
            "timing": timing, "grades": checks, "attribution": attribution}


def verdict(groups):
    if set(groups) != set(GROUPS):
        raise ValueError("require all fixed weeks and both controls")
    passed = all(groups[g]["grades"][str(d)]["passed"] for d in DELAYS for g in WEEKLY)
    return "needs_finer_confirmation" if passed else "failed"


def study(root, output, workers=1, download=False):
    capture = recordings(root)[MEDIAN]
    prior = frozen(REPORTS / "tsla-v11-regular.json", PRIOR["regular"])
    if capture.audit != prior["recording"]:
        raise ValueError("changed delay recording")
    output.mkdir(parents=True, exist_ok=False)
    groups = {}
    for group, days in GROUPS.items():
        worker = partial(session, root=root, group=group, capture=capture, download=download)
        daily = parallel(worker, days, workers)
        stats = period(group, daily)
        stats["ledger_sha256"] = save(output / f"{group}.json", {
            "mode": MODE, "version": 14, "group": group, "by_day": daily})
        groups[group] = stats
        print(group, "replayed", len(daily), "days", flush=True)
    decision = verdict(groups)
    save(output / "summary.json", {
        "mode": MODE, "version": 14, "symbol": "xyz:TSLA", "decision": decision,
        "assumptions": {"balance_usd": PAPER_BALANCE, "order_usd": EXEC.notional_usd,
                        "fee_bps": EXEC.fee_bps, "slippage_bps": EXEC.slippage_bps, "gap_bps": GAP_BP,
                        "reset_bps": RESET_BP, "lookback_s": LOOKBACK, "lag_s": LAG, "min_pairs": MIN_PAIRS,
                        "reference_stress_us": REFERENCE_STRESS_US, "delays_ms": DELAYS, "phases": PHASES,
                        "minimum_trades": MIN_TRADES, "cases": {k: asdict(v) for k, v in CASES.items()}},
        "recording": capture.audit, "additional_inputs_sha256": DIGEST, "groups": groups,
    })
    print("Strategy assessment |", decision)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public block evidence")
    parser.add_argument("--output-dir", type=Path, required=True, help="new directory for ledgers and summary")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output directory")
    study(args.root, args.output_dir, args.workers, args.download)


if __name__ == "__main__":
    main()
