"""Latency-aware paper IOC replay against sampled historical best quotes."""

from dataclasses import dataclass
from heapq import merge

import numpy as np

from .data import BPS, US_PER_HOUR, US_PER_MS, Book
from .model import GRID_MS, MAX_AGE_MS, Features, delta_bps


FEE_BPS = 0.9
SLIPPAGE_BPS = 0.25
SPREAD_CAP_BPS = 5.0
MIN_ORDER_USD = 10.0
LOT = 0.001
ENTRY_LIMIT_BPS = 2.0
EXIT_LIMIT_BPS = 10.0
FUNDING_GUARD_MS = 30_000
EXIT_BUFFER_MS = 120_000


@dataclass(frozen=True)
class Session:
    day: str
    symbol: str
    grid: np.ndarray
    signal_end: int
    features: Features
    venue: Book

    @property
    def can_signal(self) -> np.ndarray:
        offset = self.grid % US_PER_HOUR
        guard = FUNDING_GUARD_MS * US_PER_MS
        return (self.grid < self.signal_end) & (offset >= guard) & (offset < US_PER_HOUR - guard)


@dataclass(frozen=True)
class Execution:
    hold_ms: int
    delay_ms: int = 250
    fee_bps: float = FEE_BPS
    slippage_bps: float = SLIPPAGE_BPS
    notional_usd: float = 100.0
    max_venue_age_ms: int = MAX_AGE_MS
    lot_size: float = LOT
    min_order_usd: float = MIN_ORDER_USD
    fee_per_unit_usd: float = 0.0


@dataclass(frozen=True)
class Trade:
    decision: int
    entry_time: int
    exit_time: int
    side: int
    size: float
    entry_usd: float
    gross_usd: float
    midpoint_move_usd: float
    fees_usd: float
    slippage_usd: float

    @property
    def net_usd(self) -> float:
        return self.gross_usd - self.fees_usd - self.slippage_usd


@dataclass
class ReplayResult:
    trades: list[Trade]
    attempts: int = 0
    missed_entries: int = 0
    partial_entries: int = 0
    delayed_exits: int = 0
    unresolved_positions: int = 0
    funding_crossings: int = 0
    unknown_entries: int = 0


def markout(session: Session, execution: Execution) -> np.ndarray:
    """Midpoint target after order arrival and after the scheduled exit arrives."""
    entry = session.grid + execution.delay_ms * US_PER_MS
    exit_time = entry + exit_delay_steps(execution) * GRID_MS * US_PER_MS
    quotes, valid = session.venue.asof(
        np.concatenate([entry, exit_time]), MAX_AGE_MS * US_PER_MS,
    )
    mid = (quotes["bid"] + quotes["ask"]) / 2
    before, after = np.split(np.where(valid, mid, np.nan), 2)
    return np.where(session.can_signal, delta_bps(after, before), np.nan)


def sides(session: Session, prediction: np.ndarray, margin_bps: float, *,
          fee_bps: float = FEE_BPS, slippage_bps: float = SLIPPAGE_BPS) -> np.ndarray:
    """Select direction at decision time using the displayed spread and cost reserve."""
    observed = session.features.quote
    with np.errstate(invalid="ignore", divide="ignore"):
        spread = BPS * (observed["ask"] - observed["bid"]) / session.features.mid
    reserve = spread + 2 * (fee_bps + slippage_bps) + margin_bps
    eligible = session.can_signal & (spread <= SPREAD_CAP_BPS) & (abs(prediction) > reserve)
    return np.where(eligible, np.sign(prediction), 0).astype(np.int8)


def price_limit(reference: float, side: int, cushion_bps: float) -> float:
    return reference * (1 + side * cushion_bps / BPS)


def fill(quote, valid: bool, side: int, limit: float, requested_lots: int, lot_size: float):
    if not valid:
        return 0, 0.0
    price, available = (quote["ask"], quote["ask_size"]) if side > 0 else (quote["bid"], quote["bid_size"])
    if side * (price - limit) > 0:
        return 0, 0.0
    displayed_lots = int(np.floor(available / lot_size + 1e-8))
    return min(requested_lots, displayed_lots), float(price)


def exit_delay_steps(execution: Execution) -> int:
    return (execution.hold_ms + execution.delay_ms + GRID_MS - 1) // GRID_MS


