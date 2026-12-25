"""Transfer the paper execution rules to NVDA using its own frozen forecast."""

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime

from .data import US_PER_HOUR
from .forward import frozen_models
from .tsla_cadence import tardis_inputs
from .tsla_cryptohft import BN_SYMBOL
from .tsla_execution import EXECUTION, SYMBOL
from .tsla_robustness import HOLD_MS


NVDA_MODEL_SHA256 = "82c87d28cbdf0168c369a8677c5472147bf5401ba1139a28d45b5f9e35ddf897"


def nvda_model(raw):
    """Keep the original NVDA five-second weights and the matched TSLA replay costs."""
    if hashlib.sha256(raw).hexdigest() != NVDA_MODEL_SHA256:
        raise ValueError("expected the frozen results/binance.json report")
    report = json.loads(raw)
    forecast_ms = EXECUTION.hold_ms
    reference = frozen_models(report, forecast_ms)["NVDA", forecast_ms, "cross"]
    return replace(EXECUTION, hold_ms=HOLD_MS), reference


def nvda_inputs(root, day):
    """Load NVDA tapes only, then map target and leader onto the replay's input keys."""
    rows, states, prints, audit = tardis_inputs(root, day, target="NVDA")
    start = int(datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp()) * 1_000_000
    stop = start + 24 * US_PER_HOUR
    # Tardis files are partitioned by receipt date. A venue event from the
    # previous day may legitimately arrive just after midnight.
    for tape in (states, prints):
        if any(not start <= event.receipt < stop for event in tape):
            raise ValueError(f"{day}: NVDA tape outside UTC receipt date")
    if any(max(len(state.bids), len(state.asks)) > 5 for state in states):
        raise ValueError("NVDA comparison requires five-level depth")
    rows[SYMBOL] = rows.pop("NVDA")
    rows[BN_SYMBOL] = rows.pop("NVDAUSDT")
    return rows, states, prints, audit
