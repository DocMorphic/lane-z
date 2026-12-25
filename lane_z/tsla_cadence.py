"""Paper replay of a frozen 250 ms TSLA model evaluated every 50 ms."""

import argparse
import hashlib
import json
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import numpy as np

from .data import BINANCE, HYPERLIQUID, US_PER_MS, quote_audit, read_quotes, sample_path, timestamp
from .model import GRID_MS
from .replay import ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS, run_interleaved, sides
from .tsla_cryptohft import BN_SYMBOL, HL_SYMBOLS, load_archive
from .tsla_depth import cryptohft_session, hold_comparison_mask
from .tsla_depth_data import load_tape
from .tsla_execution import EXIT_RETRY_MS, REPLAY_FEATURES, check_quote_clocks, execution_summary, published_model
from .tsla_robustness import CHECK_MS, HOLD_MS, ReversalExit, summarize_period


CADENCE_MS = 50
FEED_STRESS_MS = 125
ORDER_STRESS_MS = 750
DEVELOPMENT = ("2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04")
RECHECK = ("2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11")
TARDIS_CHECK = ("2026-09-01", "2026-10-01", "2026-12-01")


def tardis_inputs(root, day):
    rows, files = {}, []
    markets = [(symbol, HYPERLIQUID) for symbol in HL_SYMBOLS] + [("TSLA", BINANCE)]
    for symbol, venue in markets:
        path = sample_path(root / "tardis", day, symbol, venue)
        data = read_quotes(path, symbol, venue)
        audit = quote_audit(path, data, day, symbol, venue, window=(timestamp(day, 9, 0), timestamp(day, 16, 0)))
        check_quote_clocks([audit])
        rows[symbol if venue == HYPERLIQUID else BN_SYMBOL] = data
        files.append({"file": path.relative_to(root).as_posix(), "sha256": audit["sha256"]})
    states, prints, tape = load_tape(root / "tsla-depth", day)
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


def compare(day, rows, states, prints, reference, execution, window, *, screen=False, feed_delay_ms=0):
    warmup, _, stop, _ = window_bounds(day, window)
    if feed_delay_ms:
        delayed = rows[BN_SYMBOL].copy()
        delayed["receive"] += feed_delay_ms * US_PER_MS
        rows = {**rows, BN_SYMBOL: delayed}
    schedules, results = [], {}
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
        if offset == 0:
            results["250ms"] = sim.run(signals)
            if screen:
                for name, trial in development_signals(session, forecast, execution).items():
                    results[name] = sim.run(np.where(allowed, trial, 0))
    results["50ms"] = run_interleaved(schedules)
    return results


def ledger(result, clocks):
    entries = []
    for trade in result.trades:
        index = np.searchsorted(clocks, trade.entry_time, side="right") - 1
        if index < 0:
            raise ValueError("entry before the first venue snapshot")
        entries.append({
            **asdict(trade), "net_usd": trade.net_usd,
            "book_age_at_entry_ms": (trade.entry_time - int(clocks[index])) / US_PER_MS,
        })
    return {**execution_summary([result]), "trades": entries}


def study(root, raw_model, source, days):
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
        screen = source == "cryptohft" and day in DEVELOPMENT
        daily = {"sha256": {f["file"]: f["sha256"] for f in audit["files"]}, "scenarios": {}}
        scenarios = [("regular", "regular", execution, 0)]
        if source == "cryptohft":
            scenarios += [
                ("feed_lag", "regular", execution, FEED_STRESS_MS),
                ("slower_orders", "regular", replace(execution, delay_ms=ORDER_STRESS_MS), 0),
                ("open", "open", execution, 0), ("close", "close", execution, 0),
            ]
        for name, window, order, lag in scenarios:
            runs = compare(day, rows, states, prints, reference, order, window,
                           screen=screen and name == "regular", feed_delay_ms=lag)
            scenarios_out = {}
            for key, result in runs.items():
                group = name if key in ("250ms", "50ms") else "development_only"
                totals.setdefault(group, {}).setdefault(key, []).append(result)
                if group == "development_only":
                    scenarios_out[key] = execution_summary([result])
                else:
                    scenarios_out[key] = ledger(result, clocks)
            daily["scenarios"][name] = scenarios_out
        by_day[day] = daily
    return {
        "mode": "paper_only_archive_replay", "source": source, "symbol": "xyz:TSLA",
        "model_sha256": hashlib.sha256(raw_model).hexdigest(),
        "execution": asdict(execution), "feature_step_ms": GRID_MS, "decision_step_ms": CADENCE_MS,
        "entry_limit_bps": ENTRY_LIMIT_BPS, "exit_limit_bps": EXIT_LIMIT_BPS, "exit_retry_ms": EXIT_RETRY_MS,
        "reversal_check_ms_after_fill": CHECK_MS, "extra_binance_feed_delay_ms": FEED_STRESS_MS,
        "slower_order_delay_ms": ORDER_STRESS_MS,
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
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = study(args.root, args.model.read_bytes(), args.source, [d.isoformat() for d in args.days])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
