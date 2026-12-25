import json
import unittest
from dataclasses import replace

import numpy as np

from lane_z.replay import ReplayResult
from lane_z.tsla_depth import top_quote
from lane_z.tsla_gate import AttemptReplay, Sample, evaluate, fit_gate, forecasts, predictors, sample
from lane_z.tsla_v4 import EXEC, summary
from test_replay import START, STEP, quote
from test_tsla_depth import depth
from test_tsla_events import FIRST, candidates, make_book


def training():
    x = np.arange(18).reshape(6, 3).astype(float)
    filled = np.array([0, 0, 1, 0, 1, 1], dtype=float)
    pnl = np.array([0, 0, -0.02, 0, 0.01, 0.07])
    return [Sample(day, x, filled, pnl) for day in ("2026-11-30", "2026-12-01")]


class GateTests(unittest.TestCase):
    def test_feature_clock_and_no_future_update(self):
        target = make_book([quote(FIRST - 501_000, FIRST)])
        bn = [quote(FIRST - 135_000, FIRST - 10), quote(FIRST - 20_000, FIRST + 1)]
        rows = {"TSLA": target, "TSLAUSDT": make_book(bn)}
        matrix = predictors(rows, candidates([0]), EXEC)
        self.assertEqual(matrix[0, 1:].tolist(), [501, 135])
        rows["TSLAUSDT"] = make_book(bn[:1])
        np.testing.assert_array_equal(matrix, predictors(rows, candidates([0]), EXEC))

    def test_record_only_submitted_attempts(self):
        tape = candidates([0, 50_000, 1_000_000])
        states = [depth(int(t - START), [(250, 500)], [(250.01, 500)])
                  for t in FIRST + np.arange(240) * STEP]
        book = make_book([top_quote(state) for state in states])
        books = {"TSLA": book, "TSLAUSDT": book}
        sim = AttemptReplay("2026-12-03", books, tape, FIRST + 15_000_000, None, EXEC, states, ())
        sim, direction = sim.policy(tape, guarded=False)
        result, submitted = sim.trace(direction)
        self.assertEqual(submitted, [(FIRST, True)])
        self.assertEqual(result, sim.run(direction))
        observations = sample("2026-12-03", tape.times, predictors(books, tape, EXEC), submitted, result)
        self.assertAlmostEqual(observations.net[0], result.trades[0].net_usd)

    def test_missing_arrival_or_exit_blocks_fit(self):
        times = np.arange(3)
        seen = [(0, None), (1, True), (2, False)]
        bad = sample("2026-12-02", times, np.ones((3, 3)), seen, ReplayResult([], attempts=3))
        np.testing.assert_equal(bad.filled, [np.nan, 1, 0])
        np.testing.assert_equal(bad.net, [np.nan, np.nan, 0])
        with self.assertRaisesRegex(ValueError, "complete"):
            fit_gate(training() + [bad])
        self.assertNotIn("net_usd", summary([ReplayResult([], unknown_entries=1)]))

    def test_frozen_threshold_and_separate_forecast_scores(self):
        past = training()
        spec = json.loads(json.dumps(fit_gate(past), allow_nan=False))
        self.assertAlmostEqual(spec["minimum_expected_usd"], 0.01)
        future = replace(past[0], day="2026-12-02")
        p, conditional, expected, passed = forecasts(spec, future.day, future.x)
        np.testing.assert_allclose(expected, p * conditional)
        np.testing.assert_equal(passed, expected > spec["minimum_expected_usd"])
        self.assertTrue(passed.any() and not passed.all())
        score = evaluate(spec, [future])
        self.assertEqual(score["closed"], 3)
        self.assertAlmostEqual(score["constant_fill_brier"], 0.25)
        self.assertAlmostEqual(score["expected_net_rmse"], np.sqrt(np.mean((expected - future.net) ** 2)))
        self.assertIsNone(evaluate(spec, [replace(future, filled=np.zeros(6))])["net_if_closed_rmse"])
        for day in ("2026-11-29", past[-1].day):
            with self.assertRaisesRegex(ValueError, "frozen"):
                forecasts(spec, day, future.x)
        with self.assertRaisesRegex(ValueError, "increasing"):
            fit_gate(past[::-1])


if __name__ == "__main__":
    unittest.main()
