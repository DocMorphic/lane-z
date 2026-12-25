"""Reprice the frozen TSLA paper signals on historical depth and trade prints."""

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np

from .data import QUOTE_DTYPE, US_PER_HOUR, US_PER_MS, Book, timestamp
from .model import GRID_MS, binance_features, features, local_features
from .replay import EXIT_BUFFER_MS, IocReplay, Session, exit_delay_steps, sides
from .study import load_sessions
from .tsla_depth_data import LOTS_PER_UNIT, load_tape
from .tsla_execution import (
    EXIT_RETRY_MS, SYMBOL, check_quote_clocks, execution_summary, labels, measure, prepare, published_model,
)


HOLD_COMPARISON_MS = (5_000, 15_000, 30_000)


class DepthReplay(IocReplay):
    """Sweep recorded TSLA levels, optionally capping size using intervening prints."""

    max_liquidity_age_ms = None

    def __init__(self, session, execution, states, trades=(), *, legacy_exact_prints=False):
        super().__init__(session, execution, exit_retry_ms=EXIT_RETRY_MS, require_capture=True)
        self.legacy_exact_prints = legacy_exact_prints
        self.states = states
        self.trades = trades
        times = np.array([state.venue for state in states], dtype=np.int64)
        self.state_index = np.searchsorted(times, self.arrival, side="right") - 1
        self.quotes = np.fromiter(
            (top_quote(states[i]) for i in np.maximum(self.state_index, 0)),
            dtype=QUOTE_DTYPE, count=len(self.arrival),
        )
        self.valid = (
            (self.state_index >= 0)
            & (self.arrival <= times[-1])
            & (self.arrival - self.quotes["venue"] <= execution.max_venue_age_ms * US_PER_MS)
            & (self.quotes["bid"] > 0) & (self.quotes["ask"] > self.quotes["bid"])
        )
        trade_times = np.array([trade.venue for trade in trades], dtype=np.int64)
        # A book message describes the post-update state. Equal-time prints may
        # already be reflected in it, so only debit trades after that message.
        self.print_start = np.searchsorted(trade_times, self.quotes["venue"], side="right")
        self.print_end = np.searchsorted(trade_times, self.arrival, side="right")

    def cross(self, index, side, limit, requested, debits=None):
        if not self.valid[index]:
            return 0, 0.0
        state = self.states[self.state_index[index]]
        if self.max_liquidity_age_ms is not None:
            if self.arrival[index] - state.venue > self.max_liquidity_age_ms * US_PER_MS:
                return 0, 0.0
        intervening = self.trades[self.print_start[index]:self.print_end[index]]
        return sweep_depth(state, intervening, side, limit, requested, debits,
                           legacy_exact_prints=self.legacy_exact_prints)


def sweep_depth(state, intervening, side, limit, requested, debits=None, *, legacy_exact_prints=False):
    """Sweep a valid snapshot after debiting prints since its venue timestamp."""
    levels = state.asks if side > 0 else state.bids
    consumed = Counter()
    # Signed prices increase from best to worst on either side. A later
    # buy above an ask (sell below a bid) rules out that resting size.
    # An opposing trade at the level also shows it changed sides.
    swept = changed_side = -np.inf
    for trade in intervening:
        if trade.side == side:
            consumed[trade.price] += trade.lots
            swept = max(swept, side * trade.price)
        else:
            changed_side = max(changed_side, side * trade.price)
    filled = 0
    notional_lots = 0.0
    for price, size in levels:
        if side * (price - limit) > 0:
            break
        if not legacy_exact_prints and (side * price < swept or side * price <= changed_side):
            continue
        already_used = debits.get(price, 0) if debits is not None else 0
        remaining = max(0, size - consumed[price] - already_used)
        lots = min(requested - filled, remaining)
        if lots and debits is not None:
            # A subsequent aggregate size increase does not identify new
            # orders. Do not reuse simulated close volume at this price.
            debits[price] = already_used + lots
        filled += lots
        notional_lots += lots * price
        if filled == requested:
            break
    return filled, notional_lots / filled if filled else 0.0


def top_quote(state):
    bid, bid_lots = state.bids[0] if state.bids else (0.0, 0)
    ask, ask_lots = state.asks[0] if state.asks else (0.0, 0)
    return state.venue, state.receipt, bid, ask, bid_lots / LOTS_PER_UNIT, ask_lots / LOTS_PER_UNIT


def reprice(tape, states, trades, *, execution=None, legacy_exact_prints=False):
    simulator = DepthReplay(
        tape.simulator.session, execution or tape.simulator.execution, states, trades,
        legacy_exact_prints=legacy_exact_prints,
    )
    filled, net = labels(simulator, tape.indices, tape.direction)
    return replace(tape, simulator=simulator, filled=filled, net=net)


