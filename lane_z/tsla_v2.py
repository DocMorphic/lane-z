"""Compare the TSLA V1 and guarded V2 paper strategies on historical public data."""

import argparse
import hashlib
import json
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import numpy as np

from .data import US_PER_MS, Book, quote_audit, read_quotes, sample_path, timestamp
from .replay import ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS, run_interleaved
from .tsla_arrival import EVENT_PRIORITY_MS, LIQUIDITY_AGE_MS, event_priority_stress, stale_liquidity_stress
from .tsla_bybit import bybit_quotes
from .tsla_cadence import (
    CADENCE_MS, DEVELOPMENT, FEED_STRESS_MS, LEADER_AGE_MS, ORDER_STRESS_MS, RECHECK,
    TARDIS_CHECK, ledger, sample_label, tardis_inputs, window_bounds,
)
from .tsla_cryptohft import BN_SYMBOL, load_archive
from .tsla_events import EventReplay, polling_signals, signals
from .tsla_execution import EXIT_RETRY_MS, SYMBOL, check_quote_clocks, published_model
from .tsla_liquidity import healthy_feed, support_holds
from .tsla_robustness import CHECK_MS, HOLD_MS, summarize_period
from .tsla_transfer import nvda_inputs, nvda_model
from .tsla_touch import touch_states


V1_COMMIT = "bb45098ad2821487ebc846b3a2082607bd9814a3"
TSLA_MODEL_SHA256 = "7a017a06844c95c0422ce97bcd15a32a953cbba7b4dde8378f650e1e8c0a2526"
HALF_DAY = "2026-12-24"
PROVIDERS = ("cryptohft", "tardis", "nvda")


def bounds(day, window):
    if window == "premarket":
        stop = timestamp(day, 9, 29)
        return timestamp(day, 9, 0), timestamp(day, 9, 1), stop, stop
    if day == HALF_DAY and window == "regular":
        start = timestamp(day, 9, 35)
        return start, start, timestamp(day, 12, 55), timestamp(day, 13, 0)
    return window_bounds(day, window)


def load_inputs(root, day, source, *, with_bybit=False):
    loader = {"cryptohft": load_archive, "tardis": tardis_inputs, "nvda": nvda_inputs}[source]
    rows, states, prints, audit = loader(root, day)
    hashes = {f["file"]: f["sha256"] for f in audit["files"]}
    bybit = None
    if source == "tardis":
        path = sample_path(root / "tsla-bybit", day, SYMBOL, "bybit")
        quotes = read_quotes(path, SYMBOL, "bybit")
        info = quote_audit(path, quotes, day, SYMBOL, "bybit", window=(timestamp(day, 9, 0), timestamp(day, 16, 0)))
        check_quote_clocks([info])
        hashes[path.relative_to(root).as_posix()] = info["sha256"]
        bybit = Book.observed(quotes)
    elif source == "cryptohft" and (day == HALF_DAY or with_bybit):
        hours = range(14, 18) if day == HALF_DAY else audit["hours_utc"]
        quotes, extra = bybit_quotes(root, day, hours)
        hashes.update(extra)
        bybit = Book.observed(quotes)
    return rows, states, prints, hashes, bybit


def run_policies(day, rows, states, prints, reference, execution, window, *,
                 development=False, delayed=False, bybit=None):
    """Use a single order/position clock within each policy, including the hybrid."""
    warmup, start, stop, flat_by = bounds(day, window)
    if delayed:
        leader = rows[BN_SYMBOL].copy()
        leader["receive"] += FEED_STRESS_MS * US_PER_MS
        rows = {**rows, BN_SYMBOL: leader}
    books = {k: Book.observed(v) for k, v in rows.items()}
    poll = polling_signals(day, rows, reference, execution, warmup, start, stop)
    healthy = healthy_feed(books[BN_SYMBOL], poll.times)
    guarded = replace(poll, liquid=poll.liquid & healthy)
    stats = {"polls": poll.events, "usable": poll.usable, "above_cost": len(poll.times),
             "liquid": int(poll.liquid.sum()), "healthy_and_liquid": int(guarded.liquid.sum())}
    outputs = {}

    def simulate(order, candidates):
        return EventReplay(day, books, candidates, stop, flat_by, order, states, prints)

    def evaluate(label, schedules, *, stress=False):
        outputs[label] = run_interleaved(schedules)
        if stress:
            for name, stressor in (("expiry", stale_liquidity_stress), ("priority", event_priority_stress)):
                outputs[label + "_" + name] = run_interleaved([(stressor(sim), d) for sim, d in schedules])

    sim = simulate(execution, poll)
    baseline = sim.policy(poll, guarded=False)
    proposed = sim.policy(guarded)
    evaluate("v1", [baseline], stress=not delayed)
    evaluate("v2", [proposed], stress=not delayed)
    if bybit is not None:
        evaluate("v2_bybit", [sim.policy(guarded, confirmation=bybit)], stress=not delayed)
    if delayed:
        return outputs, stats
    slower = simulate(replace(execution, delay_ms=ORDER_STRESS_MS), poll)
    evaluate("v1_slower", [slower.policy(poll, guarded=False)])
    evaluate("v2_slower", [slower.policy(guarded)])
    if bybit is not None:
        evaluate("v2_bybit_slower", [slower.policy(guarded, confirmation=bybit)])

    # Development alternatives stay separate from the fixed comparisons.
    if development:
        supported = support_holds(books[SYMBOL], poll.times, poll.direction)
        stable = replace(guarded, liquid=guarded.liquid & supported)
        evaluate("age_and_size", [sim.policy(poll)], stress=True)
        evaluate("support_holds", [sim.policy(stable)], stress=True)
        events = signals(day, rows, books, reference, execution, warmup, start, stop)
        stats.update({"events": events.events, "usable_events": events.usable, "events_above_cost": len(events.times)})
        event_sim = simulate(execution, events)
        evaluate("events", [event_sim.policy(events, guarded=False)], stress=True)
        evaluate("events_liquid", [event_sim.policy(events)], stress=True)
        evaluate("events_adaptive", [event_sim.policy(events, adaptive=True)], stress=True)
        evaluate("hybrid", [sim.policy(poll), event_sim.policy(events)], stress=True)
    return outputs, stats


