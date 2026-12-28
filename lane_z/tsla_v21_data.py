"""Pinned Hyperliquid-only training sessions for the offline V21 forced-exit model."""

from pathlib import Path

from .tsla_v6 import REPORTS
from .tsla_v10_days import _hourly_files, _load_archive
from .tsla_v11 import GROUPS, frozen, inputs
from .tsla_v13 import PRIOR
from .tsla_v13_days import WEEKS, _digest, load_day
from .tsla_v14_days import DIGEST, DIRECTORY, MANIFEST, RESERVED


_V11 = {day: group for group in ("may11", "may18", "june") for day in GROUPS[group]}
# May 1 and June 1 were already used to fit V20.
_V14 = RESERVED["apr27"][:-1] + RESERVED["jun01"][1:]
TRAIN = tuple(sorted((*WEEKS[0], *_V14, *_V11)))


def market(root, day, capture):
    """Return original receipts, states, prints, block evidence and audit without repairs."""
    if day not in TRAIN:
        raise ValueError("outside V21 training dates")
    root = Path(root)
    group = _V11.get(day, "regular")
    prior = frozen(REPORTS / f"tsla-v11-{group}.json", PRIOR[group])
    if capture.audit != prior["recording"]:
        raise ValueError("unexpected delivery recording")
    if day in _V11:
        data, _ = inputs(root, day, capture)
        if data[-1] != prior["by_day"][day]["inputs"]:
            raise ValueError(f"{day}: V11 inputs changed")
        return data
    if day in _V14:
        # Load the weekly TSLA tape directly, without the V14 cross-market feed.
        data = _load_archive(root / DIRECTORY, day, _hourly_files(day))
        if _digest(day, data[-1]) != frozen(MANIFEST, DIGEST)["weekly"][day]:
            raise ValueError(f"{day}: V14 market inputs or block times changed")
        return data
    return load_day(root, day)
