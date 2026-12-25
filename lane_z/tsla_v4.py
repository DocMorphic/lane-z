"""Regular-session paper study of V1, a fill/value screen and passive entries."""

import argparse
import hashlib
import json
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import numpy as np

from .data import BPS, US_PER_MS, Book
from .tsla_arrival import event_priority_stress, stale_liquidity_stress
from .tsla_cadence import DEVELOPMENT, FEED_STRESS_MS, ORDER_STRESS_MS, RECHECK, TARDIS_CHECK, tardis_inputs
from .tsla_cryptohft import BN_SYMBOL, HL_SYMBOLS, load_archive
from .tsla_events import polling_signals
from .tsla_execution import EXECUTION, SYMBOL, execution_summary, published_model
from .tsla_gate import AttemptReplay, evaluate, fit_gate, forecasts, predictors, sample
from .tsla_open_data import DIAGNOSTIC
from .tsla_passive import MAKER_FEE_BPS, passive_replay
from .tsla_robustness import HOLD_MS
from .tsla_touch import touch_states
from .tsla_v2 import HALF_DAY, TSLA_MODEL_SHA256, bounds


EXEC = replace(EXECUTION, hold_ms=HOLD_MS)
GROUPS = {"development": DEVELOPMENT, "recheck": RECHECK, "diagnostic": DIAGNOSTIC,
          "half-day": (HALF_DAY,), "tardis": TARDIS_CHECK}


def load_day(root, provider, day, reference):
    if provider == "tardis":
        rows, states, prints, audit = tardis_inputs(root, day)
        states = touch_states(states, rows[SYMBOL])
    else:
        rows, states, prints, audit = load_archive(root, day, ceil_receipts=True)
    hashes = {f["file"]: f["sha256"] for f in audit["files"]}
    polls = {}
    for lag in (0, FEED_STRESS_MS):
        delayed = rows[BN_SYMBOL].copy()
        delayed["receive"] += lag * US_PER_MS
        polls[lag] = polling_signals(day, {**rows, BN_SYMBOL: delayed}, reference, EXEC, *bounds(day, "regular")[:3])
    return rows, states, prints, hashes, polls


def summary(results):
    """Use actual per-leg fees in both maker and taker scenarios."""
    row = execution_summary(results)
    if not row["scoreable"]:
        return {"scoreable": False, "closed_only": row}
    trades = [t for result in results for t in result.trades]
    daily = [sum(t.net_usd for t in result.trades) for result in results]
    turnover = sum(2 * t.entry_usd + t.side * t.gross_usd for t in trades)
    return {
        **row, "positive_days": sum(p > 0 for p in daily), "negative_days": sum(p < 0 for p in daily),
        "zero_fill_days": sum(not result.trades for result in results),
        "net_without_best_trade_usd": row["net_usd"] - max((t.net_usd for t in trades), default=0),
        "net_without_best_day_usd": row["net_usd"] - max(daily),
        "net_at_1bp_slippage_usd": row["gross_before_fees_usd"] - row["fees_usd"] - turnover / BPS,
        "net_at_10x_fees_usd": row["net_usd"] - 9 * row["fees_usd"],
    }


def session(day, data, gate):
    rows, states, prints, hashes, polls = data
    _, start, stop, flat_by = bounds(day, "regular")
    if not states or states[0].venue > start or states[-1].venue < stop:
        raise ValueError(f"{day}: execution tape does not bracket the regular session")
    daily = {"sha256": hashes, "signals": {}, "runs": {}}
    outcomes = {}

    def record(key, result, **extra):
        outcomes[key] = result
        daily["runs"][key] = {
            **execution_summary([result]), "trades": [dict(asdict(t), net_usd=t.net_usd) for t in result.trades],
            **extra,
        }

    for lag, poll in polls.items():
        bn = rows[BN_SYMBOL].copy()
        bn["receive"] += lag * US_PER_MS
        books = {SYMBOL: Book.observed(rows[SYMBOL]), BN_SYMBOL: Book.observed(bn)}
        matrix = predictors(books, poll, EXEC)
        coverage = daily["signals"][str(lag)] = {"v1": len(poll.times)}
        choices = {"v1": poll}
        if gate:
            probability, conditional, expected, passed = forecasts(gate, day, matrix)
            coverage["v4"] = int(passed.sum())
            choices["v4"] = replace(poll, liquid=passed)
        for delay in ((EXEC.delay_ms,) if lag else (EXEC.delay_ms, ORDER_STRESS_MS)):
            suffix = "_lag" if lag else "_slow" if delay != EXEC.delay_ms else ""
            execution = replace(EXEC, delay_ms=delay)
            args = (day, books, poll, stop, flat_by, execution, states, prints)
            simulator = AttemptReplay(*args)
            for name, signals in choices.items():
                policy, side = simulator.policy(signals, guarded=name == "v4")
                result, submitted = policy.trace(side)
                if not suffix and name == "v1":
                    cohort = sample(day, poll.times, matrix, submitted, result)
                extra = {}
                if not suffix and name == "v4":
                    ids = np.searchsorted(poll.times, [time for time, _ in submitted])
                    extra["predictions"] = [
                        {"decision": int(poll.times[i]), "fill_probability": float(probability[i]),
                         "conditional_net_usd": float(conditional[i]), "expected_net_usd": float(expected[i]),
                         "filled": submitted[j][1]} for j, i in enumerate(ids)
                    ]
                record(name + suffix, result, **extra)
                if not suffix:
                    for label, stress in (("expiry", stale_liquidity_stress), ("priority", event_priority_stress)):
                        stressed, _ = stress(policy).trace(side)
                        record(name + "_" + label, stressed)

            for through_only in ((False,) if suffix else (False, True)):
                result, audit = passive_replay(*args, through_only=through_only)
                # Retain derived queue evidence for fills, and counts for canceled and rejected orders.
                orders = audit.pop("orders")
                audit["expired"] = sum(o["status"] == "expired" for o in orders)
                audit["fills"] = [o for o in orders if o["first_fill"] is not None]
                record("passive" + ("_through" if through_only else suffix), result, queue=audit)
    return daily, outcomes, cohort


