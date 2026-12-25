"""Audit paper TSLA fills and compare a single early exit with the 30s hold."""

import argparse
import hashlib
import json
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import numpy as np

from .data import BPS
from .model import GRID_MS
from .replay import ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS, sides
from .tsla_cryptohft import load_archive
from .tsla_depth import DepthReplay, cryptohft_session, hold_comparison_mask
from .tsla_execution import EXIT_RETRY_MS, REPLAY_FEATURES, execution_summary, published_model


CHECK_MS = 5_000
HOLD_MS = 30_000
LEADER = REPLAY_FEATURES.index("binance_ret_5s")


class ReversalExit(DepthReplay):
    """Check the leader once, five seconds after the simulated entry fill."""

    def exit_send_index(self, index, side):
        offset, remainder = divmod(self.execution.delay_ms + CHECK_MS, GRID_MS)
        if remainder:
            raise ValueError("the exit check must align with the decision grid")
        check = index + offset
        # Both endpoints of this return use only quotes received by check time.
        if side * self.session.features.cross[check, LEADER] < 0:
            return check
        return super().exit_send_index(index, side)


def day_replays(session, states, prints, reference, execution):
    forecast = reference.predict(session.features.cross)
    raw = sides(session, forecast, 0, fee_bps=execution.fee_bps, slippage_bps=execution.slippage_bps)
    output = {}
    for latency in (execution.delay_ms, 750):
        order = replace(execution, delay_ms=latency)
        eligible = hold_comparison_mask(session, order, states[-1].venue)
        signals = np.where(eligible, raw, 0)
        if latency == execution.delay_ms:
            legacy = DepthReplay(session, order, states, prints, legacy_exact_prints=True)
            output["legacy_exact_only_500ms"] = legacy.run(signals)
        for label, cls in (("fixed", DepthReplay), ("reversal", ReversalExit)):
            output[f"{label}_{latency}ms"] = cls(session, order, states, prints).run(signals)
    return output, int((session.can_signal & np.isfinite(forecast)).sum())


def summarize_period(days, execution):
    """Reprice actual turnover, retaining the original trading decisions."""
    stats = execution_summary(days)
    if not stats["scoreable"]:
        # Keep the diagnostic ledger, never score an incomplete period as profit.
        return {"scoreable": False, "closed_only": stats}
    trades = [trade for day in days for trade in day.trades]
    daily = [sum(t.net_usd for t in day.trades) for day in days]
    net, gross = stats["net_usd"], stats["gross_before_fees_usd"]
    turnover = sum(2 * t.entry_usd + t.side * t.gross_usd for t in trades)
    stats.update({
        "positive_days": sum(x > 0 for x in daily),
        "negative_days": sum(x < 0 for x in daily),
        "zero_fill_days": sum(not d.trades for d in days),
        "net_without_best_day_usd": net - max(daily),
        "net_without_best_trade_usd": net - max((t.net_usd for t in trades), default=0),
        "turnover_usd": turnover,
        "after_fees_before_reserve_usd": gross - stats["fees_usd"],
        "break_even_slippage_bps_per_leg": gross * BPS / turnover - execution.fee_bps if turnover else None,
        "net_at_1bp_slippage_per_leg_usd": gross - turnover * (execution.fee_bps + 1) / BPS,
        "net_at_9bp_fee_per_leg_usd": gross - turnover * (9 + execution.slippage_bps) / BPS,
        "early_closes": sum(t.exit_time - t.entry_time < HOLD_MS * 1_000 for t in trades),
    })
    return stats


def study(root, raw_model, days):
    published = json.loads(raw_model)
    execution, reference, _ = published_model(published)
    execution = replace(execution, hold_ms=HOLD_MS)
    if not days or list(days) != sorted(set(days)) or min(days) <= max(published["holdout_dates"]):
        raise ValueError("provide distinct, ascending session dates after the original holdout")
    by_day, periods = {}, {}
    for day in days:
        rows, states, prints, audit = load_archive(root, day)
        session = cryptohft_session(day, rows)
        runs, coverage = day_replays(session, states, prints, reference, execution)
        by_day[day] = {
            "decision_grid_rows": int(session.can_signal.sum()),
            "usable_forecast_rows": coverage,
            "sha256": {f["file"]: f["sha256"] for f in audit["files"]},
            "snapshots": len(states),
            "prints": len(prints),
            "rules": {},
        }
        for rule, result in runs.items():
            periods.setdefault(rule, []).append(result)
            by_day[day]["rules"][rule] = {
                **execution_summary([result]),
                "trades": [dict(asdict(t), net_usd=t.net_usd) for t in result.trades],
            }
    return {
        "mode": "paper_only_archive_replay", "symbol": "xyz:TSLA",
        "source": "CryptoHFTData", "frozen_model_sha256": hashlib.sha256(raw_model).hexdigest(),
        "execution": asdict(execution), "entry_limit_bps": ENTRY_LIMIT_BPS, "exit_limit_bps": EXIT_LIMIT_BPS,
        "retry_ms": EXIT_RETRY_MS, "reversal_check_ms_after_fill": CHECK_MS,
        "latency_stress_ms": 750, "print_adjustment": "exact_and_trade_through_except_legacy",
        "summary": {rule: summarize_period(days, execution) for rule, days in periods.items()},
        "by_day": by_day,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cryptohft", type=Path, required=True)
    parser.add_argument("--model", type=Path, default=Path("results/tsla-execution-500ms.json"))
    parser.add_argument("--days", nargs="+", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = study(args.cryptohft, args.model.read_bytes(), [d.isoformat() for d in args.days])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
