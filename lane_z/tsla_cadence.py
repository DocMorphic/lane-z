"""Paper replay of a frozen 250 ms TSLA model evaluated every 50 ms."""

import argparse
import hashlib
import json
from copy import copy
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import numpy as np

from .data import BINANCE, HYPERLIQUID, US_PER_MS, Book, quote_audit, read_quotes, sample_path, timestamp
from .model import GRID_MS
from .replay import ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS, price_limit, run_interleaved, sides
from .tsla_arrival import EVENT_PRIORITY_MS, LIQUIDITY_AGE_MS, event_priority_stress, stale_liquidity_stress
from .tsla_cryptohft import BN_SYMBOL, HL_SYMBOLS, load_archive
from .tsla_depth import cryptohft_session, hold_comparison_mask
from .tsla_depth_data import EQUITY_TARGETS, load_tape
from .tsla_execution import EXIT_RETRY_MS, REPLAY_FEATURES, check_quote_clocks, execution_summary, published_model
from .tsla_robustness import CHECK_MS, HOLD_MS, ReversalExit, summarize_period


CADENCE_MS = 50
FEED_STRESS_MS = 125
ORDER_STRESS_MS = 750
LEADER_AGE_MS = 250
DEVELOPMENT = ("2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04")
RECHECK = ("2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11")
TARDIS_CHECK = ("2026-09-01", "2026-10-01", "2026-12-01")


def tardis_inputs(root, day, *, target="TSLA"):
    """Validate all Tardis sources against the requested market before replay."""
    if target not in EQUITY_TARGETS:
        raise ValueError("unsupported Tardis replay target")
    rows, files = {}, []
    markets = [(target, HYPERLIQUID)]
    markets.extend((symbol, HYPERLIQUID) for symbol in HL_SYMBOLS if symbol != "TSLA")
    markets.append((target, BINANCE))
    for symbol, venue in markets:
        path = sample_path(root / "tardis", day, symbol, venue)
        data = read_quotes(path, symbol, venue)
        audit = quote_audit(path, data, day, symbol, venue, window=(timestamp(day, 9, 0), timestamp(day, 16, 0)))
        check_quote_clocks([audit])
        rows[symbol if venue == HYPERLIQUID else symbol + "USDT"] = data
        files.append({"file": path.relative_to(root).as_posix(), "sha256": audit["sha256"]})
    states, prints, tape = load_tape(root / "tsla-depth", day, symbol=target)
    for source in tape["files"].values():
        files.append({"file": "tsla-depth/" + source["file"], "sha256": source["sha256"]})
    return rows, states, prints, {"files": files}


def window_bounds(day, window):
    """Return feature start, first decision, decision stop and optional flat deadline."""
    if window == "regular":
        start = timestamp(day, 9, 35)
        return start, start, timestamp(day, 15, 55), None
    if window == "open":
        start, stop = timestamp(day, 9, 30), timestamp(day, 9, 35)
    elif window == "close":
        start, stop = timestamp(day, 15, 57), timestamp(day, 16, 0)
    else:
        raise ValueError(f"unknown window {window}")
    return start - 60_000 * US_PER_MS, start, stop, stop


def eligible_for_window(session, execution, last_depth, window):
    _, start, _, flat_by = window_bounds(session.day, window)
    limit = min(last_depth, flat_by - 1) if flat_by is not None else last_depth
    return (session.grid >= start) & hold_comparison_mask(session, execution, limit)


def development_signals(session, forecast, execution):
    """Two rejected entry screens. Both are restricted to development in the study."""
    def feature(name):
        return session.features.cross[:, REPLAY_FEATURES.index(name)]

    def first(direction):
        return np.where(direction != np.r_[0, direction[:-1]], direction, 0).astype(np.int8)

    basis = feature("relative_basis_bps")
    gap = sides(session, basis, ENTRY_LIMIT_BPS, fee_bps=execution.fee_bps, slippage_bps=execution.slippage_bps)
    gap = np.where(gap * forecast > 0, gap, 0)
    leader = feature("binance_ret_5s")
    sign = np.sign(leader)
    spread = feature("spread")
    move = sign * feature("ret_5s")
    costs = spread + 2 * (execution.fee_bps + execution.slippage_bps)
    aligned = (
        (spread <= 2) & (abs(leader) > 2 * costs) & (move >= 0) & (move < abs(leader))
        & (sign * feature("ofi_1s") > 0) & (sign * feature("binance_ofi_1s") > 0)
        & (sign * feature("imbalance") >= 0.5)
    )
    return {"basis": first(gap), "momentum": first(np.where(aligned, sign, 0))}


