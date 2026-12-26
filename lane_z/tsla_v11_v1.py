"""Follow-up on a fixed three-minute exit using archived V1 inputs, paper only."""

import argparse
import json
from functools import partial
from pathlib import Path
from statistics import median

from .data import Book
from .tsla_cadence import TARDIS_CHECK, window_bounds
from .tsla_cryptohft import BN_SYMBOL
from .tsla_events import polling_signals
from .tsla_execution import SYMBOL, published_model
from .tsla_v2 import TSLA_MODEL_SHA256
from .tsla_v4 import EXEC
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v10_gaps import GapBook
from .tsla_v10_replay import LocalQuotes
from .tsla_v11 import DELAYS, PAPER_BALANCE, frozen, inputs, pack_phase, summary
from .tsla_v11_clock import resolve
from .tsla_v11_replay import replay


PRIOR = "cf5665dea1799e4c037d1eb69b23a69f3cda2db4908a542be05b7617b65f651d"
PHASES = tuple(range(0, 32, 4))
GROUPS = ("regular", "nov30", "dec07", "dec14")
VARIANTS = ("original", "hold180", "extra")


def dates(group):
    if group == "regular":
        return TARDIS_CHECK
    from .tsla_v11_december import WEEKS
    return WEEKS[GROUPS[1:].index(group)]


def paired(old, new):
    """Match entry decisions only if execution time, direction, size and price also agree."""
    if not old["scoreable"] or not new["scoreable"]:
        return {"scoreable": False}
    before = {t["decision"]: t for t in old["trades"]}
    after = {t["decision"]: t for t in new["trades"]}
    if len(before) != len(old["trades"]) or len(after) != len(new["trades"]):
        raise ValueError("repeated entry")
    together = sorted(before.keys() & after.keys())
    for stamp in together:
        if any(before[stamp][k] != after[stamp][k] for k in ("side", "first_fill", "entry_price", "entry_lots")):
            raise ValueError("entry outcomes differ for the same decision")
    old_net = sum(before[t]["net_usd"] for t in together)
    new_net = sum(after[t]["net_usd"] for t in together)
    return {
        "scoreable": True, "matched": len(together), "only_original": len(before) - len(together),
        "only_hold180": len(after) - len(together), "original_net_usd": old_net,
        "hold180_net_usd": new_net, "delta_usd": new_net - old_net,
        "improved": sum(after[t]["net_usd"] > before[t]["net_usd"] for t in together),
    }


def prepare(rows, day, capture, model, phase, bounds):
    local = capture.receipts(rows, bounds[0], phase or 0, "median" if phase is None else "trace")
    poll = polling_signals(day, local, model, EXEC, *bounds[:3])
    target, leader = (LocalQuotes(Book.observed(local[k])) for k in (SYMBOL, BN_SYMBOL))
    return target, leader, poll


def phase_inputs(rows, day, capture, model, phase):
    target, leader, poll = prepare(rows, day, capture, model, phase, window_bounds(day, "regular"))
    return target, leader, list(zip(poll.times, poll.direction, strict=True))


def compare(data, phases, flat_by, blocks):
    failures, runs, trace = {}, {}, {}
    for phase, (target, leader, candidates) in phases.items():
        for speed in DELAYS:
            for variant in VARIANTS:
                if phase is not None and variant == "extra":
                    continue
                case = f"{variant}_{speed}"
                book = GapBook(data[1], data[2], blocks, outbound_ms=speed, skip_blocks=int(variant == "extra"))
                early = variant == "original"
                path = replay(book, target, candidates, hold_s=30 if early else 180,
                              flat_by=flat_by, v1_leader=leader if early else None)
                if book.failed:
                    if not path["failure"]:
                        raise ValueError("unknown order omitted")
                    failures[f"{case}_{phase}"] = book.failed
                if phase is None:
                    runs[case] = path
                else:
                    trace.setdefault(case, []).append(pack_phase(path))
    return runs, trace, failures


def verify(prior, runs):
    for delay in DELAYS:
        path = runs[f"hold180_{delay}"]
        if {**summary([path]), "trades": path["trades"]} != prior[f"v1_long_{delay}"]:
            raise ValueError("long-hold V1 path changed")


def session(day, root, group, capture, download):
    if group == "regular":
        data, model = inputs(root, day, capture)
        prior = frozen(REPORTS / "tsla-v11-regular.json", PRIOR)["by_day"][day]["runs"]
    else:
        from .tsla_v11_december import load_day
        data = load_day(root, day)
        _, model, _ = published_model(frozen(Path("results/tsla-execution-500ms.json"), TSLA_MODEL_SHA256))
    blocks, checks = data[3], []
    phases = {i: phase_inputs(data[0], day, capture, model, i) for i in (None, *PHASES)}
    for step in range(10):
        runs, trace, failures = compare(data, phases, window_bounds(day, "regular")[2], blocks)
        if group == "regular" and not step:
            verify(prior, runs)
        if not failures:
            break
        updated, audit = resolve(root, blocks, data[-1]["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock recovery did not converge")
    return {
        "inputs": data[-1], "clock_checks": checks, "median_signals": len(phases[None][2]),
        "runs": {k: {**summary([r]), "trades": r["trades"]} for k, r in runs.items()},
        "trace": trace,
    }, runs


def trace_summary(periods, cash):
    if any(len(p) != len(PHASES) for p in periods):
        raise ValueError("wrong number of V1 phases")
    paths = [sum(r["net_usd"] for r in rows) for rows in zip(*periods, strict=True)
             if all(r["scoreable"] for r in rows)]
    stats = {"paths": len(PHASES), "scoreable": len(paths)}
    if len(paths) == len(PHASES):
        stats.update(positive=sum(p > 0 for p in paths), beat_cash=sum(p > cash for p in paths),
                     min_net_usd=min(paths), median_net_usd=median(paths), max_net_usd=max(paths))
    return stats


def study(root, group, workers=1, download=False):
    capture = recordings(root)[MEDIAN]
    worker = partial(session, root=root, group=group, capture=capture, download=download)
    days = dates(group)
    results = parallel(worker, days, workers)
    daily = {day: r for day, (r, _) in results.items()}
    combined = {k: summary([paths[k] for _, paths in results.values()]) for k in results[days[0]][1]}
    matched = {}
    for speed in DELAYS:
        def combine(key):
            return {"scoreable": combined[key]["scoreable"],
                    "trades": [t for d in daily.values() for t in d["runs"][key]["trades"]]}
        matched[str(speed)] = paired(combine(f"original_{speed}"), combine(f"hold180_{speed}"))
    cash = PAPER_BALANCE * (1.04 ** ((3 if group == "regular" else 7) / 365) - 1)
    timing = {k: trace_summary([d["trace"][k] for d in daily.values()], cash)
              for k in daily[days[0]]["trace"]}
    return {
        "mode": "paper_only_archive_exit_comparison", "symbol": "xyz:TSLA", "group": group,
        "v1_model_sha256": TSLA_MODEL_SHA256, "v11_verified_sha256": PRIOR if group == "regular" else None,
        "phases": PHASES, "recording": capture.audit, "cash_usd": cash, "summary": combined,
        "matched": matched, "timing": timing, "by_day": daily,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--group", required=True, choices=GROUPS)
    parser.add_argument("--download", action="store_true", help="fetch public block evidence for missing matches")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    data = study(args.root, args.group, args.workers, args.download)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("x") as stream:
        json.dump(data, stream, indent=2, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
