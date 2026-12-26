"""Five independent continuations of a TSLA quote decision for offline labels only."""

from copy import copy
from math import fsum

from .data import BPS
from .tsla_passive import MAKER_FEE_BPS
from .tsla_v4 import EXEC
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import RESERVE, run


ACTIONS = {"normal": (0, 0), "wide_bid": (1, 0), "wide_ask": (-1, 0),
           "pull_bid": (0, 1), "pull_ask": (0, -1)}


def cash(fills, inventory):
    """Future cash, including liquidation of the common starting position."""
    if inventory + sum(f["side"] * f["lots"] for f in fills):
        raise ValueError("unclosed shadow position")
    return fsum(f["usd"] * (-f["side"] - ((MAKER_FEE_BPS if f["maker"] else EXEC.fee_bps)
                                         + EXEC.slippage_bps) / BPS) for f in fills)


def outcomes(book, local, t, stop, inventory, live):
    """Change one decision, then run V16 until the common close request and any retries."""
    if t + RESERVE >= stop:
        raise ValueError("no decision in closing guard")
    # run() starts closing RESERVE before stop. Preserve that time for delayed exits.
    close_by = min(stop, t + 5 * SECOND + RESERVE)
    values, failures = {}, {}
    for name, (wide, pull) in ACTIONS.items():
        path = run(copy(book), local, t, close_by, branch=(inventory, live, pull),
                   widen={t: wide} if wide else None)
        if path["failure"]:
            values[name] = None
            failures[name] = path["failure"]
        else:
            values[name] = cash(path["fills"], inventory)
    return values, failures


def differences(values):
    """Both rows are paired against the corresponding one-check pull."""
    return [[values[name] - values["pull_" + side] for name in ("normal", "wide_" + side)]
            for side in ("bid", "ask")]