def competing_prints_first(sim, print_times):
    """Stress only. Give trades in the next 50 ms priority over our paper order.

    This changes execution depth on both legs. It never credits newer displayed
    liquidity or changes receipt-time features, order limits or the strategy.
    """
    stressed = copy(sim)
    stressed.print_end = np.searchsorted(print_times, sim.arrival + CADENCE_MS * US_PER_MS, side="right")
    return stressed


def compare(day, rows, states, prints, reference, execution, window, *, screen=False, feed_delay_ms=0,
            arrival_stress=False):
    warmup, _, stop, _ = window_bounds(day, window)
    if feed_delay_ms:
        delayed = rows[BN_SYMBOL].copy()
        delayed["receive"] += feed_delay_ms * US_PER_MS
        rows = {**rows, BN_SYMBOL: delayed}
    schedules, guarded, stressed, results = [], [], [], {}
    leader = Book.observed(rows[BN_SYMBOL])
    print_times = np.array([trade.venue for trade in prints], dtype=np.int64)
    audit_arrival = not feed_delay_ms and execution.delay_ms == 500 and window != "close"
    for offset in range(0, GRID_MS, CADENCE_MS):
        # Each phase looks back on the training grid. Interleaving the raw
        # features first would accidentally shrink 5-second returns to 1 second.
        session = cryptohft_session(day, rows, window=(warmup + offset * US_PER_MS, stop))
        allowed = eligible_for_window(session, execution, states[-1].venue, window)
        forecast = reference.predict(session.features.cross)
        direction = sides(session, forecast, 0, fee_bps=execution.fee_bps, slippage_bps=execution.slippage_bps)
        sim = ReversalExit(session, execution, states, prints)
        signals = np.where(allowed, direction, 0)
        schedules.append((sim, signals))
        if window != "close":
            _, timely = leader.asof(session.grid, LEADER_AGE_MS * US_PER_MS)
            guarded.append((sim, np.where(timely, signals, 0)))
        if audit_arrival:
            stressed.append((competing_prints_first(sim, print_times), signals))
        if offset == 0:
            results["250ms"] = sim.run(signals)
            if screen:
                for name, trial in development_signals(session, forecast, execution).items():
                    results[name] = sim.run(np.where(allowed, trial, 0))
    results["50ms"] = run_interleaved(schedules)
    if guarded:
        results["50ms_age_guard"] = run_interleaved(guarded)
    if stressed:
        results["50ms_competing_trades"] = run_interleaved(stressed)
    if arrival_stress and audit_arrival:
        for label, stress in (("stale_liquidity", stale_liquidity_stress), ("event_priority", event_priority_stress)):
            results[f"50ms_{label}"] = run_interleaved([(stress(sim), signals) for sim, signals in schedules])
    return results


def next_snapshot(trade, states, index, observed, order):
    """Ex-post data-quality check only. Never feed this back into a signal or fill."""
    if index == len(states):
        return None
    state = states[index]
    lag = state.venue - trade.entry_time
    if lag > order.max_venue_age_ms * US_PER_MS or not state.asks or not state.bids:
        return None
    quote, valid = observed.asof(np.array([trade.decision]), order.max_venue_age_ms * US_PER_MS)
    if not valid[0]:
        raise ValueError("entry missing its decision quote")
    reference = quote["ask" if trade.side > 0 else "bid"][0]
    limit = price_limit(reference, trade.side, ENTRY_LIMIT_BPS)
    levels = state.asks if trade.side > 0 else state.bids
    lots = sum(size for price, size in levels if trade.side * (price - limit) <= 0)
    return {
        "lag_ms": lag / US_PER_MS,
        "enough_size_within_original_limit": lots >= round(trade.size / order.lot_size),
    }


def ledger(result, clocks, states, observed, order):
    entries = []
    for trade in result.trades:
        index = np.searchsorted(clocks, trade.entry_time, side="right") - 1
        if index < 0:
            raise ValueError("entry before the first venue snapshot")
        entries.append({
            **asdict(trade), "net_usd": trade.net_usd,
            "book_age_at_entry_ms": (trade.entry_time - int(clocks[index])) / US_PER_MS,
            "next_snapshot_diagnostic": next_snapshot(trade, states, index + 1, observed, order),
        })
    return {**execution_summary([result]), "trades": entries}


