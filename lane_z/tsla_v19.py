"""Archived TSLA paper replay. Compare temporary withdrawals at fixed 500 ms travel."""

import argparse
import json
from functools import partial
from pathlib import Path

import numpy as np

from .tsla_cadence import TARDIS_CHECK
from .tsla_execution import SYMBOL
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest, resolve
from .tsla_v13 import save
from .tsla_v15 import CASH, read_ledger, save_ledger
from .tsla_v16 import evaluate_cases, totals
from .tsla_v18 import DAYS, DIGEST, GROUPS, MODEL, PINS, market
from .tsla_v18_train import inputs
from .tsla_v18_value import Policy
from .tsla_v18_wide import FOLDER, PRIMARY, wide
from .tsla_v19_policy import WithdrawalPolicy


DELAY_MS = 500
MAIN = "pull_500"
PRIOR = ("value_500", "wide_500")
CONTROLS = ("keep_500", "single_500", *PRIOR)
STRESS = {"strict_500": {"through_only": True}, "cancel_500": {"include_cancel": True},
          "separate_500": {"separate": True}}


def verified_clock(blocks, checks):
    """Start at the exact V18 clock, including verified repairs on the December dates."""
    for check in checks:
        if _digest(blocks) != check["before_sha256"]:
            raise ValueError("unexpected clock before V18 repair")
        added = [t for bracket in check["brackets"] for _, t in bracket["added"]]
        updated = np.union1d(blocks, np.asarray(added, dtype=np.int64))
        if (len(updated) != len(blocks) + check["added_blocks"]
                or _digest(updated) != check["after_sha256"]):
            raise ValueError("unexpected clock after V18 repair")
        blocks = updated
    return blocks


def cases(day, model, grid, matrix):
    primary = WithdrawalPolicy(model, grid, matrix, record=True)
    policies = {
        MAIN: {"choose": primary},
        "keep_500": {"choose": WithdrawalPolicy(model, grid, matrix, allow_pull=False)},
        "single_500": {"choose": WithdrawalPolicy(model, grid, matrix, single=True)},
        "value_500": {"choose": Policy(model, grid, matrix)},
        "wide_500": {"choose": wide},
    }
    if day in TARDIS_CHECK:
        stress_policy = WithdrawalPolicy(model, grid, matrix)
        policies.update({k: dict(choose=stress_policy, **flags) for k, flags in STRESS.items()})
    return {k: (DELAY_MS, {}, v) for k, v in policies.items()}, primary


def session(day, root, capture, model, download):
    original = frozen(FOLDER / "summary.json", PRIMARY)["daily"][day]
    reference = read_ledger(FOLDER / f"{day}.json.gz", original["ledger_sha256"])["runs"]
    data = market(root, day, capture)
    _, states, prints, blocks, source = data
    blocks = verified_clock(blocks, original["clock_checks"])
    local, start, stop, grid, matrix = inputs(data, day, capture)
    checks = []
    for _ in range(10):
        policies, primary = cases(day, model, grid, matrix)
        paths, runs, failures = evaluate_cases(states, prints, blocks, local, start, stop, policies, tuple(policies))
        if not checks and any(runs[k] != reference[k] for k in PRIOR):
            raise ValueError(f"{day} V18 control changed on original clock")
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("clock repair did not converge")
    # Reference the prior simulated orders only where the final clock yields identical results.
    reused = [k for k in PRIOR if runs[k] == reference[k]]
    for k in reused:
        del runs[k]
    ledger = dict(runs=runs, decisions=[[t, *entry] for t, entry in primary.log.items()])
    print(day, "finished", flush=True)
    return dict(intervals=paths, summary={k: totals(parts) for k, parts in paths.items()},
                clock_checks=checks, clock_sha256=_digest(blocks), reused=reused, ledger=ledger)


def paired(daily, days, control, *, main=MAIN):
    """Match only the two strategies in this comparison. Inactivity is valid evidence."""
    matched, complete_days = [], []
    for d in days:
        parts = daily[d]["intervals"]
        pairs = list(zip(parts[main], parts[control], strict=True))
        if not pairs:
            raise ValueError("empty session")
        if all(not (a["failure"] or b["failure"]) for a, b in pairs):
            complete_days.append(d)
        for a, b in pairs:
            if (a["start"], a["stop"]) != (b["start"], b["stop"]):
                raise ValueError("unaligned comparison")
            if not (a["failure"] or b["failure"]):
                matched.append((a, b))
    return dict(complete_days=complete_days,
                matched_intervals={k: totals([p[i] for p in matched])
                                   for i, k in enumerate((main, control))} if matched else {})


def grouped(daily, days, *, main=MAIN, controls=CONTROLS):
    names = daily[days[0]]["intervals"]
    return dict(summary={k: totals([p for day in days for p in daily[day]["intervals"][k]]) for k in names},
                comparisons={k: paired(daily, days, k, main=main) for k in controls})


def assess(daily, groups):
    if tuple(daily) != DAYS:
        raise ValueError("expected all V18 dates")
    main = groups["comparison"]["summary"]
    result = main[MAIN]
    checks = {}
    for key in ("keep_500", "value_500"):
        other = main[key]
        checks["beats_" + key] = (result.get("net_bps") is not None and other.get("net_bps") is not None
                                  and result["net_usd"] > other["net_usd"]
                                  and result["net_bps"] > other["net_bps"])
    for group, dates in GROUPS.items():
        required = (MAIN, *STRESS) if group == "comparison" else (MAIN,)
        checks[group + "_cash"] = all(daily[d]["summary"][k].get("net_usd", 0) > CASH
                                      for d in dates for k in required)
    checks["double_slippage"] = all(daily[d]["summary"][MAIN].get("net_double_usd", 0) > CASH
                                    for d in TARDIS_CHECK)
    coverage = all(daily[d]["summary"][MAIN].get("both_share", 0) >= .8 for d in TARDIS_CHECK)
    return dict(checks=checks, comparison_coverage=coverage,
                decision="needs_confirmation" if all(checks.values()) else "failed")


def study(root, output, workers, download):
    previous = frozen(FOLDER / "summary.json", PRIMARY)
    fitted = frozen(MODEL, DIGEST)
    capture = recordings(root)[MEDIAN]
    if (previous["model_sha256"] != DIGEST or previous["inputs"] != PINS or max(fitted["days"]) >= min(DAYS)
            or fitted["floor_us"] != capture.clocks[SYMBOL].median_age):
        raise ValueError("unexpected model, archive or delivery floor")
    worker = partial(session, root=root, capture=capture, model=fitted["model"], download=download)
    daily = parallel(worker, DAYS, workers)
    groups = {name: grouped(daily, days) for name, days in GROUPS.items()}
    verdict = assess(daily, groups)
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", dict(
        mode="paper_only_archive_replay", version=19, symbol="xyz:TSLA", dates=GROUPS,
        assumptions=dict(previous["assumptions"], delays_ms=[DELAY_MS]),
        model_sha256=DIGEST, v18_sha256=PRIMARY, daily=daily, groups=groups, assessment=verdict))
    print(json.dumps(verdict))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=1)
    parser.add_argument("--download", action="store_true", help="retrieve missing public clock evidence only")
    args = parser.parse_args()
    if args.output_dir.exists():
        parser.error("use an unused output path")
    study(args.root, args.output_dir, args.workers, args.download)


if __name__ == "__main__":
    main()
