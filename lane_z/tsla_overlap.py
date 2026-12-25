"""Keep CryptoHFTData decisions fixed and compare two execution tapes on the same day."""

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

import numpy as np

from .data import Book
from .replay import ENTRY_LIMIT_BPS
from .tsla_cadence import tardis_inputs, window_bounds
from .tsla_events import polling_signals
from .tsla_execution import SYMBOL, published_model
from .tsla_open import EXEC, FixedReplay, audit_original, ledger
from .tsla_touch import touch_states
from .tsla_v2 import HALF_DAY, TSLA_MODEL_SHA256, load_inputs
from .tsla_value import Orders, confirmed_orders, opening_breakout


def study(crypto_root, tardis_root, day):
    if day <= "2026-07-01" or day == HALF_DAY:
        raise ValueError("use a full trading day after model validation")
    model = Path("results/tsla-execution-500ms.json").read_bytes()
    if hashlib.sha256(model).hexdigest() != TSLA_MODEL_SHA256:
        raise ValueError("unexpected frozen TSLA model")
    _, reference, _ = published_model(json.loads(model))
    rows, depth, prints, hashes, bybit = load_inputs(crypto_root, day, "cryptohft", with_bybit=True)
    books = {k: Book.observed(v) for k, v in rows.items()}
    quotes, snapshots, tape, audit = tardis_inputs(tardis_root, day)
    bbo = quotes[SYMBOL]
    venues = {"cryptohft": (depth, prints), "tardis": (touch_states(snapshots, bbo), tape)}
    report = {
        "mode": "paper_only_archive_replay", "day": day, "signal_source": "cryptohft",
        "v2_model_sha256": TSLA_MODEL_SHA256, "delay_ms": EXEC.delay_ms,
        "sha256": {"cryptohft": hashes, "tardis": {f["file"]: f["sha256"] for f in audit["files"]}},
        "windows": {},
    }
    for window in ("open", "regular"):
        warm, start, stop, flat_by = window_bounds(day, window)
        poll = polling_signals(day, rows, reference, EXEC, warm, start, stop)
        rules = {
            "v1": Orders(poll, np.full(len(poll.times), ENTRY_LIMIT_BPS)),
            "v2_bybit": confirmed_orders(poll, books, bybit),
        }
        if window == "open":
            rules["v3"] = opening_breakout(day, rows, books, bybit, EXEC, persistent=True)
        result = report["windows"][window] = {}
        for rule, orders in rules.items():
            runs = result[rule] = {"signals": len(orders.signals.times)}
            for provider, (states, trades) in venues.items():
                if states[0].venue > start or states[-1].venue < stop:
                    raise ValueError(f"{provider} does not cover {window}")
                # Both variants compute entry limits, reversal timers and exit
                # limits from the same local quotes. Only fills change the order path.
                sim = FixedReplay(day, books, orders.signals, stop, flat_by, EXEC, states, trades)
                sim, direction = sim.bind(orders, fixed_exit=rule == "v3", guarded=rule != "v1")
                runs[provider] = ledger(sim.run(direction), states, orders, books)
            runs["original_bbo_audit"] = audit_original(runs["cryptohft"]["trades"], bbo)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crypto-root", type=Path, required=True)
    parser.add_argument("--tardis-root", type=Path, required=True)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = study(args.crypto_root, args.tardis_root, args.day.isoformat())
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
