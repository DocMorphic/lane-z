"""Reconcile the published TSLA quote forecasts and paper ledgers without market archives."""

import argparse
import json
from math import isclose
from pathlib import Path

from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v15 import read_ledger
from .tsla_v16 import summarize, totals
from .tsla_v16_review import pair_fills
from .tsla_v21_review import common
from .tsla_v22 import (CONTROLS, DAYS, DIGEST, FOLDER, GROUPS, MAIN, MODEL, PREVIOUS,
                       PRIOR, REFERENCE, V20, reconcile, references, statistics)


def review(folder):
    fitted = frozen(MODEL, DIGEST)
    old = frozen(V20 / "summary.json", PRIOR)
    prior = frozen(PREVIOUS / "summary.json", REFERENCE)
    report = json.loads((folder / "summary.json").read_bytes())
    if (report["model_sha256"] != DIGEST or report["v21_sha256"] != REFERENCE
            or report["assumptions"] != old["assumptions"]
            or sum(d["known"] for d in fitted["daily"].values()) != fitted["model"]["pairs"]):
        raise ValueError("unexpected forecast inputs or costs")
    daily, costs, exits = report["daily"], report["assumptions"], {}
    for d, info in daily.items():
        ledger = read_ledger(folder / f"{d}.json.gz", info["ledger_sha256"])
        runs = ledger["runs"]
        original = references(d, old["daily"][d], prior["daily"][d])
        for k in info["reused"]:
            if k in runs or k not in original:
                raise ValueError("unexpected reused ledger")
            runs[k] = original[k]
        if set(runs) != set(info["intervals"]):
            raise ValueError("missing policy")
        if reconcile(runs[MAIN], ledger["joins"], costs) != info["joined"]:
            raise ValueError("unreconciled early orders")
        for _, side, _, prediction, _ in ledger["joins"]:
            if (any(side * post <= 0 or side * (pre + post) <= 0 for pre, post in prediction)
                    or side * sum(v[1] for v in prediction) / 2 < fitted["threshold_bps"]):
                raise ValueError("order disagrees with forecast")
        exits[d] = {}
        for case, paths in runs.items():
            parts = [summarize(path) for path in paths]
            if parts != info["intervals"][case] or totals(parts) != info["summary"][case]:
                raise ValueError(f"{d} unreconciled {case}")
            by_interval = []
            for p, part in zip(paths, parts, strict=True):
                if p["failure"]:
                    by_interval.append(None)
                    continue
                cash = pair_fills(p["fills"], costs)
                cash["forced_exits"] = sum(not f["maker"] for f in p["fills"])
                if not isclose(cash["resting_net_usd"] + cash["forced_net_usd"], totals([part])["net_usd"],
                               abs_tol=1e-9):
                    raise ValueError("interval cash mismatch")
                by_interval.append(cash)
            exits[d][case] = by_interval
    stats = statistics(daily)
    if any(v != report[k] for k, v in stats.items()):
        raise ValueError("inconsistent scores, assessment or grouped totals")
    return dict(primary=common(daily, exits, DAYS, (MAIN,)),
                paired={k: common(daily, exits, DAYS, (MAIN, k)) for k in CONTROLS},
                controls=common(daily, exits, DAYS, (MAIN, *CONTROLS)),
                comparison=common(daily, exits, GROUPS["comparison"], tuple(daily[DAYS[0]]["intervals"])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=FOLDER / "replay")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = review(args.folder)
    if args.output:
        save(args.output, result)
    else:
        print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