class IocReplay:
    """Share the same fill mechanics between independent labels and position replay."""

    require_known_exit = False

    def __init__(self, session, execution, *, exit_retry_ms=None, require_capture=False):
        self.session = session
        self.execution = execution
        self.exit_retry_ms = exit_retry_ms
        self.delay = execution.delay_ms * US_PER_MS
        self.arrival = self.arrival_times(session.grid)
        self.quotes, self.valid = session.venue.asof(
            self.arrival, execution.max_venue_age_ms * US_PER_MS,
        )
        if require_capture:
            self.valid &= self.arrival <= session.venue.clock[-1]
        self.observed = session.features.quote
        self.holding_steps = exit_delay_steps(execution)
        self.retry_step = max(1, int(np.ceil(2 * execution.delay_ms / GRID_MS)))

    def arrival_times(self, grid):
        return grid + self.delay

    def entry_limit(self, index, side, reference):
        return price_limit(reference, side, ENTRY_LIMIT_BPS)

    def enter(self, index, side):
        execution = self.execution
        reference = self.observed["ask"][index] if side > 0 else self.observed["bid"][index]
        requested = int(execution.notional_usd / reference / execution.lot_size)
        limit = self.entry_limit(index, side, reference)
        if requested == 0 or requested * execution.lot_size * limit < execution.min_order_usd:
            return requested, 0, 0.0
        lots, price = self.cross(index, side, limit, requested)
        return requested, lots, price

    def cross(self, index, side, limit, requested, debits=None):
        return fill(self.quotes[index], self.valid[index], side, limit, requested, self.execution.lot_size)

    def exit_send_index(self, index, side):
        """First planned exit submission, before order latency or retries."""
        return index + self.holding_steps

    def exit_attempts(self, first_exit):
        """Return submission indices for the initial close and any retries."""
        end = len(self.session.grid)
        if self.exit_retry_ms is not None:
            end = min(end, first_exit + self.exit_retry_ms // GRID_MS + 1)
        return range(first_exit, end, self.retry_step)

    def close(self, index, side, lots, entry_px):
        execution = self.execution
        grid = self.session.grid
        remains = lots
        exit_usd = 0.0
        exit_midpoint_usd = 0.0
        last_consumed = None
        debits = {}
        first_exit = self.exit_send_index(index, side)
        for cursor in self.exit_attempts(first_exit):
            # Each retry is a new order using only the quote visible when sent.
            if self.arrival[cursor] >= grid[-1] or not np.isfinite(self.session.features.mid[cursor]):
                continue
            # A sent exit into a gap may have filled. In strict replays we
            # cannot assume a miss and silently try the entire size again.
            if self.require_known_exit and not self.valid[cursor]:
                return None
            quote = self.quotes[cursor]
            if quote["venue"] == last_consumed:
                continue
            reference = self.observed["bid"][cursor] if side > 0 else self.observed["ask"][cursor]
            limit = price_limit(reference, -side, EXIT_LIMIT_BPS)
            exited, exit_px = self.cross(cursor, -side, limit, remains, debits)
            if exited:
                last_consumed = quote["venue"]
                remains -= exited
                exited_quantity = exited * execution.lot_size
                exit_usd += exited_quantity * exit_px
                exit_midpoint_usd += exited_quantity * (quote["bid"] + quote["ask"]) / 2
            if not remains:
                break

        if remains:
            return None

        quantity = lots * execution.lot_size
        entry_usd = quantity * entry_px
        entry_midpoint_usd = quantity * (self.quotes[index]["bid"] + self.quotes[index]["ask"]) / 2
        turnover = entry_usd + exit_usd
        return Trade(
            int(grid[index]), int(self.arrival[index]), int(self.arrival[cursor]), side, quantity, entry_usd,
            side * (exit_usd - entry_usd),
            side * (exit_midpoint_usd - entry_midpoint_usd),
            turnover * execution.fee_bps / BPS + 2 * quantity * execution.fee_per_unit_usd,
            turnover * execution.slippage_bps / BPS,
        )

    def _signals(self, direction):
        session = self.session
        indices = np.flatnonzero((direction != 0) & session.can_signal & np.isfinite(session.features.mid))
        for index in indices:
            yield int(session.grid[index]), self, index, int(direction[index])

    def run(self, direction):
        return run_interleaved([(self, direction)])


def run_interleaved(schedules):
    """Merge staggered observations for one instrument into a single position."""
    signals = (sim._signals(direction) for sim, direction in schedules)
    result = ReplayResult([])
    available_after = None
    for decision, sim, index, side in merge(*signals, key=lambda row: row[0]):
        if available_after is not None and decision < available_after:
            continue
        result.attempts += 1
        available_after = sim.arrival[index] + sim.delay
        result.unknown_entries += int(not sim.valid[index])
        requested, lots, entry_px = sim.enter(index, side)
        if not lots:
            result.missed_entries += 1
            continue
        result.partial_entries += int(lots < requested)

        trade = sim.close(index, side, lots, entry_px)
        if trade is None:
            result.unresolved_positions += 1
            break
        result.delayed_exits += int(trade.exit_time > sim.arrival[sim.exit_send_index(index, side)])
        available_after = trade.exit_time + sim.delay
        if trade.entry_time // US_PER_HOUR != trade.exit_time // US_PER_HOUR:
            result.funding_crossings += 1
        result.trades.append(trade)
    return result


def replay(session: Session, direction: np.ndarray, execution: Execution) -> ReplayResult:
    return IocReplay(session, execution).run(direction)


def summarize(reports: list[ReplayResult]) -> dict:
    trades = sorted(
        (trade for report in reports for trade in report.trades),
        key=lambda trade: trade.exit_time,
    )
    gross = sum(trade.gross_usd for trade in trades)
    midpoint_move = sum(trade.midpoint_move_usd for trade in trades)
    fees = sum(trade.fees_usd for trade in trades)
    slippage = sum(trade.slippage_usd for trade in trades)
    entry = sum(trade.entry_usd for trade in trades)
    net = sum(trade.net_usd for trade in trades)
    equity = np.r_[0.0, np.cumsum([trade.net_usd for trade in trades])]
    result = {
        field: sum(getattr(report, field) for report in reports)
        for field in (
            "attempts", "missed_entries", "partial_entries", "delayed_exits",
            "unresolved_positions", "funding_crossings",
        )
    }
    result.update({
        "round_trips": len(trades),
        "entry_notional_usd": entry,
        "midpoint_move_usd": midpoint_move,
        "spread_cost_usd": midpoint_move - gross,
        "gross_before_fees_usd": gross,
        "fees_usd": fees,
        "slippage_reserve_usd": slippage,
        "net_usd": net,
        "net_bps_per_entry_notional": BPS * net / entry if entry else None,
        "win_rate": float(np.mean([trade.net_usd > 0 for trade in trades])) if entry else None,
        "realized_drawdown_usd": float(np.max(np.maximum.accumulate(equity) - equity)),
        "hold_ms_p50": float(np.median([(t.exit_time - t.entry_time) / US_PER_MS for t in trades]))
        if trades else None,
        "complete": result["unresolved_positions"] == 0 and result["funding_crossings"] == 0,
    })
    return result
