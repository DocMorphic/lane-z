"""Trace why prior V1 paper fills persist or disappear on the block clock."""

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np

from .data import BPS, US_PER_MS, Book
from .replay import EXIT_LIMIT_BPS, price_limit
from .tsla_blocks import BlockReplay, observed_blocks
from .tsla_cadence import FEED_STRESS_MS, ORDER_STRESS_MS, TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import polling_signals
from .tsla_execution import SYMBOL, execution_summary, published_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC, summary
from .tsla_v5 import WAIT_MS, ObservedReplay, run_order
from .tsla_v5_data import equity_day, native_clock, supplement


class WiderEntry(ObservedReplay):
    """Single sensitivity using the existing exit cushion on entry as well."""

    def entry_limit(self, index, side, reference):
        return price_limit(reference, side, EXIT_LIMIT_BPS)


class EntryAudit(BlockReplay):
    """Observe the strict simulation's actual submissions, including missed orders."""

    def enter(self, index, side):
        requested, filled, price = super().enter(index, side)
        if not self.valid[index]:
            raise ValueError("unobserved entry in the audited replay")
        key = "ask" if side > 0 else "bid"
        reference = self.observed[key][index]
        limit = self.entry_limit(index, side, reference)
        touch = self.quotes[key][index]
        if filled:
            reason = "fill"
        elif side * (touch - limit) > 0:
            reason = "outside_limit"
        else:
            reason = "no_executable_size"
        decision = int(self.session.grid[index])
        self.audit[decision] = {
            "outcome": reason, "side": side, "entry_wait_ms": float(self.wait_ms[index]),
            "touch_move_bps": float(side * BPS * (touch / reference - 1)),
            "visible_quote_age_ms": float((decision - self.observed["venue"][index]) / US_PER_MS),
            "match_quote_age_ms": float((self.arrival[index] - self.quotes["venue"][index]) / US_PER_MS),
        }
        return requested, filled, price


def trace(day, data, clock, reference, control, expected):
    rows, states, prints, hashes = data
    native, clock_hashes = clock
    if hashes != expected["sha256"] or clock_hashes != expected["clock_sha256"]:
        raise ValueError("market inputs differ from the checked paper replay")
    warm, start, stop, flat_by = window_bounds(day, "regular")
    signals = polling_signals(day, rows, reference, EXEC, warm, start, stop)
    books = {k: Book.observed(rows[k]) for k in (SYMBOL, BN_SYMBOL)}
    blocks = np.union1d(observed_blocks(rows, prints), native)
    replay = EntryAudit(day, books, signals, stop, flat_by, EXEC, states, prints,
                        blocks=blocks, max_wait_ms=WAIT_MS)
    sim, direction = replay.policy(signals, guarded=False)
    sim.audit = {}
    result = sim.run(direction)
    benchmark = expected["runs"]["v1"]["block"]
    if (execution_summary([result]) != benchmark["stats"] or not benchmark["stats"]["scoreable"]
            or any(asdict(t).items() - row.items() for t, row in zip(result.trades, benchmark["trades"], strict=True))):
        raise ValueError("audit did not reproduce block replay")
    comparison = []
    eligible = {int(t): side for t, _, _, side in sim._signals(direction)}
    for trade in control["runs"]["v1"]["nominal"]["trades"]:
        decision = trade["decision"]
        if eligible.get(decision) != trade["side"]:
            reason = "ineligible"
        else:
            reason = "busy"
        comparison.append({"decision": decision, "original_net_usd": trade["net_usd"],
                           **sim.audit.get(decision, {"outcome": reason})})
    # Restart flat in each scenario. Filling early changes which later signals can be sent.
    wider = {}
    for case in ("block", "slow", "lag"):
        execution = replace(EXEC, delay_ms=ORDER_STRESS_MS) if case == "slow" else EXEC
        if case == "lag":
            delayed = rows[BN_SYMBOL].copy()
            delayed["receive"] += FEED_STRESS_MS * US_PER_MS
            books = {**books, BN_SYMBOL: Book.observed(delayed)}
            signals = polling_signals(day, {**rows, BN_SYMBOL: delayed}, reference, EXEC, warm, start, stop)
        args = (day, books, signals, stop, flat_by, execution, states, prints)
        wider[case] = run_order(args, False, blocks, WAIT_MS, block_replay=WiderEntry)
        if wider[case][1]["eligible"] != expected["runs"]["v1"][case]["eligible"]:
            raise ValueError("entry price limit changed eligible signals")
    return result, sim.audit, comparison, wider


def audit(root, clock_root, supplement_root):
    reports = Path("results/follow-up")
    raw = Path("results/tsla-execution-500ms.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != TSLA_MODEL_SHA256:
        raise ValueError("unexpected frozen TSLA forecast")
    _, reference, _ = published_model(json.loads(raw))
    control = json.loads((reports / "tsla-v5-tsla.json").read_bytes())
    check = json.loads((reports / "tsla-v5-tsla-check.json").read_bytes())
    evidence = (reports / "tsla-v5-clock.json").read_bytes()
    info = json.loads(evidence)
    if (list(check["by_day"]) != [info["day"]] or info["day"] not in TARDIS_CHECK
            or hashlib.sha256(evidence).hexdigest() != check["block_evidence_sha256"]):
        raise ValueError("wrong December execution check")
    results, attempts, paired, wider = [], {}, [], {}
    for day in TARDIS_CHECK:
        data, clock = equity_day(root, day, SYMBOL), native_clock(clock_root, day)
        prior = expected = control["by_day"][day]
        if day == info["day"]:
            data, clock, extra = supplement(data, clock, supplement_root, day, SYMBOL, info)
            if extra != check["additional_execution_sha256"]:
                raise ValueError("wrong supplemental execution archive")
            expected = check["by_day"][day]
        result, submitted, old, wider[day] = trace(day, data, clock, reference, prior, expected)
        del data, clock
        results.append(result)
        attempts.update(submitted)
        paired.extend(old)
    return {
        "mode": "paper_only_archive_replay", "dates": TARDIS_CHECK, "symbol": "xyz:TSLA",
        "block": summary(results),
        "attempt_outcomes": dict(Counter(a["outcome"] for a in attempts.values())),
        "median_touch_move_bps": float(np.median([a["touch_move_bps"] for a in attempts.values()])),
        "original_fill_outcomes": dict(Counter(a["outcome"] for a in paired)),
        "original_fills": paired,
        "wider_entry_bps": EXIT_LIMIT_BPS,
        "wider_summary": {case: summary([runs[case][0] for runs in wider.values()])
                          for case in ("block", "slow", "lag")},
        "wider_by_day": {d: {k: row for k, (_, row) in runs.items()} for d, runs in wider.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "clock-root", "supplement-root", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.root, args.clock_root, args.supplement_root)
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")


if __name__ == "__main__":
    main()
