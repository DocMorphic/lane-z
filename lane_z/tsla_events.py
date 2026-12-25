"""Receipt-driven equity IOC decisions using the frozen 250 ms feature definitions."""

from copy import copy
from dataclasses import dataclass

import numpy as np

from .data import US_PER_HOUR, US_PER_MS, Book
from .model import (
    GRID_MS, MAX_AGE_MS, Features, binance_features, delta_bps, features, local_features,
)
from .replay import Session, sides
from .tsla_cadence import CADENCE_MS
from .tsla_cryptohft import BN_SYMBOL
from .tsla_depth import DepthReplay, cryptohft_session
from .tsla_execution import EXIT_RETRY_MS, SYMBOL
from .tsla_liquidity import liquidity_mask
from .tsla_robustness import CHECK_MS, HOLD_MS


STEP = GRID_MS * US_PER_MS
HISTORY = 60_000 * US_PER_MS
MAX_AGE = MAX_AGE_MS * US_PER_MS


def price_events(leader, start, stop):
    """Trigger on changes in either best price. Coalesce identical receipt times."""
    last = np.r_[leader.clock[1:] != leader.clock[:-1], True]
    quotes = leader.rows[last]
    changes = (np.diff(quotes["bid"]) != 0) | (np.diff(quotes["ask"]) != 0)
    times = quotes["receive"][1:][changes]
    return times[(start <= times) & (times < stop)]


def visible_mid(book, times):
    quotes, valid = book.asof(times, MAX_AGE)
    return np.where(valid, (quotes["bid"] + quotes["ask"]) / 2, np.nan)


def event_basis(target, leader, times):
    """Use exactly the prior 240 points at t-60s through t-250ms per event."""
    offsets = np.arange(HISTORY, 0, -STEP)
    grid = (times[:, None] - offsets).ravel()
    past = delta_bps(visible_mid(leader, grid), visible_mid(target, grid)).reshape(len(times), -1)
    count = np.isfinite(past).sum(axis=1)
    now = delta_bps(visible_mid(leader, times), visible_mid(target, times))
    return np.where(count >= 0.75 * len(offsets), now - np.nansum(past, axis=1) / np.maximum(count, 1), np.nan)


def event_features(books, times):
    """Evaluate the original model at arbitrary local timestamps, in bounded batches."""
    # The longest local feature uses twenty returns, i.e. 21 observations.
    # Only the last row of each independent history can be retained.
    offsets = np.arange(CHECK_MS * US_PER_MS, -1, -STEP)
    grid = (times[:, None] - offsets).ravel()

    def sample(symbol):
        values = local_features(books[symbol], grid)
        return tuple(v[len(offsets) - 1::len(offsets)] for v in values)

    base = features(sample(SYMBOL), sample("XYZ100"), [sample("AAPL"), sample("MSFT")])
    basis = event_basis(books[SYMBOL], books[BN_SYMBOL], times)
    return binance_features(base, sample(BN_SYMBOL), basis=basis)


@dataclass(frozen=True)
class Signals:
    times: np.ndarray
    direction: np.ndarray
    forecast: np.ndarray
    liquid: np.ndarray
    events: int
    usable: int


def signals(day, rows, books, reference, execution, warmup, start, stop):
    times = price_events(books[BN_SYMBOL], max(start, warmup + HISTORY), stop)
    venue = Book.executed(rows[SYMBOL])
    predictions = np.empty(len(times))
    direction = np.zeros(len(times), dtype=np.int8)
    for begin in range(0, len(times), 2048):
        batch = slice(begin, begin + 2048)
        f = event_features(books, times[batch])
        session = Session(day, SYMBOL, times[batch], stop, f, venue)
        predictions[batch] = reference.predict(f.cross)
        direction[batch] = sides(session, predictions[batch], 0, fee_bps=execution.fee_bps,
                                 slippage_bps=execution.slippage_bps)
    chosen = direction != 0
    liquid = liquidity_mask(rows, times[chosen], direction[chosen], notional_usd=execution.notional_usd)
    return Signals(times[chosen], direction[chosen], predictions[chosen], liquid,
                   len(times), int(np.isfinite(predictions).sum()))


def confirms(book, times, direction):
    """Optional independent price check. A missing or flat one-second move abstains."""
    change = visible_mid(book, times) - visible_mid(book, times - 1_000 * US_PER_MS)
    return change * direction > 0