def sample_label(source, days):
    if source == "tardis" and tuple(days) == TARDIS_CHECK:
        return "secondary_source"
    if source == "cryptohft":
        if tuple(days) == DEVELOPMENT:
            return "development"
        if tuple(days) == RECHECK:
            return "reused_second_week"
        if tuple(days) == ("2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17",
                           "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"):
            return "excluded_date_mismatch_diagnostic"
    return "custom_replay"


def study(root, raw_model, source, days, *, arrival_stress=False):
    published = json.loads(raw_model)
    execution, reference, _ = published_model(published)
    execution = replace(execution, hold_ms=HOLD_MS)
    if not days or list(days) != sorted(set(days)) or min(days) <= max(published["validation_dates"]):
        raise ValueError("provide distinct ascending dates after model validation")
    loader = {"cryptohft": load_archive, "tardis": tardis_inputs}[source]
    by_day, totals = {}, {}
    for day in days:
        rows, states, prints, audit = loader(root, day)
        clocks = np.array([s.venue for s in states], dtype=np.int64)
        observed = Book.observed(rows["TSLA"])
        screen = source == "cryptohft" and day in DEVELOPMENT
        daily = {"sha256": {f["file"]: f["sha256"] for f in audit["files"]}, "scenarios": {}}
        scenarios = [("regular", "regular", execution, 0)]
        if source == "cryptohft":
            scenarios += [
                ("feed_lag", "regular", execution, FEED_STRESS_MS),
                ("slower_orders", "regular", replace(execution, delay_ms=ORDER_STRESS_MS), 0),
                ("open", "open", execution, 0), ("close", "close", execution, 0),
                ("open_feed_lag", "open", execution, FEED_STRESS_MS),
                ("open_slower_orders", "open", replace(execution, delay_ms=ORDER_STRESS_MS), 0),
            ]
        else:
            scenarios.append(("open", "open", execution, 0))
        for name, window, order, lag in scenarios:
            runs = compare(day, rows, states, prints, reference, order, window,
                           screen=screen and name == "regular", feed_delay_ms=lag, arrival_stress=arrival_stress)
            scenarios_out = {}
            for key, result in runs.items():
                group = "development_only" if key in ("basis", "momentum") else name
                totals.setdefault(group, {}).setdefault(key, []).append(result)
                if group == "development_only":
                    scenarios_out[key] = execution_summary([result])
                else:
                    scenarios_out[key] = ledger(result, clocks, states, observed, order)
            daily["scenarios"][name] = scenarios_out
        by_day[day] = daily
    checks = {"max_binance_age_ms": LEADER_AGE_MS, "competing_prints_ms": CADENCE_MS}
    if arrival_stress:
        checks.update({"liquidity_age_ms": LIQUIDITY_AGE_MS, "event_priority_ms": EVENT_PRIORITY_MS})
    return {
        "mode": "paper_only_archive_replay", "source": source, "symbol": "xyz:TSLA",
        "sample": sample_label(source, days),
        "model_sha256": hashlib.sha256(raw_model).hexdigest(),
        "execution": asdict(execution), "feature_step_ms": GRID_MS, "decision_step_ms": CADENCE_MS,
        "entry_limit_bps": ENTRY_LIMIT_BPS, "exit_limit_bps": EXIT_LIMIT_BPS, "exit_retry_ms": EXIT_RETRY_MS,
        "reversal_check_ms_after_fill": CHECK_MS, "extra_binance_feed_delay_ms": FEED_STRESS_MS,
        "slower_order_delay_ms": ORDER_STRESS_MS,
        "exploratory_checks": checks,
        "summary": {name: {rule: summarize_period(results, execution) for rule, results in rules.items()}
                    for name, rules in totals.items()},
        "by_day": by_day,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="CryptoHFTData root or parent of tardis and tsla-depth")
    parser.add_argument("--source", choices=("cryptohft", "tardis"), default="cryptohft")
    parser.add_argument("--model", type=Path, default=Path("results/tsla-execution-500ms.json"))
    parser.add_argument("--days", nargs="+", type=date.fromisoformat, required=True)
    parser.add_argument("--arrival-stress", action="store_true",
                        help="also stress stale liquidity and event priority in regular and opening sessions")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = study(args.root, args.model.read_bytes(), args.source, [d.isoformat() for d in args.days],
                   arrival_stress=args.arrival_stress)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
