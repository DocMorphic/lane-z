"""Inspect a historical V23 proposal and the liquidity forecasts available at its send time."""

import argparse
import json
from datetime import datetime, timezone
from math import exp
from pathlib import Path

import numpy as np

from .data import BPS
from .tsla_v11 import frozen
from .tsla_v13 import save
from .tsla_v15 import read_ledger
from .tsla_v16_replay import SIZE
from .tsla_v18_train import inputs
from .tsla_v20 import history
from .tsla_v23 import DAYS, DIGEST, FOLDER
from .tsla_v23_labels import HORIZONS
from .tsla_v23_liquidity import features, predict
from .tsla_v23_train import models


def describe(row, moves, costs):
    """Express price changes in bp and predicted log size ratios as geometric multipliers."""
    t, side, price, opened, net, _, (p, win, conditional), _, keep, _ = row
    if side not in (1, -1) or moves.shape != (2, len(HORIZONS), 2) or not np.isfinite(moves).all():
        raise ValueError("invalid proposal or movement forecast")
    levels = {}
    for h, seconds in enumerate(HORIZONS):
        levels[str(seconds)] = {name: dict(move_bps=float(px), size_multiplier=exp(size))
                                for name, (px, size) in zip(("bid", "ask"), moves[:, h], strict=True)}
    notional = price * SIZE * costs["lot_size"]
    return dict(sent_utc=datetime.fromtimestamp(t/1_000_000, timezone.utc).isoformat(),
                side="buy" if side == 1 else "sell", limit=price, proposed_usd=notional,
                post_arrival_forecast=levels, p_open=p, p_win_given_open=win, p_profitable_open=p*win,
                conditional_net_bps=conditional, expected_net_usd=p*conditional*notional/BPS,
                would_send=keep, outcome=dict(opened=bool(opened), opening_net_usd=net))


def example(root, day, path, index):
    capture, _, _, _, liquidity = models(root)
    report = json.loads((FOLDER / "replay/summary.json").read_bytes())
    if report["model_sha256"] != DIGEST:
        raise ValueError("changed order model")
    ledger = read_ledger(FOLDER / "replay" / f"{day}.json.gz", report["daily"][day]["ledger_sha256"])
    if not 0 <= index < len(ledger[path]):
        raise ValueError(f"{day} has {len(ledger[path])} {path} proposals")
    row = ledger[path][index]
    data, _, _ = history(root, day, capture)
    local, _, _, grid, matrix = inputs(data, day, capture)
    pos = np.flatnonzero(grid == row[0])
    if len(pos) != 1:
        raise ValueError("not a received decision time")
    moves = predict(liquidity, features(local, grid, matrix))[pos[0]]
    return dict(mode="paper_only_archive_example", model_sha256=DIGEST, day=day, path=path, index=index,
                **describe(row, moves, report["assumptions"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    parser.add_argument("--day", choices=DAYS, default=DAYS[0])
    parser.add_argument("--path", choices=("shadow", "entries"), default="entries")
    parser.add_argument("--index", type=int, default=0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = example(args.root, args.day, args.path, args.index)
    if args.output:
        save(args.output, result)
    else:
        print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
