"""Fit and replay a paper TSLA fill and after-cost P&L model at 500 ms."""

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

import numpy as np

from .data import US_PER_HOUR, US_PER_MS
from .forward import frozen_models, utc_window
from .model import Ridge
from .replay import (
    ENTRY_LIMIT_BPS, EXIT_LIMIT_BPS, SPREAD_CAP_BPS, Execution, IocReplay, sides, summarize,
)
from .study import MIN_VALIDATION_TRADES, STUDIES, feature_names, load_sessions


SYMBOL = "TSLA"
SPLIT = STUDIES["binance"]
EXECUTION = Execution(hold_ms=5_000, delay_ms=500, fee_bps=0.9, slippage_bps=0.5)
EXIT_RETRY_MS = 10_000
SCREEN_BPS = 1.0
VERSION = 1
REGULARIZATION = 0.1
REPLAY_FEATURES = feature_names("binance")["cross"]
DIRECTIONAL_FEATURES = ("imbalance", "ofi_1s", "binance_ret_250ms", "binance_target_gap_1s")
FEATURES = (
    "abs_frozen_midpoint_forecast_bps", "side", "spread_bps", "volatility_5s",
    "hyperliquid_quote_age_ms", "log1p_displayed_entry_size",
    *(f"side_times_{name}" for name in DIRECTIONAL_FEATURES),
)


def labels(simulator, indices, direction):
    """Use one independent IOC attempt per row without changing later examples."""
    filled = np.full(len(indices), np.nan)
    net = np.full(len(indices), np.nan)
    for row, index in enumerate(indices):
        if not simulator.valid[index]:
            continue
        side = int(direction[index])
        _, lots, price = simulator.enter(index, side)
        filled[row] = bool(lots)
        if not lots:
            net[row] = 0.0
            continue
        trade = simulator.close(index, side, lots, price)
        if trade and trade.entry_time // US_PER_HOUR == trade.exit_time // US_PER_HOUR:
            net[row] = trade.net_usd
    return filled, net


def sigmoid(logit):
    return 1 / (1 + np.exp(-np.clip(logit, -36, 36)))


def fit_fill_probability(matrix, target):
    """Regularized logistic regression on valid arrival labels."""
    if len(np.unique(target)) != 2:
        raise ValueError("the training cohort needs both known fills and misses")
    center = matrix.mean(axis=0)
    scale = matrix.std(axis=0)
    scale[scale < 1e-12] = 1
    design = np.column_stack([np.ones(len(matrix)), np.clip((matrix - center) / scale, -8, 8)])
    penalty = np.eye(design.shape[1]) * REGULARIZATION * len(matrix)
    penalty[0, 0] = 0
    weights = np.zeros(design.shape[1])
    for _ in range(20):
        probability = sigmoid(design @ weights)
        variance = probability * (1 - probability)
        gradient = design.T @ (probability - target) + penalty @ weights
        curvature = design.T @ (variance[:, None] * design) + penalty
        step = np.linalg.solve(curvature, gradient)
        weights -= step
        if np.max(np.abs(step)) < 1e-8:
            return Ridge(center, scale, weights[1:], float(weights[0]))
    raise ValueError("fill model did not converge")


@dataclass(frozen=True)
class Candidates:
    simulator: IocReplay
    indices: np.ndarray
    direction: np.ndarray
    matrix: np.ndarray
    filled: np.ndarray
    net: np.ndarray
    midpoint_forecast: np.ndarray


def prepare(session, reference, execution):
    simulator = IocReplay(session, execution, exit_retry_ms=EXIT_RETRY_MS, require_capture=True)
    observed = session.features.quote
    original = session.features.cross
    midpoint_forecast = reference.predict(original)
    spread = original[:, REPLAY_FEATURES.index("spread")]
    indices = np.flatnonzero(
        session.can_signal & np.isfinite(original).all(axis=1)
        & (abs(midpoint_forecast) > SCREEN_BPS) & (spread <= SPREAD_CAP_BPS)
    )
    direction = np.zeros(len(session.grid), dtype=np.int8)
    side = np.sign(midpoint_forecast[indices]).astype(np.int8)
    direction[indices] = side
    depth = np.where(side > 0, observed["ask_size"][indices], observed["bid_size"][indices])
    age = (session.grid[indices] - observed["venue"][indices]) / US_PER_MS
    matrix = np.column_stack([
        abs(midpoint_forecast[indices]),
        side,
        spread[indices],
        original[indices, REPLAY_FEATURES.index("volatility_5s")],
        age,
        np.log1p(depth),
        *(side * original[indices, REPLAY_FEATURES.index(name)] for name in DIRECTIONAL_FEATURES),
    ])
    filled, net = labels(simulator, indices, direction)
    return Candidates(simulator, indices, direction, matrix, filled, net, midpoint_forecast)


