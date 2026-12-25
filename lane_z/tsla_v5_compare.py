"""Rebuild the V5 three-date comparison from the published paper ledgers."""

import hashlib
import json
from pathlib import Path

from .replay import ReplayResult, Trade
from .tsla_cadence import TARDIS_CHECK
from .tsla_execution import execution_summary
from .tsla_v4 import summary
from .tsla_v5 import GROUPS


def ledger(case):
    stats = case["stats"]
    trades = [Trade(**{key: row[key] for key in Trade.__dataclass_fields__}) for row in case["trades"]]
    result = ReplayResult(trades, stats["attempts"], stats["missed_entries"], stats["partial_entries"],
                          stats["delayed_exits"], stats["unresolved_positions"], stats["funding_crossings"],
                          stats["unknown_entry_attempts"])
    if execution_summary([result]) != stats:
        raise ValueError("published trade totals do not reconcile")
    return result


def compare(original, checked, evidence):
    """Replace one day, keeping the other days exactly once and in date order."""
    day = json.loads(evidence)["day"]
    if (day not in TARDIS_CHECK or tuple(original["by_day"]) != TARDIS_CHECK
            or list(checked["by_day"]) != [day]
            or checked["block_evidence_sha256"] != hashlib.sha256(evidence).hexdigest()):
        raise ValueError("missing or unexpected execution date")
    for key in original.keys() - {"summary", "by_day"}:
        if original[key] != checked[key]:
            raise ValueError(f"mismatched paper settings for {key}")
    updated = checked["by_day"][day]
    for key in ("sha256", "clock_sha256", "signals"):
        if updated[key] != original["by_day"][day][key]:
            raise ValueError(f"decision inputs changed for {key}")
    days = {**original["by_day"], day: updated}
    return {
        method: {
            case: summary([ledger(row["runs"][method][case]) for row in days.values()])
            for case in ("nominal", "block", "extended", "slow", "lag")
        }
        for method in ("v1", "follow", "fade")
    }


def comparison(path):
    evidence = (path / "tsla-v5-clock.json").read_bytes()
    for group, (target, dates) in GROUPS.items():
        if dates != TARDIS_CHECK:
            continue
        original = json.loads((path / f"tsla-v5-{group}.json").read_bytes())
        checked = json.loads((path / f"tsla-v5-{group}-check.json").read_bytes())
        if original["group"] != group or original["symbol"] != f"xyz:{target}":
            raise ValueError("wrong market report")
        yield target, compare(original, checked, evidence)


def main():
    def cell(row):
        return f'{row["net_usd"]:+.5f} ({row["round_trips"]})' if row["scoreable"] else "unknown"

    print("Market | Rule | Attempts at 500 ms | 500 ms | 750 ms | Binance +125 ms")
    print("--- | --- | ---: | ---: | ---: | ---:")
    for target, methods in comparison(Path("results/follow-up")):
        for name, runs in methods.items():
            attempts = runs["block"].get("attempts", "unknown")
            cells = [cell(runs[k]) for k in ("block", "slow", "lag")]
            print(" | ".join([target, name, str(attempts), *cells]))


if __name__ == "__main__":
    main()