def paired_entries(before, after):
    """Compare filled size and availability for exactly the same candidate timestamps."""
    known = larger = smaller = newly_filled = no_longer_filled = 0
    for index in before.indices:
        if not (before.simulator.valid[index] and after.simulator.valid[index]):
            continue
        known += 1
        side = int(before.direction[index])
        _, old_size, _ = before.simulator.enter(index, side)
        _, size, _ = after.simulator.enter(index, side)
        larger += int(size > old_size)
        smaller += int(size < old_size)
        newly_filled += int(size > 0 and old_size == 0)
        no_longer_filled += int(old_size > 0 and size == 0)
    return {
        "jointly_known": known,
        "larger_fills": larger,
        "smaller_fills": smaller,
        "newly_filled": newly_filled,
        "lost_fills": no_longer_filled,
    }


def results(model, tape):
    report = measure(model, [tape], include_trades=True)
    # This stress submits the existing 1 bp candidate screen without either
    # profit gate. It audits opportunities even if the frozen policy stays flat.
    result = tape.simulator.run(tape.direction)
    report["ungated_candidate_diagnostic"] = execution_summary([result])
    report["ungated_candidate_diagnostic"]["entry_fills"] = result.attempts - result.missed_entries
    return report


def hold_comparison_mask(session, execution, last_depth):
    """Keep enough time for the longest exit and retry before funding and tape end."""
    horizon = (exit_delay_steps(execution) * GRID_MS + execution.delay_ms + EXIT_RETRY_MS) * US_PER_MS
    latest = session.grid + horizon
    return (
        session.can_signal & (latest < session.grid[-1]) & (latest <= last_depth)
        & (session.grid // US_PER_HOUR == latest // US_PER_HOUR)
    )


def compare_exit_holds(model, tape, states, prints, holds=HOLD_COMPARISON_MS, *, legacy_exact_prints=False):
    session, execution = tape.simulator.session, tape.simulator.execution
    longest = replace(execution, hold_ms=max(holds))
    eligible = hold_comparison_mask(session, longest, states[-1].venue)
    keep = eligible[tape.indices]
    original = sides(
        session, tape.midpoint_forecast, 0.0,
        fee_bps=execution.fee_bps, slippage_bps=execution.slippage_bps,
    )
    restricted = replace(
        tape, indices=tape.indices[keep], matrix=tape.matrix[keep],
        filled=tape.filled[keep], net=tape.net[keep],
        direction=np.where(eligible, tape.direction, 0),
        midpoint_forecast=np.where(eligible, tape.midpoint_forecast, np.nan),
    )
    variants = {}
    for hold in holds:
        trial = reprice(
            restricted, states, prints, execution=replace(execution, hold_ms=hold),
            legacy_exact_prints=legacy_exact_prints,
        )
        summary = results(model, trial)
        variants[str(hold)] = {
            "frozen_model": summary["model"],
            "matched_cost_midpoint_baseline": summary["matched_cost_midpoint_baseline"],
            "ungated_candidate_diagnostic": summary["ungated_candidate_diagnostic"],
            "closed_trades": summary["by_day"][session.day]["closed_trades"],
        }
    return {
        "common_candidates": len(restricted.indices),
        "candidates_excluded_by_common_window": int((~keep).sum()),
        "midpoint_signals_excluded_by_common_window": int(np.count_nonzero(original[~eligible])),
        "by_hold_ms": variants,
    }


def score_fresh_30s(session, execution, reference, model, states, prints, *, legacy_exact_prints=False):
    tape = prepare(session, reference, execution)
    usable = session.can_signal & np.isfinite(tape.midpoint_forecast)
    return {
        "decision_grid_rows": int(session.can_signal.sum()),
        "usable_forecast_rows": int(usable.sum()),
        **compare_exit_holds(model, tape, states, prints, (30_000,), legacy_exact_prints=legacy_exact_prints),
    }


def run(quotes, depth, raw_model, *, compare_holds=False, fresh_sessions=(), legacy_exact_prints=False):
    publication = json.loads(raw_model)
    execution, reference, model = published_model(publication)
    holdout = tuple(publication["holdout_dates"])
    days = fresh_sessions or holdout
    if fresh_sessions and min(fresh_sessions) <= max(holdout):
        raise ValueError("fresh session dates must be later than the historical holdout")
    sessions, quote_audit = load_sessions(quotes, days, "binance", targets=(SYMBOL,))
    check_quote_clocks(quote_audit)

    by_day = {}
    for day in days:
        states, prints, audit = load_tape(depth, day)
        session = sessions[day, SYMBOL]
        if fresh_sessions:
            by_day[day] = {
                "depth_and_trades_audit": audit,
                **score_fresh_30s(
                    session, execution, reference, model, states, prints, legacy_exact_prints=legacy_exact_prints,
                ),
            }
            continue
        tape = prepare(session, reference, execution)
        if compare_holds:
            by_day[day] = {
                "depth_and_trades_audit": audit,
                **compare_exit_holds(model, tape, states, prints, legacy_exact_prints=legacy_exact_prints),
            }
            continue
        book = reprice(tape, states, ())
        book_and_prints = reprice(tape, states, prints, legacy_exact_prints=legacy_exact_prints)
        by_day[day] = {
            "depth_and_trades_audit": audit,
            "bbo": results(model, tape),
            "reconstructed_depth": results(model, book),
            "depth_debited_by_intervening_prints": results(model, book_and_prints),
            "matched_candidates_bbo_to_depth": paired_entries(tape, book),
            "matched_candidates_depth_to_print_adjusted": paired_entries(book, book_and_prints),
        }
    report = {
        "mode": "paper_only",
        "symbol": SYMBOL,
        "execution": publication["execution"],
        "print_adjustment": "exact_only" if legacy_exact_prints else "exact_and_trade_through",
        "execution_coverage": "sampled_five_level_depth_with_public_aggressor_prints",
        "frozen_model_sha256": hashlib.sha256(raw_model).hexdigest(),
        "frozen_model_qualified": publication["validation_qualified"],
        "historical_reused_holdout_dates": holdout,
        "quote_audit": quote_audit,
        "by_day": by_day,
    }
    if compare_holds:
        report["hold_comparison_ms"] = HOLD_COMPARISON_MS
        report["execution_coverage"] += "_with_intervening_prints_debited"
        report["comparison"] = "fixed_five_second_model_and_entry_rules_vary_only_exit_hold"
    if fresh_sessions:
        report["fresh_archival_sessions"] = days
        report["exit_hold_ms"] = 30_000
        report["data_source"] = "tardis_bbo_depth_and_trades"
        report["execution_coverage"] += "_with_intervening_prints_debited"
    return report


def cryptohft_session(day, rows, *, window=None):
    start, end = window or (timestamp(day, 9, 35), timestamp(day, 15, 55))
    grid = np.arange(start, end + EXIT_BUFFER_MS * US_PER_MS, GRID_MS * US_PER_MS)
    observed = {symbol: local_features(Book.observed(quotes), grid) for symbol, quotes in rows.items()}
    local = features(observed[SYMBOL], observed["XYZ100"], [observed["AAPL"], observed["MSFT"]])
    cross = binance_features(local, observed["TSLAUSDT"])
    return Session(day, SYMBOL, grid, end, cross, Book.executed(rows[SYMBOL]))


def run_cryptohft(root, raw_model, days, *, legacy_exact_prints=False):
    from .tsla_cryptohft import load_archive

    publication = json.loads(raw_model)
    execution, reference, model = published_model(publication)
    holdout = tuple(publication["holdout_dates"])
    if not days or min(days) <= max(holdout):
        raise ValueError("CryptoHFTData replay requires session dates later than the historical holdout")
    by_day = {}
    for day in days:
        rows, states, prints, audit = load_archive(root, day)
        session = cryptohft_session(day, rows)
        by_day[day] = {
            "depth_and_trades_audit": audit,
            **score_fresh_30s(
                session, execution, reference, model, states, prints, legacy_exact_prints=legacy_exact_prints,
            ),
        }
    return {
        "mode": "paper_only",
        "symbol": SYMBOL,
        "data_source": "cryptohft_depth_derived_quotes_and_trades",
        "execution": publication["execution"],
        "exit_hold_ms": 30_000,
        "print_adjustment": "exact_only" if legacy_exact_prints else "exact_and_trade_through",
        "execution_coverage": "sampled_five_level_depth_with_intervening_prints_debited",
        "frozen_model_sha256": hashlib.sha256(raw_model).hexdigest(),
        "frozen_model_qualified": publication["validation_qualified"],
        "historical_reused_holdout_dates": holdout,
        "fresh_archival_sessions": days,
        "by_day": by_day,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quotes", type=Path, help="directory of Tardis best quotes")
    parser.add_argument("--depth", type=Path, help="directory of Tardis depth and trade files")
    parser.add_argument("--cryptohft", type=Path, help="root of the CryptoHFTData hourly Parquet files")
    parser.add_argument("--model", type=Path, default=Path("results/tsla-execution-500ms.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--legacy-exact-prints", action="store_true",
                        help="reproduce older reports that only debit identical trade prices")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--compare-holds", action="store_true", help="compare 5, 15 and 30 second paper exits")
    mode.add_argument("--fresh-30s", nargs="+", type=date.fromisoformat, metavar="DATE",
                      help="replay later dates with the frozen entry rules and a 30 second exit")
    args = parser.parse_args()
    days = tuple(sorted({day.isoformat() for day in args.fresh_30s or ()}))
    if args.cryptohft:
        if not days or args.quotes or args.depth:
            parser.error("--cryptohft requires --fresh-30s and replaces --quotes and --depth")
        report = run_cryptohft(
            args.cryptohft, args.model.read_bytes(), days, legacy_exact_prints=args.legacy_exact_prints,
        )
    else:
        if not args.quotes or not args.depth:
            parser.error("--quotes and --depth are required for Tardis replay")
        report = run(
            args.quotes, args.depth, args.model.read_bytes(), compare_holds=args.compare_holds,
            fresh_sessions=days, legacy_exact_prints=args.legacy_exact_prints,
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
