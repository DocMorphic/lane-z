"""Reconcile V24 training, forecasts, orders and cash without the original market archive."""

import argparse
import json
from collections import Counter
from datetime import datetime, timezone
from math import fsum, isclose
from pathlib import Path

import numpy as np

from .data import BPS
from .tsla_v10_replay import ACK
from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v15 import CASH, read_ledger
from .tsla_v15_schedule import SECOND
from .tsla_v16 import summarize, totals
from .tsla_v16_review import pair_fills
from .tsla_v21_labels import labels
from .tsla_v21_review import common
from .tsla_v24 import (BASE, CONTROLS, DAYS, DIGEST, ENTRY_DIGEST, FOLDER, GROUPS, LOCAL, MAIN, MODEL,
                       PREVIOUS, REFERENCE, SHORT_EXIT, TRAIN, reference, statistics)
from .tsla_v24_lots import outcome, position
from .tsla_v24_model import Predictor, predict
from .tsla_v24_policy import NAMES, episode
from .tsla_v24_train import estimate


def conditions(rows, model):
    """Diagnose how often the two requirements overlap without moving either threshold."""
    severity, advantage = predict(model, [r["x"] for r in rows]).T
    risk = severity >= model["threshold"]
    positive = advantage > 0

    def count(mask):
        indices = np.flatnonzero(mask)
        return dict(checks=len(indices), episodes=len({rows[i]["episode"] for i in indices}))

    return dict(high_risk=count(risk), positive_advantage=count(positive), both=count(risk & positive),
                best_advantage_at_high_risk_bps=float(advantage[risk].max()) if risk.any() else None)


def check_fit(fitted):
    rows = read_ledger(FOLDER / "pairs.json.gz", fitted["pairs_sha256"])
    if tuple(rows) != TRAIN or tuple(fitted["features"]) != NAMES:
        raise ValueError("unexpected training inputs")
    for d, samples in rows.items():
        counts = fitted["daily"][d]
        if (len(samples) != counts["completed_checks"]
                or sum(r["exit_bps"] is None for r in samples) != counts["unresolved_exits"]):
            raise ValueError("incorrect training counts")
    refit = estimate(rows)
    for k, v in refit.items():
        if k == "columns":
            if v != fitted["model"][k]:
                raise ValueError("changed target order")
        else:
            np.testing.assert_allclose(v, fitted["model"][k], rtol=1e-10, atol=1e-10)
    return conditions([r for day in rows.values() for r in day if r["exit_bps"] is not None], fitted["model"])


def check_positions(paths, rows, fitted, *, shadow):
    costs, model = fitted["assumptions"], fitted["model"]
    predict = Predictor(model)
    seen, exits = set(), {}
    for p in paths:
        fired = checked = 0
        for r in rows:
            t, n = r["t"], r["confirmed"]
            if not p["start"] <= t < p["stop"]:
                continue
            if (t in seen or t % SECOND or n <= 0 or n != sum(f["time"] <= t-ACK for f in p["fills"])
                    or shadow and p["failure"]):
                raise ValueError("unverified confirmation time")
            seen.add(t)
            past, future = p["fills"][:n], p["fills"][n:]
            pos = position(past, r["inventory"], t, costs)
            if (pos["notional_usd"] != r["notional_usd"] or episode(past) != r["episode"]
                    or r["mark_bps"] != r["x"][NAMES.index("mark_bps")]):
                raise ValueError("changed position or mark")
            loss, advantage = predict(r["x"])
            np.testing.assert_allclose((loss, advantage), r["prediction"], rtol=1e-10, atol=1e-10)
            alert = loss >= model["threshold"] and advantage > 0
            if r["alert"] != alert or r["fire"] != (alert and not shadow):
                raise ValueError("incorrect early exit decision")
            checked += 1
            if p["failure"]:
                continue
            net = outcome(pos, future, costs)
            if shadow and not isclose(net * BPS / pos["notional_usd"], r["hold_bps"], abs_tol=1e-9):
                raise ValueError("incorrect baseline outcome")
            if r["fire"]:
                fired += 1
                exits[t] = net
        if not p["failure"] and (checked != p["counts"].get("protected_checks", 0) + fired
                                 or fired < p["counts"].get("early_exits", 0)):
            raise ValueError("missing inventory checks or triggers")
    if len(seen) != len(rows):
        raise ValueError("decision outside replay")
    return exits


def opening_summary(values):
    losses, wins = [v for v in values if v < 0], [v for v in values if v > 0]
    return dict(openings=len(values), wins=len(wins), losses=len(losses), worst_usd=min(values, default=None),
                mean_loss_usd=fsum(losses)/len(losses) if losses else None,
                mean_win_usd=fsum(wins)/len(wins) if wins else None, net_usd=fsum(values))


def reconcile(paths, info, case, costs):
    parts = [summarize(path) for path in paths]
    if parts != info["intervals"][case] or totals(parts) != info["summary"][case]:
        raise ValueError("unreconciled policy")
    cash = []
    for path, part in zip(paths, parts, strict=True):
        if path["failure"]:
            cash.append(None)
            continue
        row = pair_fills(path["fills"], costs)
        row["forced_exits"] = sum(not f["maker"] for f in path["fills"])
        if not isclose(row["resting_net_usd"] + row["forced_net_usd"], totals([part])["net_usd"], abs_tol=1e-9):
            raise ValueError("interval cash mismatch")
        cash.append(row)
    return cash