def study(root, raw_model, source, days, windows=("regular", "open"), *, with_bybit=False, touch=False):
    if not days or list(days) != sorted(set(days)) or min(days) <= "2026-07-01":
        raise ValueError("use distinct increasing dates after validation")
    if not windows or len(set(windows)) != len(windows) or set(windows) - {"regular", "open", "premarket"}:
        raise ValueError("use distinct regular, open or premarket windows")
    if source not in PROVIDERS:
        raise ValueError("unknown source")
    if touch and source == "cryptohft":
        raise ValueError("the independent best quote stream is available on Tardis tapes only")
    if with_bybit and source != "cryptohft":
        raise ValueError("--bybit adds the independent TSLA feed to CryptoHFTData only")
    digest = hashlib.sha256(raw_model).hexdigest()
    if source == "nvda":
        execution, reference = nvda_model(raw_model)
    else:
        if digest != TSLA_MODEL_SHA256:
            raise ValueError("expected the frozen results/tsla-execution-500ms.json")
        execution, reference, _ = published_model(json.loads(raw_model))
        execution = replace(execution, hold_ms=HOLD_MS)
    sample = sample_label(source, days)
    if source == "nvda" and tuple(days) == TARDIS_CHECK:
        sample = "nvda_transfer"
    elif source == "cryptohft" and tuple(days) == (HALF_DAY,):
        sample = "reserved_half_day"
    elif source == "cryptohft" and tuple(days) == DEVELOPMENT + RECHECK and tuple(windows) == ("premarket",):
        sample = "reserved_premarket_same_dates"

    by_day, totals = {}, {}
    for day in days:
        rows, states, prints, hashes, bybit = load_inputs(root, day, source, with_bybit=with_bybit)
        if touch:
            states = touch_states(states, rows[SYMBOL])
        observed = Book.observed(rows[SYMBOL])
        clocks = np.array([s.venue for s in states], dtype=np.int64)
        daily = {"sha256": hashes, "scenarios": {}}
        for window in windows:
            for delayed in (False, True):
                scenario = window + ("_lag" if delayed else "")
                development = source == "cryptohft" and day in DEVELOPMENT and window == "regular"
                runs, coverage = run_policies(day, rows, states, prints, reference, execution, window,
                                              development=development, delayed=delayed, bybit=bybit)
                rules = {}
                for key, result in runs.items():
                    order = replace(execution, delay_ms=ORDER_STRESS_MS) if key.endswith("_slower") else execution
                    rules[key] = ledger(result, clocks, states, observed, order)
                    group = scenario if key.startswith(("v1", "v2")) else "development_only"
                    totals.setdefault(group, {}).setdefault(key, []).append(result)
                daily["scenarios"][scenario] = {"coverage": coverage, "rules": rules}
        by_day[day] = daily
    return {
        "mode": "paper_only_archive_replay", "source": "cryptohft" if source == "cryptohft" else "tardis",
        "symbol": "xyz:NVDA" if source == "nvda" else "xyz:TSLA", "sample": sample,
        **({"execution_book": "depth_plus_best_quotes"} if touch else {}),
        "baseline_commit": V1_COMMIT, "model_sha256": digest, "execution": asdict(execution),
        "entry_limit_bps": ENTRY_LIMIT_BPS, "exit_limit_bps": EXIT_LIMIT_BPS, "exit_retry_ms": EXIT_RETRY_MS,
        "decision_step_ms": CADENCE_MS, "reversal_check_ms": CHECK_MS,
        "max_binance_age_ms": LEADER_AGE_MS, "extra_feed_delay_ms": FEED_STRESS_MS,
        "slower_delay_ms": ORDER_STRESS_MS, "expiry_ms": LIQUIDITY_AGE_MS, "event_priority_ms": EVENT_PRIORITY_MS,
        "summary": {name: {rule: summarize_period(results, execution) for rule, results in rules.items()}
                    for name, rules in totals.items()},
        "by_day": by_day,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--source", choices=PROVIDERS, default="cryptohft")
    parser.add_argument("--days", nargs="+", type=date.fromisoformat, required=True)
    parser.add_argument("--windows", nargs="+", choices=("regular", "open", "premarket"), default=["regular", "open"])
    parser.add_argument("--bybit", action="store_true",
                        help="also load Bybit TSLAUSDT on full CryptoHFTData days")
    parser.add_argument("--touch", action="store_true",
                        help="use Tardis best quote updates between depth snapshots on both legs")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    model = "binance.json" if args.source == "nvda" else "tsla-execution-500ms.json"
    report = study(args.root, (Path("results") / model).read_bytes(), args.source,
                   [d.isoformat() for d in args.days], args.windows, with_bybit=args.bybit, touch=args.touch)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