class EventReplay(DepthReplay):
    """A sparse timeline of potential entries and explicit close timers."""

    adaptive = False
    require_known_exit = True

    def __init__(self, day, books, signals, stop, flat_by, execution, states, prints):
        if execution.hold_ms != HOLD_MS or execution.delay_ms not in (500, 750):
            raise ValueError("use the fixed 30 s hold and 500 or 750 ms order delay")
        horizon = (HOLD_MS + 2 * execution.delay_ms + EXIT_RETRY_MS) * US_PER_MS
        latest = signals.times + horizon
        mask = (latest <= states[-1].venue) & (signals.times // US_PER_HOUR == latest // US_PER_HOUR)
        if flat_by is not None:
            mask &= latest < flat_by
        decisions = signals.times[mask]
        self.retry_us = 2 * execution.delay_ms * US_PER_MS
        self.checks = np.arange(CHECK_MS, HOLD_MS + 1, CHECK_MS) * US_PER_MS
        retry = np.arange(0, EXIT_RETRY_MS * US_PER_MS + 1, self.retry_us)
        timers = np.unique(self.checks[:, None] + retry) + execution.delay_ms * US_PER_MS
        # The sentinel bounds the exit loop even when no further event arrives.
        grid = np.unique(np.r_[decisions, (decisions[:, None] + timers).ravel(), stop + horizon])
        self.entries = np.searchsorted(grid, decisions)
        self.selection = mask
        observations, valid = books[SYMBOL].asof(grid, MAX_AGE)
        midpoint = np.where(valid, (observations["bid"] + observations["ask"]) / 2, np.nan)
        self.leader = books[BN_SYMBOL]
        empty = np.empty((len(grid), 0))
        tape = Session(day, SYMBOL, grid, stop, Features(empty, empty, midpoint, observations),
                       Book.executed(books[SYMBOL].rows))
        super().__init__(tape, execution, states, prints)

    def scheduled(self, times):
        grid = self.session.grid
        indexes = np.searchsorted(grid, times)
        if np.any(indexes == len(grid)) or np.any(grid[indexes] != times):
            raise ValueError("missing paper exit timer")
        return indexes

    def exit_send_index(self, index, side):
        fill_time = self.arrival[index]
        # Check only midpoint moves visible by each timer. Missing endpoints
        # cannot establish a reversal. The deadline never extends past 30 s.
        initial = visible_mid(self.leader, np.array([fill_time]))[0]
        for offset in self.checks[:-1] if self.adaptive else self.checks[:1]:
            current = visible_mid(self.leader, np.array([fill_time + offset]))[0]
            if side * (current - initial) < 0:
                return self.scheduled(fill_time + offset)
        return self.scheduled(fill_time + self.checks[-1])

    def exit_attempts(self, first_exit):
        retry = np.arange(0, self.exit_retry_ms * US_PER_MS + 1, self.retry_us)
        return self.scheduled(self.session.grid[first_exit] + retry)

    def policy(self, candidates, *, guarded=True, adaptive=False, confirmation=None):
        sim = copy(self)
        sim.adaptive = adaptive
        direction = np.zeros(len(self.session.grid), dtype=np.int8)
        allowed = candidates.liquid.copy() if guarded else np.ones(len(candidates.times), dtype=bool)
        if confirmation is not None:
            allowed &= confirms(confirmation, candidates.times, candidates.direction)
        direction[self.entries] = np.where(allowed, candidates.direction, 0)[self.selection]
        return sim, direction


def polling_signals(day, rows, reference, execution, warmup, start, stop):
    """Extract the original five phases once for comparison on the same sparse clock."""
    chosen, events, usable = [], 0, 0
    for offset in range(0, GRID_MS, CADENCE_MS):
        session = cryptohft_session(day, rows, window=(warmup + offset * US_PER_MS, stop))
        forecast = reference.predict(session.features.cross)
        direction = sides(session, forecast, 0, fee_bps=execution.fee_bps, slippage_bps=execution.slippage_bps)
        inside = (session.grid >= start) & (session.grid < stop)
        events += int(inside.sum())
        usable += int((inside & np.isfinite(forecast)).sum())
        take = inside & (direction != 0)
        chosen.append((session.grid[take], direction[take], forecast[take]))
    times, direction, forecast = (np.concatenate(parts) for parts in zip(*chosen))
    order = np.argsort(times)
    liquid = liquidity_mask(rows, times, direction, notional_usd=execution.notional_usd)
    return Signals(times[order], direction[order], forecast[order], liquid[order], events, usable)
