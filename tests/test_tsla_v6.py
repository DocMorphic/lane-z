"""Chronology, block labels, forecast accounting and sequential TSLA paper orders."""

import json
import unittest
from dataclasses import replace

import numpy as np

from lane_z.tsla_depth import top_quote
from lane_z.tsla_v6 import SubmittedReplay, run_policy, session_dates
from lane_z.tsla_v6_features import FEATURES, features
from lane_z.tsla_v6_model import Examples, calibration, examples, predict, score, train
from test_tsla_blocks import replay, run
from test_tsla_depth import depth
from test_tsla_events import FIRST, START, candidates, make_book


def synthetic(day):
    x = np.zeros((22, len(FEATURES)))
    x[:, 0] = np.arange(len(x)) % 5
    filled = np.array([0., 1.] * 10 + [np.nan, 1.])
    net = np.array([0., -.025] * 10 + [np.nan, np.nan])
    return Examples(day, x, filled, net)


def pair(sim):
    return {"TSLA": make_book([top_quote(q) for q in sim.states]), "TSLAUSDT": sim.leader}


class BlockModelTests(unittest.TestCase):
    def test_fill_and_net_have_distinct_masks_and_cannot_train_on_unknowns_as_misses(self):
        rows = [synthetic("2026-04-01"), synthetic("2026-05-01")]
        gate = json.loads(json.dumps(train(rows), allow_nan=False))
        self.assertEqual((gate["arrival_labels"], gate["net_labels"]), (42, 20))
        self.assertAlmostEqual(gate["base_fill"], 11 / 21)
        self.assertAlmostEqual(gate["base_closed_usd"], -.025)
        test = synthetic("2026-09-01")
        result = score(gate, [test])
        self.assertEqual((result["known"], result["closed"], result["resolved"]), (21, 10, 20))
        p, conditional, expected = predict(gate, test.day, test.matrix)
        np.testing.assert_allclose(conditional, -.025)
        np.testing.assert_allclose(expected, -.025 * p)
        self.assertEqual(result["positive_forecasts"], 0)
        self.assertIsNone(score(gate, [Examples(test.day, test.matrix[:0], test.filled[:0],
                                               test.net[:0])])["closed_net_rmse_usd"])
        for idx in (0, -2):
            bad = rows[0].net.copy()
            bad[idx] = .01
            with self.assertRaises(ValueError):
                train([replace(rows[0], net=bad), rows[1]])

    def test_calibration_sorts_predictions_before_observing_fill_and_net(self):
        net = np.arange(1000, dtype=float) / 1000
        pred = -net
        filled = np.ones(1000)
        filled[998:] = [0, np.nan]
        net[997:] = [np.nan, 0, np.nan]
        bins = calibration(np.full(1000, .6), pred, filled, net)
        self.assertEqual(len(bins), 10)
        self.assertEqual((bins[0]["known"], bins[0]["closed"]), (99, 97))
        self.assertAlmostEqual(bins[0]["realized_net_per_close"], .948)
        self.assertAlmostEqual(bins[-1]["predicted_net_per_close"], -.0495)
        self.assertAlmostEqual(bins[-1]["realized_net_per_close"], .0495)

    def test_dates_and_schema_are_locked(self):
        a, b = synthetic("2026-04-01"), synthetic("2026-05-01")
        for rows in ([b, a], [a, a], [a]):
            with self.assertRaises(ValueError):
                train(rows)
        model = train([a, b])
        for day in (a.day, b.day):
            with self.assertRaises(ValueError):
                predict(model, day, a.matrix)
        with self.assertRaises(ValueError):
            predict({**model, "features": []}, "2026-06-01", a.matrix)
        later = ["2026-12-28", "2026-12-29"]
        self.assertEqual(session_dates("later", later), tuple(later))
        for days in ([], later[::-1], later * 2, ["2026-12-24"], ["2026-12-26"], later + ["2027-01-04"]):
            with self.assertRaises(ValueError):
                session_dates("later", days)
        with self.assertRaises(ValueError):
            session_dates("train", later)

    def test_arrival_changes_the_label_but_never_the_inputs(self):
        tape = candidates([0])
        moved = depth(FIRST - START + 561_000, [(251, 500)], [(251.01, 500)])
        def observe(blocks):
            sim = replay(tape, cls=SubmittedReplay, extra=(moved,), offsets=blocks)
            return examples(sim, pair(sim), tape)
        filled = observe([0, 550_000, 31_050_000])
        miss = observe([0, 562_000, 31_062_000])
        unknown = observe([0, 1_001_000, 31_001_000])
        unresolved = observe([0, 550_000, 32_000_000])
        for other in (miss, unknown, unresolved):
            np.testing.assert_array_equal(filled.matrix, other.matrix)
        self.assertEqual(filled.filled[0], 1)
        self.assertAlmostEqual(filled.net[0], .399 * (-.01 - .00014 * 500.01))
        self.assertEqual((miss.filled[0], miss.net[0]), (0, 0))
        self.assertTrue(np.isnan(unknown.filled[0]) and np.isnan(unknown.net[0]))
        self.assertTrue(unresolved.filled[0] and np.isnan(unresolved.net[0]))

    def test_skip_releases_next_signal_and_the_control_retains_original_ledger(self):
        tape = candidates([0, 100_000, 2_000_000])
        sim = replay(tape, cls=SubmittedReplay)
        matrix = features(pair(sim), tape.times, tape.direction)
        p = np.full(3, .25)
        conditional = np.array([0., .02, -.03])
        args = sim, tape, matrix, (p, conditional, p * conditional)
        baseline, original, obs = run_policy(*args, gated=False, save_predictions=True)
        self.assertEqual(baseline, run(replay(tape), tape))
        self.assertEqual(len(obs.filled), 1)
        self.assertEqual(original["orders"][0]["decision"], FIRST)
        filtered, saved, _ = run_policy(*args, gated=True, save_predictions=True)
        self.assertEqual(filtered.attempts, 1)
        self.assertEqual(filtered.trades[0].decision, FIRST + 100_000)
        self.assertAlmostEqual(saved["predicted_net_usd"], .005)
        self.assertEqual(len(examples(sim, pair(sim), tape).filled), 3)


if __name__ == "__main__":
    unittest.main()
