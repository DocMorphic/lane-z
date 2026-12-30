"""Reconcile V23 proposals, simulated orders, FIFO cash and shared periods without raw archives."""

import argparse
import json
from collections import Counter
from math import isclose, isfinite
from pathlib import Path

from .data import BPS
from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v15 import read_ledger
from .tsla_v15_schedule import SECOND
from .tsla_v16 import summarize, totals
from .tsla_v16_replay import RESERVE, SIZE
from .tsla_v16_review import pair_fills
from .tsla_v21_labels import _index, labels
from .tsla_v21_review import common
from .tsla_v23 import (BASE, CONTROLS, DAYS, DIGEST, FOLDER, GROUPS, LIQ_DIGEST, MAIN, MODEL,
                       REPLAY, accept, ledgers, previous_days, statistics)
from .tsla_v23_labels import HORIZONS
from .tsla_v23_train import LIQUIDITY


def check_rows(paths, rows, costs, cutoff, *, filtered):
    """Match every eligible opening, including profitable orders the shadow rule would skip."""
    seen, amounts = set(), Counter()
    for path in paths:
        if path["failure"]:
            continue
        _, resting = _index(path)
        limit = path["stop"] - RESERVE - (max(HORIZONS) + 1) * SECOND
        opened = {(r["sent"], r["side"]): r for r in labels(path, costs)
                  if filtered or r["sent"] < limit}
        rejects = 0
        for t, side, price, active, usd, net, full, short, keep, short_keep in rows:
            if not path["start"] <= t < limit:
                continue
            key = t, side
            if (t % SECOND or side not in (1, -1) or not isfinite(price) or price <= 0 or key in seen
                    or keep != accept(full, cutoff) or short_keep != accept(short, cutoff) or filtered and not keep):
                raise ValueError("invalid order or veto decision")
            seen.add(key)
            order = resting.get(key)
            if order is None:
                rejects += 1
            elif order["price"] != price:
                raise ValueError("submitted price differs from resting price")
            else:
                amounts["rested"] += 1
                amounts["any_fill"] += int(order["filled"] > 0)
            opening = opened.pop(key, None)
            realized = opening["passive_net_usd"] - opening["forced_cost_usd"] if opening else 0.
            if (active != int(opening is not None) or not isclose(realized, usd, abs_tol=1e-10)
                    or not isclose(net, realized * BPS / (price * SIZE * costs["lot_size"]), abs_tol=1e-9)):
                raise ValueError("incorrect profitable opening label")
            amounts["openings"] += active
            amounts["wins"] += int(usd > 0)
            amounts["net_usd"] += usd
        if opened or rejects > path["counts"].get("rejected", 0):
            raise ValueError("missing openings or unexplained nonresting proposals")
        amounts["rejected"] += rejects
    if len(seen) != len(rows):
        raise ValueError("proposal outside verified interval or schedule")
    return amounts


def review(folder):
    fitted = frozen(MODEL, DIGEST)
    liquidity = frozen(LIQUIDITY, LIQ_DIGEST)
    originals = previous_days()
    report = json.loads((folder / "summary.json").read_bytes())
    costs = fitted["assumptions"]
    if (report["model_sha256"] != DIGEST or report["v22_sha256"] != REPLAY
            or report["liquidity_sha256"] != LIQ_DIGEST or report["assumptions"] != costs):
        raise ValueError("changed models or assumptions")
    for h, row in enumerate(liquidity["models"]):
        if any(m["pairs"] != sum(d["known"][h] for d in liquidity["daily"].values()) for m in row.values()):
            raise ValueError("liquidity training sample mismatch")
    for k in ("proposals", "openings", "wins"):
        if any(m[k] != sum(d[k] for d in fitted["daily"].values()) for m in (fitted["short"], fitted["full"])):
            raise ValueError("order training count mismatch")
    daily, forecasts, exits = report["daily"], {}, {}
    accounts = dict(shadow=Counter(), entries=Counter())
    for d, info in daily.items():
        ledger = read_ledger(folder / f"{d}.json.gz", info["ledger_sha256"])
        runs = ledger.pop("runs")
        original = ledgers(d, originals)
        for k in info["reused"]:
            if k in runs or k not in original:
                raise ValueError("unexpected reused ledger")
            runs[k] = original[k]
        if set(runs) != set(info["intervals"]):
            raise ValueError("missing policy")
        forecasts[d] = ledger
        for key, paths in (("shadow", original[BASE]), ("entries", runs[MAIN])):
            accounts[key].update(check_rows(paths, ledger[key], costs, fitted["cutoff"], filtered=key == "entries"))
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
    stats = statistics(daily, forecasts, fitted["full"]["constant"])
    if any(v != report[k] for k, v in stats.items()):
        raise ValueError("inconsistent scores, assessment or grouped totals")
    primary = common(daily, exits, DAYS, (MAIN,))
    if primary["matched"] and not isclose(accounts["entries"]["net_usd"], primary["matched"][MAIN]["net_usd"],
                                           abs_tol=1e-9):
        raise ValueError("entry cash disagrees with all completed intervals")
    return dict(proposals=accounts, primary=primary,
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
