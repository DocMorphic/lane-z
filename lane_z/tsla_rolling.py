"""Exploratory rolling 30-second TSLA profit forecasts on the development dates."""

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import numpy as np

from .tsla_cryptohft import load_archive
from .tsla_depth import DepthReplay, cryptohft_session, hold_comparison_mask
from .tsla_execution import SCREEN_BPS, execution_summary, fit, labels, prepare, published_model
from .tsla_robustness import HOLD_MS


DEVELOPMENT = tuple(f"2026-12-{day:02d}" for day in (2, 3, 4, 7, 8, 9, 10, 11))


@dataclass(frozen=True)
class TrainingDay:
    matrix: np.ndarray
    filled: np.ndarray
    net: np.ndarray


def rolling_check(root, raw_model):
    execution, reference, _ = published_model(json.loads(raw_model))
    execution = replace(execution, hold_ms=HOLD_MS)
    past, by_day = [], {}
    results = {"positive_expectation": [], "also_require_training_fill_rate": []}
    for day in DEVELOPMENT:
        rows, states, prints, _ = load_archive(root, day)
        session = cryptohft_session(day, rows)
        sim = DepthReplay(session, execution, states, prints)
        tape = prepare(session, reference, execution)
        valid = hold_comparison_mask(session, execution, states[-1].venue)[tape.indices]
        indices, matrix = tape.indices[valid], tape.matrix[valid]
        daily = {"candidates": len(indices), "train_dates": list(by_day)}
        if len(past) >= 3:
            model = fit(past)
            probability, _, expected = model.predict(matrix)
            daily["training_fill_rate"] = model.training_fill_rate
            for name, history in results.items():
                selected = expected > 0
                if name == "also_require_training_fill_rate":
                    selected &= probability >= model.training_fill_rate
                direction = np.zeros_like(tape.direction)
                selected_rows = indices[selected]
                direction[selected_rows] = tape.direction[selected_rows]
                result = sim.run(direction)
                history.append(result)
                daily[name] = {
                    **execution_summary([result]),
                    "trades": [dict(asdict(t), net_usd=t.net_usd) for t in result.trades],
                }
        # The day's independent depth labels become available for the next fit.
        filled, net = labels(sim, indices, tape.direction)
        past.append(TrainingDay(matrix, filled, net))
        by_day[day] = daily
    return {
        "mode": "paper_only_development_diagnostic", "symbol": "xyz:TSLA",
        "execution": asdict(execution), "screen_bps": SCREEN_BPS,
        "reference_sha256": hashlib.sha256(raw_model).hexdigest(),
        "summary": {name: execution_summary(days) for name, days in results.items()},
        "by_day": by_day,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cryptohft", type=Path, required=True)
    parser.add_argument("--model", type=Path, default=Path("results/tsla-execution-500ms.json"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = rolling_check(args.cryptohft, args.model.read_bytes())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
