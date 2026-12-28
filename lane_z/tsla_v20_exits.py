"""Post-replay diagnostic of forced TSLA closes. Reject any changed decision, order or fill."""

import argparse
import hashlib
import json
from collections import Counter
from functools import partial
from pathlib import Path

from .tsla_v8_feeds import recordings
from .tsla_v9 import MEDIAN, parallel
from .tsla_v11 import frozen
from .tsla_v11_clock import _digest
from .tsla_v13 import save
from .tsla_v15 import read_ledger
from .tsla_v16 import evaluate_cases
from .tsla_v16_review import pair_fills
from .tsla_v18_train import inputs
from .tsla_v19 import verified_clock
from .tsla_v20 import DELAY_MS, DIGEST, FOLDER, MAIN, MODEL, history
from .tsla_v20_policy import Reentry


def attribute(paths, events, costs):
    """Each aggressive fill ends flat, so matching lots can restart at that point."""
    events = iter(events)
    result = []
    for path in paths:
        if path["failure"]:
            raise ValueError("unscored interval")
        expected = Counter({k[:-6]: count for k, count in path["counts"].items() if k.endswith("_exits")})
        leg = []
        for f in path["fills"]:
            leg.append(f)
            if f["maker"]:
                continue
            e = next(events, None)
            if (not e or any(f[k] != e[k] for k in ("side", "lots", "time"))
                    or not path["start"] <= e["trigger"] <= e["requested"] < f["time"] < path["stop"]):
                raise ValueError("unmatched forced close")
            expected[e["reason"]] -= 1
            valid = ("spread", "invalid", "stale") if e["reason"] == "feed" else (e["reason"],)
            if e["cause"] not in valid:
                raise ValueError("unrecognized close trigger")
            stats = pair_fills(leg, costs)
            result.append(dict(e, gross_usd=stats["forced_gross_usd"], net_usd=stats["forced_net_usd"]))
            leg.clear()
        if any(expected.values()):
            raise ValueError("missing or duplicate exit")
        pair_fills(leg, costs)
    if next(events, None) is not None:
        raise ValueError("unexpected exit record")
    return result


def trace(day, *, root, folder, capture, daily, costs):
    info = daily[day]
    saved = read_ledger(Path(folder) / f"{day}.json.gz", info["ledger_sha256"])
    data, blocks, _ = history(root, day, capture)
    _, states, prints, _, _ = data
    blocks = verified_clock(blocks, info["clock_checks"])
    if _digest(blocks) != info["clock_sha256"]:
        raise ValueError("changed clock")
    local, start, stop, grid, matrix = inputs(data, day, capture)
    model = frozen(MODEL, DIGEST)["model"]
    policy = Reentry(model, grid, matrix, record=True)
    events = []
    cases = {MAIN: (DELAY_MS, {}, dict(choose=policy, protect=True, exit_events=events))}
    _, runs, failures = evaluate_cases(states, prints, blocks, local, start, stop, cases, (MAIN,))
    if (failures or runs[MAIN] != saved["runs"][MAIN]
            or [[t, *entry] for t, entry in policy.log.items()] != saved["decisions"]):
        raise ValueError(f"{day} trace changed the paper path")
    return attribute(runs[MAIN], events, costs)


def breakdown(by_day):
    totals = {}
    for events in by_day.values():
        for event in events:
            counts = totals.setdefault(event["cause"], Counter())
            counts.update(exits=1, lots=event["lots"], net_usd=event["net_usd"], gross_usd=event["gross_usd"])
    return totals


def diagnose(root, folder, workers):
    raw = (folder / "summary.json").read_bytes()
    report = json.loads(raw)
    if report["model_sha256"] != DIGEST or report["mode"] != "paper_only_archive_replay":
        raise ValueError("different model or run")
    daily = report["daily"]
    days = tuple(d for d, info in daily.items() if info["summary"][MAIN]["scoreable"])
    worker = partial(trace, root=root, folder=folder, capture=recordings(root)[MEDIAN],
                     daily=daily, costs=report["assumptions"])
    results = parallel(worker, days, workers)
    return dict(mode="paper_only_archive_replay", replay_sha256=hashlib.sha256(raw).hexdigest(),
                complete_days=results, causes=breakdown(results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--folder", type=Path, default=FOLDER)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 7), default=1)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("use an unused output path")
    report = diagnose(args.root, args.folder, args.workers)
    print(save(args.output, report), report["causes"])


if __name__ == "__main__":
    main()