def session_dates(group, days):
    """Keep archived study groups fixed. Later reports cover one selected week at a time."""
    if group != "later":
        if days:
            raise ValueError("use --days only for the later group")
        return GROUPS[group]
    dates = [date.fromisoformat(d) for d in days]
    if (not dates or dates != sorted(set(dates)) or dates[0] <= date.fromisoformat(HALF_DAY)
            or any(d.weekday() >= 5 or d.isocalendar()[:2] != dates[0].isocalendar()[:2] for d in dates)):
        raise ValueError("provide ordered, distinct weekdays from one later week after the last archive")
    return tuple(d.isoformat() for d in dates)


def coverage(day, rows):
    """Flag slow or missing inputs on later archives before scoring any outcomes."""
    _, start, stop, _ = bounds(day, "regular")
    grid = np.arange(start, stop, EXEC.delay_ms * US_PER_MS)
    stats = {}
    for symbol in (*HL_SYMBOLS, BN_SYMBOL):
        book = Book.observed(rows[symbol])
        _, valid = book.asof(grid, EXEC.max_venue_age_ms * US_PER_MS)
        arrivals = book.clock[(book.clock >= start) & (book.clock < stop)]
        if len(arrivals) < 2:
            raise ValueError(f"{day} {symbol}: missing regular-session quotes")
        spacing = float(np.median(np.diff(arrivals)) / US_PER_MS)
        if spacing > 2 * EXEC.delay_ms or valid.mean() < 0.9:
            raise ValueError(f"{day} {symbol}: insufficient quote coverage for the 500 ms replay")
        stats[symbol] = {"median_receipt_spacing_ms": spacing, "valid_fraction": float(valid.mean())}
    return stats


def study(root, group, training=None, *, days=()):
    dates = session_dates(group, days)
    provider = "tardis" if group == "tardis" else "cryptohft"
    model = Path("results/tsla-execution-500ms.json").read_bytes()
    if hashlib.sha256(model).hexdigest() != TSLA_MODEL_SHA256:
        raise ValueError("unexpected frozen TSLA model")
    _, reference, _ = published_model(json.loads(model))
    if (group not in ("development", "tardis")) != (training is not None):
        raise ValueError("provide a development report only for later CryptoHFTData groups")
    gate = None
    if training is not None:
        if group == "later" and training != Path("results/follow-up/tsla-v4-development.json").read_bytes():
            raise ValueError("use the archived V4 training report for later dates")
        source = json.loads(training)
        if (source["group"] != "development" or source["reference_sha256"] != TSLA_MODEL_SHA256
                or tuple(source["gate"]["train_dates"]) != DEVELOPMENT):
            raise ValueError("expected the earlier V4 development report")
        gate = source["gate"]
    report = {
        "mode": "paper_only_archive_replay", "group": group, "source": provider,
        "execution_book": "depth_plus_best_quotes" if provider == "tardis" else "snapshots",
        "receipt_rounding": "native_us" if provider == "tardis" else "ceil_us",
        "reference_sha256": TSLA_MODEL_SHA256, "execution": asdict(EXEC),
        "maker_fee_bps": MAKER_FEE_BPS, "feed_stress_ms": FEED_STRESS_MS, "order_stress_ms": ORDER_STRESS_MS,
        "summary": {}, "by_day": {},
    }
    cohort, aggregates = [], defaultdict(list)
    for day in dates:
        data = load_day(root, provider, day, reference)
        quality = coverage(day, data[0]) if group == "later" else None
        daily, results, observations = session(day, data, gate)
        if quality:
            daily["coverage"] = quality
        del data
        report["by_day"][day] = daily
        cohort.append(observations)
        for key, result in results.items():
            aggregates[key].append(result)
    report["summary"] = {key: summary(results) for key, results in aggregates.items()}
    if group == "later":
        cash = EXEC.notional_usd * (1.04 ** (7 / 365) - 1)
        report["cash_7d_usd"] = cash
        report["excess_over_cash_7d_usd"] = {
            k: v["net_usd"] - cash if v["scoreable"] else None for k, v in report["summary"].items()
        }
    if group == "development":
        if not report["summary"]["v1"]["scoreable"]:
            raise ValueError("unscorable V1 training cohort")
        report["gate"] = fit_gate(cohort)
    if gate:
        report["training_sha256"] = hashlib.sha256(training).hexdigest()
        report["forecast_errors"] = evaluate(gate, cohort)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--group", choices=(*GROUPS, "later"), required=True)
    parser.add_argument("--days", nargs="+", default=(), help="full-session ISO dates for one later week")
    parser.add_argument("--training", type=Path, help="frozen V4 development report")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = study(args.root, args.group, args.training.read_bytes() if args.training else None,
                   days=args.days)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