@dataclass(frozen=True)
class Model:
    fill_logit: Ridge
    closed_pnl: Ridge
    training_fill_rate: float
    training_closed_pnl_usd: float

    def predict(self, matrix):
        probability = sigmoid(self.fill_logit.predict(matrix))
        closed_pnl = self.closed_pnl.predict(matrix)
        return probability, closed_pnl, probability * closed_pnl


def fit(candidates):
    matrix = np.concatenate([tape.matrix for tape in candidates])
    filled = np.concatenate([tape.filled for tape in candidates])
    net = np.concatenate([tape.net for tape in candidates])
    known = np.isfinite(filled)
    closed = (filled == 1) & np.isfinite(net)
    if not closed.any():
        raise ValueError("the training cohort has no known completed fills")
    return Model(
        fit_fill_probability(matrix[known], filled[known]),
        Ridge.fit([matrix[closed]], [net[closed]], regularization=REGULARIZATION),
        float(filled[known].mean()),
        float(net[closed].mean()),
    )


def measure(model, candidates, *, include_predictions=False, include_trades=False):
    executions, baseline, daily = [], [], {}
    predictions = []
    errors, base_errors, pnl_errors, base_pnl_errors = [], [], [], []
    for tape in candidates:
        simulator = tape.simulator
        session, execution = simulator.session, simulator.execution
        probability, conditional, expected = model.predict(tape.matrix)
        selected = (expected > 0) & (probability >= model.training_fill_rate)
        directions = np.zeros_like(tape.direction)
        chosen = tape.indices[selected]
        directions[chosen] = tape.direction[chosen]
        result = simulator.run(directions)
        original = simulator.run(sides(
            session, tape.midpoint_forecast, 0.0,
            fee_bps=execution.fee_bps, slippage_bps=execution.slippage_bps,
        ))
        executions.append(result)
        baseline.append(original)
        known = np.isfinite(tape.filled)
        closed = (tape.filled == 1) & np.isfinite(tape.net)
        errors.extend(np.square(probability[known] - tape.filled[known]))
        base_errors.extend(np.square(model.training_fill_rate - tape.filled[known]))
        pnl_errors.extend(np.square(conditional[closed] - tape.net[closed]))
        base_pnl_errors.extend(np.square(model.training_closed_pnl_usd - tape.net[closed]))
        daily[session.day] = {
            "candidates": len(tape.indices),
            "unknown_arrivals": int((~known).sum()),
            "entry_fills": int((tape.filled == 1).sum()),
            "fills_without_scored_exit": int(((tape.filled == 1) & ~closed).sum()),
            "signals_passing_both_gates": int(selected.sum()),
            "model": execution_summary([result]),
            "matched_cost_midpoint_baseline": execution_summary([original]),
        }
        if include_trades:
            daily[session.day]["closed_trades"] = {
                name: [dict(asdict(trade), net_usd=trade.net_usd) for trade in replay_result.trades]
                for name, replay_result in (("model", result), ("matched_cost_midpoint_baseline", original))
            }
        if include_predictions:
            for index, p, net, score, eligible in zip(tape.indices, probability, conditional, expected, selected):
                predictions.append({
                    "decision_unix_us": int(session.grid[index]),
                    "side": "long" if tape.direction[index] > 0 else "short",
                    "fill_probability_500ms": float(p),
                    "predicted_net_usd_if_closed": float(net),
                    "expected_net_usd_assuming_close": float(score),
                    "passes_entry_gates": bool(eligible),
                })
    report = {
        "by_day": daily,
        "fill_brier": float(np.mean(errors)) if errors else None,
        "training_base_rate_brier": float(np.mean(base_errors)) if base_errors else None,
        "closed_fill_net_rmse_usd": float(np.sqrt(np.mean(pnl_errors))) if pnl_errors else None,
        "training_mean_closed_net_rmse_usd": float(np.sqrt(np.mean(base_pnl_errors))) if base_pnl_errors else None,
        "model": execution_summary(executions),
        "matched_cost_midpoint_baseline": execution_summary(baseline),
        "no_trade_net_usd": 0.0,
    }
    if include_predictions:
        report["predictions"] = predictions
    return report


def execution_summary(results):
    result = summarize(results)
    result["unknown_entry_attempts"] = sum(row.unknown_entries for row in results)
    result["scoreable"] = result["complete"] and result["unknown_entry_attempts"] == 0
    return result


def pack(model):
    return {
        "center": model.center.tolist(),
        "scale": model.scale.tolist(),
        "weights": model.weights.tolist(),
        "intercept": model.intercept,
    }


