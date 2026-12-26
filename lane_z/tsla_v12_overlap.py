"""Reprice V11 submissions on faster TSLA quotes, then replay each portfolio separately."""

from bisect import bisect_right
from collections import Counter
from pathlib import Path

import numpy as np

from .tsla_cadence import window_bounds
from .tsla_execution import SYMBOL
from .tsla_touch import touch_states
from .tsla_v6 import REPORTS
from .tsla_v8_overlap import DAY, book_audit
from .tsla_v10_gaps import GapBook
from .tsla_v10_replay import VENUE
from .tsla_v11 import DELAYS, frozen, inputs, pack_phase, summary
from .tsla_v11_december import load_day
from .tsla_v11_fills import REFERENCES
from .tsla_v11_replay import _entry, replay
from .tsla_v11_v1 import PHASES, phase_inputs, trace_summary


def audit_entries(log, alternative, trades):
    """Match original orders at the same exchange time. Never use alternatives to select an order."""
    ledger = {t["decision"]: t for t in trades}
    if len(ledger) != len(trades) or len({o[0] for o in log}) != len(log):
        raise ValueError("duplicate fill or submission")
    matrix, examples = Counter(), []
    for decision, side, limit, requested, match, before in log:
        if alternative.arrival(decision) != match:
            raise ValueError("arrival changed in paired book comparison")
        after = _entry(alternative, match, side, limit, requested)

        def kind(result):
            if result is None:
                return "unknown"
            return "miss" if not result[0] else "full" if result[0] == requested else "partial"

        matrix[kind(before) + "_to_" + kind(after)] += 1
        trade = ledger.pop(decision, None)
        if trade and (before != (trade["entry_lots"], trade["entry_price"])
                      or match != trade["first_fill"] or side != trade["side"]):
            raise ValueError("baseline trade differs from entry")
        if not trade and before is not None and before[0]:
            raise ValueError("no closed trade for filled baseline order")
        if before == after and not trade:
            continue
        row = {
            "decision": decision, "side": side, "limit": limit, "requested_lots": requested,
            "match": match, "snapshot_match": before, "finer_match": after,
            "original_net_usd": trade["net_usd"] if trade else None,
        }
        if after is not None:
            state = alternative.states[bisect_right(alternative.states, match, key=VENUE) - 1]
            row["finer_book_time"] = int(state.venue)
            row["finer_touch"] = (state.asks if side > 0 else state.bids)[0]
        examples.append(row)
    if ledger:
        raise ValueError("trade without a submitted order")
    return {"attempts": len(log), "outcomes": dict(sorted(matrix.items())), "fills_and_changes": examples}


def comparison(books, clocks, prints, phase, prepared, *, day=DAY, prior=None):
    target, leader, candidates = prepared
    runs, matched = {}, {}
    for speed in DELAYS:
        for clock, ticks in clocks.items():
            log = []
            for name in ("snapshots", "finer"):
                key = f"{name}_{clock}_{speed}"
                book = GapBook(books[name], prints, ticks, outbound_ms=speed)
                base = name == "snapshots"
                path = replay(book, target, candidates, hold_s=30, flat_by=window_bounds(day, "regular")[2],
                              v1_leader=leader, entry_log=log if base else None)
                if phase is None:
                    runs[key] = {**summary([path]), "trades": path["trades"]}
                else:
                    runs[key] = pack_phase(path)
                if base and clock == "original" and prior is not None:
                    ref = f"original_{speed}"
                    old = prior["runs"][ref] if phase is None else prior["trace"][ref][PHASES.index(phase)]
                    if runs[key] != old:
                        raise ValueError("baseline failed to reproduce V11")
                if base:
                    baseline = path
                elif not baseline["failure"]:
                    audit = audit_entries(log, book, baseline["trades"])
                    if audit["attempts"] != baseline["counts"]["entry_orders"]:
                        raise ValueError("missing submissions")
                    if phase is not None:
                        del audit["fills_and_changes"]
                    matched[f"{clock}_{speed}"] = audit
    return runs, matched


def overlap(root: Path, capture, cash):
    old = frozen(REPORTS / "tsla-v11-v1-nov30.json", REFERENCES["nov30"])
    prior = old["by_day"][DAY]
    rows, states, prints, blocks, source = load_day(root, DAY)
    fine, model = inputs(root, DAY, capture)
    if (source != prior["inputs"] or capture.audit != old["recording"] or prior["clock_checks"]
            or source["aws"]["sources"] != fine[-1]["aws"]["sources"]):
        raise ValueError("V11 overlap inputs or receipt trace changed")
    # Use only the independently recorded best quotes from Tardis for the book.
    quotes = fine[0][SYMBOL]
    quotes = quotes[(quotes["venue"] >= states[0].venue) & (quotes["venue"] <= states[-1].venue)]
    enhanced = touch_states(states, quotes)
    quality = book_audit(enhanced, states)
    quality["conflicting_or_empty_states"] = sum(not bool(s.bids and s.asks) for s in enhanced)
    wide = fine[3][(fine[3] >= blocks[0]) & (fine[3] <= blocks[-1])]
    if not np.isin(blocks, wide).all():
        raise ValueError("wider clock lost original observations")
    books = {"snapshots": states, "finer": enhanced}
    clocks = {"original": blocks, "wide": wide}
    timing, changes = {}, {}
    for phase in (None, *PHASES):
        prepared = phase_inputs(rows, DAY, capture, model, phase)
        scores, matched = comparison(books, clocks, prints, phase, prepared, prior=prior)
        if phase is None:
            runs, pairs = scores, matched
        else:
            for k, v in scores.items():
                timing.setdefault(k, []).append(v)
            changes[str(phase)] = matched
    return {
        "day": DAY, "v11_reference_sha256": REFERENCES["nov30"], "book_audit": {
            "snapshots": quality["snapshots"], "finer": quality["v7"],
            "conflicting_or_empty_states": quality["conflicting_or_empty_states"]},
        "inputs": source, "additional_source": fine[-1],
        "clock_counts": {k: len(v) for k, v in clocks.items()},
        "runs": runs, "paired": pairs, "trace": timing, "paired_trace": changes,
        "timing": {k: trace_summary([t], cash) for k, t in timing.items()},
    }
