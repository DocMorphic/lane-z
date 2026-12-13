"""Reprice the frozen TSLA paper signals on historical depth and trade prints."""

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import replace
from pathlib import Path

import numpy as np

from .data import QUOTE_DTYPE, US_PER_HOUR, US_PER_MS
from .model import GRID_MS
from .replay import IocReplay, exit_delay_steps, sides
from .study import load_sessions
from .tsla_depth_data import LOTS_PER_UNIT, load_tape
from .tsla_execution import (
    EXIT_RETRY_MS, SYMBOL, check_quote_clocks, execution_summary, labels, measure, prepare, published_model,
)


HOLD_COMPARISON_MS = (5_000, 15_000, 30_000)


class DepthReplay(IocReplay):
    """Sweep recorded TSLA levels, optionally capping size using intervening prints."""

    def __init__(self, session, execution, states, trades=()):
        super().__init__(session, execution, exit_retry_ms=EXIT_RETRY_MS, require_capture=True)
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
        levels = state.asks if side > 0 else state.bids
        consumed = Counter()
        for trade in self.trades[self.print_start[index]:self.print_end[index]]:
            if trade.side == side:
                consumed[trade.price] += trade.lots
        filled = 0
        notional_lots = 0.0
        for price, size in levels:
            if side * (price - limit) > 0:
                break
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


def reprice(tape, states, trades, *, execution=None):
    simulator = DepthReplay(tape.simulator.session, execution or tape.simulator.execution, states, trades)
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


def compare_exit_holds(model, tape, states, prints):
    session, execution = tape.simulator.session, tape.simulator.execution
    longest = replace(execution, hold_ms=max(HOLD_COMPARISON_MS))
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
    for hold in HOLD_COMPARISON_MS:
        trial = reprice(restricted, states, prints, execution=replace(execution, hold_ms=hold))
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


def run(quotes, depth, raw_model, *, compare_holds=False):
    publication = json.loads(raw_model)
    execution, reference, model = published_model(publication)
    days = tuple(publication["holdout_dates"])
    sessions, quote_audit = load_sessions(quotes, days, "binance", targets=(SYMBOL,))
    check_quote_clocks(quote_audit)

    by_day = {}
    for day in days:
        states, prints, audit = load_tape(depth, day)
        tape = prepare(sessions[day, SYMBOL], reference, execution)
        if compare_holds:
            by_day[day] = {"depth_and_trades_audit": audit, **compare_exit_holds(model, tape, states, prints)}
            continue
        book = reprice(tape, states, ())
        book_and_prints = reprice(tape, states, prints)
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
        "execution_coverage": "sampled_five_level_depth_with_public_aggressor_prints",
        "frozen_model_sha256": hashlib.sha256(raw_model).hexdigest(),
        "frozen_model_qualified": publication["validation_qualified"],
        "historical_reused_holdout_dates": days,
        "quote_audit": quote_audit,
        "by_day": by_day,
    }
    if compare_holds:
        report["hold_comparison_ms"] = HOLD_COMPARISON_MS
        report["execution_coverage"] += "_with_intervening_prints_debited"
        report["comparison"] = "fixed_five_second_model_and_entry_rules_vary_only_exit_hold"
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quotes", type=Path, required=True)
    parser.add_argument("--depth", type=Path, required=True)
    parser.add_argument("--model", type=Path, default=Path("results/tsla-execution-500ms.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--compare-holds", action="store_true", help="compare 5, 15 and 30 second paper exits")
    args = parser.parse_args()
    report = run(args.quotes, args.depth, args.model.read_bytes(), compare_holds=args.compare_holds)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
