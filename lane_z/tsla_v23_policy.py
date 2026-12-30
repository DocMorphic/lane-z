"""Filter proposed V20 entries using forecasts available at submission."""

import numpy as np

from .data import US_PER_HOUR
from .tsla_v15_schedule import SECOND
from .tsla_v16_replay import RESERVE
from .tsla_v21_policy import Entry, NAMES as SHORT, THIN, accept as random_accept
from .tsla_v23_labels import HORIZONS
from .tsla_v23_model import Predictor


MAIN, LOCAL = "liquidity_500", "short_inputs_500"
NAMES = (*SHORT, *(f"{role}_{col}_{h}s" for role in ("own", "other") for h in HORIZONS
                   for col in ("favorable_bp", "log_size_ratio")))


def projections(grid, stop, moves):
    """Align both sides for an intended buy or sell. Use the calendar, never future validity."""
    if moves.shape != (len(grid), 2, len(HORIZONS), 2) or not np.isfinite(moves).all():
        raise ValueError("invalid liquidity forecast")
    guard = np.minimum(stop, (grid // US_PER_HOUR + 1) * US_PER_HOUR) - RESERVE
    eligible = grid + (max(HORIZONS) + 1) * SECOND < guard
    # Positive price moves favor buying, negative moves favor selling. Size keeps its sign.
    aligned = np.stack((moves[eligible], moves[eligible, ::-1]), axis=1)
    aligned[:, 1, :, :, 0] *= -1
    return dict(zip(grid[eligible].tolist(), aligned.reshape(len(aligned), 2, len(NAMES)-len(SHORT)), strict=True))


def accept(prediction, cutoff):
    """The joint win rate alone may favor frequent fills that lose too much when wrong."""
    opened, win, net = prediction
    return opened * net > 0 and opened * win >= cutoff


class Filter(Entry):
    """A shadow run never changes V20, even when there is no time for a forecast."""

    def __init__(self, base, grid, matrix, recent, projected, fitted=None, *, mode=None, record=True):
        super().__init__(base, grid, matrix, recent, record=record)
        if mode not in (None, MAIN, LOCAL, THIN):
            raise ValueError("unexpected proposal filter")
        self.projected, self.mode, self.spec = projected, mode, fitted
        self.out_of_window = 0
        if mode is not None:
            if fitted is None or tuple(fitted["features"]) != NAMES:
                raise ValueError("unexpected proposal features")
            if mode != THIN:
                self.score = Predictor(fitted["short" if mode == LOCAL else "full"])

    def consider(self, t, side, price, x):
        prediction = None
        keep = self.mode is None
        if t not in self.projected:
            self.out_of_window += 1
        else:
            if self.mode != LOCAL:
                x = (*x, *self.projected[t][0 if side == 1 else 1])
            if self.mode == THIN:
                keep = random_accept(THIN, self.spec, None, t, side)
            elif self.mode is not None:
                prediction = self.score(x)
                keep = accept(prediction, self.spec["cutoff"])
            self.attempted += 1
            self.allowed += int(keep)
        if self.proposals is not None and keep:
            self.proposals[t, side] = (price, x, prediction, keep)
        return keep
