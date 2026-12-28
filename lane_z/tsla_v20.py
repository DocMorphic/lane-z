"""Offline TSLA paper comparison of re-entry training and inventory protection."""

import argparse
import json
from functools import partial
from pathlib import Path

from .tsla_cadence import TARDIS_CHECK
from .tsla_execution import SYMBOL
from .tsla_v6 import REPORTS
from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest, resolve
from .tsla_v11_december import WEEKS, load_day
from .tsla_v11_fills import REFERENCES
from .tsla_v13 import save
from .tsla_v15 import CASH, read_ledger, save_ledger
from .tsla_v16 import evaluate_cases, totals
from .tsla_v18 import DIGEST as TEACHER_DIGEST, MODEL as TEACHER
from .tsla_v18_data import TRAIN, market
from .tsla_v18_train import inputs
from .tsla_v18_wide import FOLDER as V18, PRIMARY
from .tsla_v19 import (DELAY_MS, GROUPS as ORIGINAL, MAIN as BASE, STRESS, grouped as group_cases,
                       verified_clock)
from .tsla_v19_policy import WithdrawalPolicy
from .tsla_v20_policy import ProtectedV19, Reentry


FOLDER = REPORTS / "tsla-v20/replay"
MODEL = FOLDER.parent / "model.json"
DIGEST = "28b74888169b7fbf8aa598ccc0d238c6bb605067906df42ae4fa6ff345b464fc"
PREVIOUS = REPORTS / "tsla-v19"
PRIOR_DIGEST = "fa294554c1f6f52bcec4a2c47dc92e5a36ee56c7fadad8f904b8bda07b8ba822"
EXTRA = tuple(d for d in WEEKS[0] if d not in TARDIS_CHECK)
GROUPS = {**ORIGINAL, "extra": EXTRA}
DAYS = sum(GROUPS.values(), ())
MAIN = "reentry_500"
CONTROLS = (BASE, "protected_500", "retrained_500", "continuous_500")


def cases(day, model, prior, grid, matrix):
    # Every variant needs its own observation history, also on each block-clock retry.
    def strategy(policy, protect=True, **flags):
        return DELAY_MS, {}, dict(choose=policy, protect=protect, **flags)

    args = model, grid, matrix
    primary = Reentry(*args, record=True)
    policies = {
        MAIN: strategy(primary),
        BASE: strategy(WithdrawalPolicy(prior, grid, matrix), protect=False),
        "protected_500": strategy(ProtectedV19(prior, grid, matrix)),
        "retrained_500": strategy(Reentry(*args, protect=False), protect=False),
        "continuous_500": strategy(Reentry(*args, continuous=True)),
    }
    if day in TARDIS_CHECK:
        policies.update({name: strategy(Reentry(*args), **flags) for name, flags in STRESS.items()})
    return policies, primary


def history(root, day, capture):
    """Check original inputs and rebuild the common clock before evaluating any policy."""
    if day in EXTRA:
        data = load_day(root, day)
        previous = frozen(REPORTS / "tsla-v11-v1-nov30.json", REFERENCES["nov30"])
        if previous["by_day"][day]["inputs"] != data[-1] or previous["recording"] != capture.audit:
            raise ValueError(f"{day} changed additional data")
        return data, data[3], None
    data = market(root, day, capture)
    v18 = frozen(V18 / "summary.json", PRIMARY)["daily"][day]
    v19 = frozen(PREVIOUS / "summary.json", PRIOR_DIGEST)["daily"][day]
    blocks = verified_clock(data[3], v18["clock_checks"] + v19["clock_checks"])
    if _digest(blocks) != v19["clock_sha256"]:
        raise ValueError("V19 clock mismatch")
    ledger = read_ledger(PREVIOUS / f"{day}.json.gz", v19["ledger_sha256"])
    return data, blocks, ledger["runs"][BASE]


def session(day, root, capture, model, prior, download):
    data, blocks, reference = history(root, day, capture)
    _, states, prints, _, source = data
    local, start, stop, grid, matrix = inputs(data, day, capture)
    initial = _digest(blocks)
    checks = []
    for _ in range(10):
        policies, primary = cases(day, model, prior, grid, matrix)
        parts, runs, failures = evaluate_cases(states, prints, blocks, local, start, stop, policies, tuple(policies))
        if not checks and reference is not None and runs[BASE] != reference:
            raise ValueError(f"{day} could not reproduce V19")
        if not failures:
            break
        updated, audit = resolve(root, blocks, source["aws"], failures, download=download)
        checks.append(audit)
        if len(updated) == len(blocks):
            break
        blocks = updated
    else:
        raise ValueError("unresolved block clock")
    reused = []
    if runs[BASE] == reference:
        reused.append(BASE)
        del runs[BASE]
    ledger = dict(runs=runs, decisions=[[t, *entry] for t, entry in primary.log.items()])
    print(day, "finished", flush=True)
    return dict(intervals=parts, summary={k: totals(rows) for k, rows in parts.items()},
                initial_clock_sha256=initial, clock_checks=checks, clock_sha256=_digest(blocks),
                reused=reused, ledger=ledger)


def grouped(daily, days):
    return group_cases(daily, days, main=MAIN, controls=CONTROLS)


def assess(daily, groups):
    if tuple(daily) != DAYS or len(set(DAYS)) != len(DAYS):
        raise ValueError("expected every day exactly once")
    scores = groups["comparison"]["summary"]
    main, old = scores[MAIN], scores[BASE]
    checks = dict(beats_v19=(main.get("net_bps") is not None and old.get("net_bps") is not None
                             and main["net_usd"] > old["net_usd"] and main["net_bps"] > old["net_bps"]))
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
    previous = frozen(PREVIOUS / "summary.json", PRIOR_DIGEST)
    prior = frozen(TEACHER, TEACHER_DIGEST)
    fitted = frozen(MODEL, DIGEST)
    capture = recordings(root)[MEDIAN]
    if (previous["model_sha256"] != TEACHER_DIGEST or fitted["teacher_sha256"] != TEACHER_DIGEST
            or tuple(fitted["days"]) != TRAIN or max(TRAIN) >= min(DAYS) or fitted["delay_ms"] != DELAY_MS
            or fitted["floor_us"] != capture.clocks[SYMBOL].median_age):
        raise ValueError("unexpected training inputs, timing or teacher")
    worker = partial(session, root=root, capture=capture, model=fitted["model"], prior=prior["model"],
                     download=download)
    daily = parallel(worker, DAYS, workers)
    groups = {name: grouped(daily, days) for name, days in GROUPS.items()}
    verdict = assess(daily, groups)
    output.mkdir(parents=True, exist_ok=False)
    for day, row in daily.items():
        row["ledger_sha256"] = save_ledger(output / f"{day}.json.gz", row.pop("ledger"))
    save(output / "summary.json", dict(
        mode="paper_only_archive_replay", version=20, symbol=SYMBOL, dates=GROUPS,
        assumptions=previous["assumptions"], model_sha256=DIGEST, v19_sha256=PRIOR_DIGEST,
        extra_inputs_sha256=REFERENCES["nov30"], daily=daily, groups=groups, assessment=verdict))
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
