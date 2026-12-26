"""Summarize saved TSLA quote comparisons in USDC without market archives or networking."""

import json
from collections import Counter

import numpy as np

from .tsla_v15 import read_ledger
from .tsla_v16 import summarize, totals
from .tsla_v16_review import pair_fills
from .tsla_v18 import DAYS, MODEL, TARDIS_CHECK, shadow_stats
from .tsla_v18_value import select


def review(folder):
    report = json.loads((folder / "summary.json").read_bytes())
    closed, rows = Counter(), []
    daily, incomplete = {}, []
    for day in DAYS:
        info = report["daily"][day]
        ledger = read_ledger(folder / f"{day}.json.gz", info["ledger_sha256"])
        paths = ledger["runs"]["value_500"]
        score = totals([summarize(path) for path in paths])
        if score != info["summary"]["value_500"]:
            raise ValueError(f"{day} order ledger mismatch")
        if score["scoreable"]:
            daily[day] = score["net_usd"]
            if day in TARDIS_CHECK:
                for p in paths:
                    closed.update(pair_fills(p["fills"], report["assumptions"]))
        else:
            incomplete.append(day)
        if day in TARDIS_CHECK:
            rows.extend(ledger["shadow"])
    shadow = shadow_stats(rows)
    if shadow != report["shadow"]:
        raise ValueError("paired estimates changed")
    negative = 0
    for row in rows:
        scores = np.asarray(row[1:5]).reshape(2, 2)
        side = select(scores)
        if side and scores[0 if side == (1,) else 1, 1] < 0:
            negative += 1
    return dict(full_day_net_usdc=daily, incomplete=incomplete,
                primary_closes=dict(closed) if all(d in daily for d in TARDIS_CHECK) else None,
                primary_shadows=dict(shadow, selected_with_both_values_negative=negative))


if __name__ == "__main__":
    print(json.dumps(review(MODEL.parent / "replay"), indent=2))