def unpack(spec):
    return Ridge(*(np.array(spec[key]) for key in ("center", "scale", "weights")), spec["intercept"])


def check_quote_clocks(audit):
    for row in audit:
        if row["negative_observation_age"]:
            raise ValueError(f"{row['day']} {row['exchange']} {row['symbol']} has quotes dated after receipt")


def history(data, reference_path):
    raw = reference_path.read_bytes()
    reference = frozen_models(json.loads(raw), EXECUTION.hold_ms)[SYMBOL, EXECUTION.hold_ms, "cross"]
    sessions, audit = load_sessions(data, SPLIT.days, "binance", targets=(SYMBOL,))
    check_quote_clocks(audit)
    cohorts = {day: prepare(sessions[day, SYMBOL], reference, EXECUTION) for day in SPLIT.days}
    train, validation, holdout = ([cohorts[day] for day in days] for days in (SPLIT.train, SPLIT.validation, SPLIT.test))
    model = fit(train)
    development = measure(model, train)
    validation_report = measure(model, validation)
    held_out = measure(model, holdout)
    result = validation_report["model"]
    qualified = result["scoreable"] and result["round_trips"] >= MIN_VALIDATION_TRADES and result["net_usd"] > 0
    return {
        "version": VERSION,
        "mode": "paper_only",
        "symbol": SYMBOL,
        "execution": asdict(EXECUTION),
        "entry_limit_bps": ENTRY_LIMIT_BPS,
        "exit_limit_bps": EXIT_LIMIT_BPS,
        "exit_retry_ms_after_first_exit": EXIT_RETRY_MS,
        "screen_abs_midpoint_forecast_bps": SCREEN_BPS,
        "minimum_fill_probability": model.training_fill_rate,
        "features": FEATURES,
        "train_dates": SPLIT.train,
        "validation_dates": SPLIT.validation,
        "holdout_dates": SPLIT.test,
        "validation_qualified": qualified,
        "validation_minimum_closed_trades": MIN_VALIDATION_TRADES,
        "reference_report_sha256": hashlib.sha256(raw).hexdigest(),
        "reference": pack(reference),
        "model": {
            "fill_logit": pack(model.fill_logit),
            "closed_pnl": pack(model.closed_pnl),
            "training_fill_rate": model.training_fill_rate,
            "training_closed_pnl_usd": model.training_closed_pnl_usd,
        },
        "development": development,
        "validation": validation_report,
        "historical_holdout_diagnostic": held_out,
        "quote_audit": audit,
    }


def published_model(report):
    if report["version"] != VERSION or tuple(report["features"]) != FEATURES or report["symbol"] != SYMBOL:
        raise ValueError("unsupported TSLA execution model format")
    execution = Execution(**report["execution"])
    if execution != EXECUTION:
        raise ValueError("paper replay must use the model's frozen 500 ms execution settings")
    reference = unpack(report["reference"])
    parameters = report["model"]
    model = Model(
        unpack(parameters["fill_logit"]), unpack(parameters["closed_pnl"]),
        parameters["training_fill_rate"], parameters["training_closed_pnl_usd"],
    )
    return execution, reference, model


def new_tape(data, day, window, report):
    execution, reference, model = published_model(report)
    if day <= max(report["holdout_dates"]):
        raise ValueError("paper replay date must be later than the historical holdout")
    sessions, audit = load_sessions(data, (day,), "binance", window=window, targets=(SYMBOL,))
    check_quote_clocks(audit)
    for row in audit:
        row.pop("url")
    tape = prepare(sessions[day, SYMBOL], reference, execution)
    return {
        "version": VERSION,
        "mode": "paper_only",
        "symbol": SYMBOL,
        "historical_validation_qualified": report["validation_qualified"],
        "execution": report["execution"],
        **measure(model, [tape], include_predictions=True),
        "quote_audit": audit,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    study = commands.add_parser("study", help="fit April–June and score the later dates")
    study.add_argument("--reference", type=Path, default=Path("results/binance.json"))
    paper = commands.add_parser("replay", help="score a saved quote tape without refitting")
    paper.add_argument("day", type=date.fromisoformat)
    paper.add_argument("--utc-window", nargs=2, metavar=("START", "END"))
    paper.add_argument("--model", type=Path, required=True)
    for command in (study, paper):
        command.add_argument("--data", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "study":
        report = history(args.data, args.reference)
    else:
        day = args.day.isoformat()
        window = utc_window(day, args.utc_window) if args.utc_window else None
        report = new_tape(args.data, day, window, json.loads(args.model.read_bytes()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