def compare(daily, exits, openings, names):
    result = common(daily, exits, DAYS, names)
    for subset, days in (("matched", DAYS), ("full", result["complete_dates"])):
        for k, score in result[subset].items():
            values = [v for d in days for i, rows in enumerate(openings[d][k])
                      if all(exits[d][other][i] is not None for other in names) for v in rows]
            summary = opening_summary(values)
            if not isclose(score["net_usd"], summary.pop("net_usd"), abs_tol=1e-9):
                raise ValueError("opening cash does not reconcile")
            score.update(summary)
    return result


def first_alerts(forecasts, threshold=None):
    """Show every first signal with the original inventory held fixed, including missing exits."""
    first = {}
    for d in sorted(forecasts):
        for r in sorted(forecasts[d]["shadow"], key=lambda r: r["t"]):
            if (r["alert"] if threshold is None else r["prediction"][0] >= threshold):
                first.setdefault(r["episode"], r)
    result = []
    for r in first.values():
        loss, advantage = r["prediction"]
        scale = r["notional_usd"] / BPS
        result.append(dict(utc=datetime.fromtimestamp(r["t"]/SECOND, timezone.utc).isoformat(),
                           inventory_lots=r["inventory"], notional_usd=r["notional_usd"],
                           predicted_loss_bps=loss, predicted_advantage_bps=advantage,
                           hold_net_usd=r["hold_bps"] * scale,
                           close_net_usd=None if r["exit_bps"] is None else r["exit_bps"] * scale))
    return result


def review(folder):
    fitted = frozen(MODEL, DIGEST)
    training = check_fit(fitted)
    previous = frozen(PREVIOUS / "summary.json", REFERENCE)["daily"]
    report = json.loads((folder / "summary.json").read_bytes())
    costs = fitted["assumptions"]
    if (report["model_sha256"] != DIGEST or report["entry_sha256"] != ENTRY_DIGEST
            or report["v23_sha256"] != REFERENCE or report["assumptions"] != costs):
        raise ValueError("changed models or assumptions")
    daily, forecasts, exits, openings = report["daily"], {}, {}, {}
    actions, days = Counter(verified_branches=0), Counter()
    identical = Counter()
    for d, info in daily.items():
        ledger = read_ledger(folder / f"{d}.json.gz", info["ledger_sha256"])
        runs = ledger.pop("runs")
        original = reference(d, previous)
        for k in info["reused"]:
            if k in runs or k not in original:
                raise ValueError("unexpected reused ledger")
            runs[k] = original[k]
        if set(runs) != set(info["intervals"]):
            raise ValueError("missing policy")
        forecasts[d] = ledger
        identical["primary"] += int(runs[MAIN] == original[BASE])
        identical["short"] += int(runs[SHORT_EXIT] == original[LOCAL])
        check_positions(original[BASE], ledger["shadow"], fitted, shadow=True)
        fired = check_positions(runs[MAIN], ledger["decisions"], fitted, shadow=False)
        actions["requests"] += len(fired)
        # Reconcile a shadow exit with the real paper path only at identical decision states.
        actual = {r["t"]: r for r in ledger["decisions"] if r["fire"]}
        for r in ledger["shadow"]:
            t = r["t"]
            if (t in fired and r["alert"] and r["exit_bps"] is not None
                    and all(r[k] == actual[t][k] for k in ("x", "episode", "confirmed", "notional_usd"))):
                if not isclose(fired[t], r["exit_bps"] * r["notional_usd"] / BPS, abs_tol=1e-9):
                    raise ValueError("immediate exit disagrees with policy replay")
                actions["verified_branches"] += 1
        exits[d] = {k: reconcile(paths, info, k, costs) for k, paths in runs.items()}
        openings[d] = {}
        for case in (MAIN, *CONTROLS):
            openings[d][case] = [
                [r["passive_net_usd"] - r["forced_cost_usd"] for r in labels(p, costs)]
                if not p["failure"] else None for p in runs[case]]
        actions["aggressive"] += sum(p["counts"].get("early_exits", 0) for p in runs[MAIN] if not p["failure"])
        net = info["summary"][MAIN].get("net_usd")
        if net is not None:
            days["positive" if net > 0 else "negative" if net < 0 else "flat"] += 1
            days["above_cash"] += int(net > CASH)
        else:
            days["incomplete"] += 1
    stats = statistics(daily, forecasts, fitted["model"]["constant"])
    if any(v != report[k] for k, v in stats.items()):
        raise ValueError("inconsistent scores, assessment or grouped totals")
    examples = first_alerts(forecasts)
    if len(examples) != stats["all_dates"]["first_alerts"]["episodes"]:
        raise ValueError("unreconciled alerts")
    scoring = conditions([r for d in DAYS for r in forecasts[d]["shadow"]], fitted["model"])
    return dict(days=days, actions=actions, identical_dates=identical, first_alerts=examples,
                conditions=dict(training=training, replay=scoring),
                first_risk_warnings=first_alerts(forecasts, fitted["model"]["threshold"]),
                primary=compare(daily, exits, openings, (MAIN,)),
                paired={k: compare(daily, exits, openings, (MAIN, k)) for k in CONTROLS},
                short=compare(daily, exits, openings, (LOCAL, SHORT_EXIT)),
                controls=compare(daily, exits, openings, (MAIN, *CONTROLS)),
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
