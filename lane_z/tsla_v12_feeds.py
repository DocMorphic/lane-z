"""Cross TSLA decision feeds and execution books on three previously observed weekdays."""

from functools import partial

import numpy as np

from .data import QUOTE_DTYPE
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_depth import top_quote
from .tsla_depth_data import load_tape
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS
from .tsla_v8_overlap import book_audit
from .tsla_v9 import parallel
from .tsla_v11 import DELAYS, frozen, inputs, summary
from .tsla_v11_v1 import PHASES, phase_inputs, trace_summary
from .tsla_v12_overlap import comparison


REFERENCE = "c270539adde50e189e7efd3b6e12288a9664eded4b29e8d813608347f44fa5ee"


def execution_states(tape):
    """Collapse repeat deliveries only on the venue clock. Require the entire book to agree."""
    result = []
    for state in tape:
        if result and state.venue == result[-1].venue:
            if (state.bids, state.asks) != (result[-1].bids, result[-1].asks):
                raise ValueError("conflicting depth messages at the same exchange time")
            continue
        result.append(state)
    return result


def depth_only(root, day, source):
    """Use actual recorded messages for both clocks. No quote is backdated to a poll."""
    tape, _, evidence = load_tape(root / "tsla-depth", day)
    for info in evidence["files"].values():
        if source["sha256"]["tsla-depth/" + info["file"]] != info["sha256"]:
            raise ValueError("depth input differs from V11")
    _, start, stop, _ = window_bounds(day, "regular")
    lower, upper = start - 10_000_000, stop + 70_000_000
    states = [s for s in tape if lower <= s.venue <= upper]
    quotes = np.array([top_quote(s) for s in tape if lower <= s.receipt <= upper], dtype=QUOTE_DTYPE)
    if (not states or not len(quotes) or quotes["receive"][0] > start or quotes["receive"][-1] < stop
            or states[0].venue > start or states[-1].venue < stop):
        raise ValueError("incomplete depth window")
    return quotes, execution_states(states), len(states)


def session(day, root, capture):
    report = frozen(REPORTS / "tsla-v11-v1-regular.json", REFERENCE)
    prior = report["by_day"][day]
    (rows, fine, prints, blocks, source), model = inputs(root, day, capture)
    if report["recording"] != capture.audit or prior["inputs"] != source or prior["clock_checks"]:
        raise ValueError("expected unchanged V11 regular session")
    q, coarse, deliveries = depth_only(root, day, source)
    audit = book_audit(fine, coarse)
    audit["snapshots"]["duplicate_deliveries"] = deliveries - len(coarse)
    books = {"snapshots": coarse, "finer": fine}
    runs, trace, paired, counts = {}, {}, {}, {}
    for feed, target in (("snapshots", q), ("finer", rows[SYMBOL])):
        decision_rows = {**rows, SYMBOL: target}
        for phase in (None, *PHASES):
            prepared = phase_inputs(decision_rows, day, capture, model, phase)
            paths, matches = comparison(books, {"fixed": blocks}, prints, phase, prepared, day=day)
            if phase is None:
                counts[feed] = len(prepared[2])
                paired[feed] = matches
            for execution in books:
                for speed in DELAYS:
                    name = f"{feed}_{execution}_{speed}"
                    value = paths[f"{execution}_fixed_{speed}"]
                    if feed == execution == "finer":
                        k = f"original_{speed}"
                        expected = prior["runs"][k] if phase is None else prior["trace"][k][PHASES.index(phase)]
                        if value != expected:
                            raise ValueError("V11 reference replay changed")
                    if phase is None:
                        runs[name] = value
                    else:
                        trace.setdefault(name, []).append(value)
    return {
        "books": {"snapshots": audit["snapshots"], "finer": audit["v7"]},
        "median_signals": counts, "runs": runs, "paired": paired, "trace": trace,
    }


def totals(daily, cash):
    first = next(iter(daily.values()))
    portfolios, timing = {}, {}
    for key in first["runs"]:
        ledgers = [record["runs"][key] for record in daily.values()]
        portfolios[key] = summary([{"trades": row["trades"], "counts": row["counts"],
                                    "failure": next(iter(row["failures"]), None)} for row in ledgers])
        timing[key] = trace_summary([record["trace"][key] for record in daily.values()], cash)
    return {"summary": portfolios, "timing": timing}


def study(root, capture, workers, cash):
    daily = parallel(partial(session, root=root, capture=capture), TARDIS_CHECK, workers)
    return {"v11_reference_sha256": REFERENCE, "case_order": ["decision_feed", "execution_book", "outbound_ms"],
            "by_day": daily, "cash_usd": cash, **totals(daily, cash)}
