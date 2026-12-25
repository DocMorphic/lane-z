"""Synthetic V9 labels, time-separated fitting and strict gross-return gates."""

import unittest
from dataclasses import replace

import numpy as np

from lane_z.tsla_v5_data import EARLY
from lane_z.tsla_v9_model import COST_BPS, DELAYS, TIMERS, Labels, errors, gates, labels, predict, train
from lane_z.tsla_v9_signal import FEATURES, Bursts
from test_replay import START
from test_tsla_depth import depth
from test_tsla_events import FIRST, candidates
from test_tsla_v9_exit import simulator


def state(offset, bid, ask, lots=500):
    return depth(FIRST - START + offset, [(bid, lots)], [(ask, lots)])


class LabelTests(unittest.TestCase):
    def test_long_short_and_both_delays_use_entry_vwap_and_opposite_exit_touch(self):
        # The second speed fills only seven lots. Both target prices are
        # indicative even if the exit limit or requested size would not clear.
        offsets = [0, 315_000, 650_000, 5_600_000, 6_200_000, 30_600_000, 31_200_000]
        fast = depth(FIRST - START + 315_000, [(249.99, 100), (249.97, 500)],
                     [(250.02, 100), (250.04, 500)])
        extra = [fast, state(650_000, 249.96, 250.05, 7),
                 state(5_600_000, 251., 251.02, 1), state(6_200_000, 248., 248.03, 1),
                 state(30_600_000, 253., 253.05), state(31_200_000, 246., 246.08)]
        for side, delay, entry, touches in (
            (1, 250, (100 * 250.02 + 299 * 250.04) / 399, [251., 253.]),
            (-1, 250, (100 * 249.99 + 300 * 249.97) / 400, [251.02, 253.05]),
            (1, 500, 250.05, [248., 246.]),
            (-1, 500, 249.96, [248.03, 246.08]),
        ):
            tape = replace(candidates([0]), direction=np.array([side], dtype=np.int8))
            sim = simulator(tape, outbound_ms=delay, offsets=offsets, extra=extra)
            outcome = labels(sim, tape)
            self.assertEqual(outcome.filled.tolist(), [1])
            expected = 10_000 * side * (np.array(touches) / entry - 1)
            np.testing.assert_allclose(outcome.returns[:, 0], expected, atol=1e-10)

    def test_excluded_unknown_missed_and_missing_timer_are_distinct(self):
        tape = candidates([0, 1_000_000, 2_000_000, 20_300_000])
        # Only the first order fills. Its five-second block is missing, but
        # its thirty-second price is known. The last signal lacks headroom.
        sim = simulator(tape, offsets=[0, 250_000, 2_250_000, 30_500_000],
                        extra=[state(2_250_000, 251., 251.01)])
        outcome = labels(sim, tape)
        np.testing.assert_array_equal(outcome.eligible, [True, True, True, False])
        np.testing.assert_array_equal(outcome.filled, [1, np.nan, 0, np.nan])
        self.assertTrue(np.isnan(outcome.returns[0]).all())
        self.assertTrue(np.isnan(outcome.returns[1, 1:]).all())
        self.assertAlmostEqual(outcome.returns[1, 0], 10_000 * (250. / 250.01 - 1))
        self.assertEqual(outcome.coverage(), {"eligible": 3, "unknown_arrivals": 1, "fills": 1,
                                             "known_prices": {"5": 0, "30": 1}})

    def test_later_market_prices_change_labels_only_after_their_arrival_block(self):
        tape = candidates([0])
        base = labels(simulator(tape), tape)
        late = [state(5_500_001, 246., 246.02), state(30_500_000, 252., 252.02)]
        changed = labels(simulator(tape, extra=late), tape)
        np.testing.assert_array_equal(changed.filled, base.filled)
        np.testing.assert_array_equal(changed.returns[0], base.returns[0])
        self.assertGreater(changed.returns[1, 0], base.returns[1, 0])

    def test_empty_batch_and_disallowed_scenario_grids(self):
        tape = candidates([])
        self.assertEqual(labels(simulator(tape), tape).returns.shape, (2, 0))
        tape = candidates([0])
        for options in ({"skip_blocks": 1}, {"recovery": False}, {"exit_rule": "v1"}):
            with self.assertRaises(ValueError):
                labels(simulator(tape, **options), tape)


def examples():
    # The final two rows are a known miss and an unknown arrival. Their
    # extreme feature values must not contribute even to standardization.
    examples_by_day = {}
    n = len(FEATURES) + 1
    for day in EARLY:
        matrix = np.zeros((n + 2, len(FEATURES)))
        matrix[:n, 0] = np.arange(n) - (n - 1) / 2
        matrix[n:, :] = 1e9
        outcomes = {}
        for delay in DELAYS:
            targets = np.full((2, n + 2), np.nan)
            for i, seconds in enumerate(TIMERS):
                targets[i, :n] = delay / 100 + seconds + 2 * matrix[:n, 0]
            outcomes[delay] = Labels(np.ones(n + 2, dtype=bool), np.r_[np.ones(n), 0, np.nan], targets)
        examples_by_day[day] = matrix, outcomes
    return examples_by_day


class ForecastTests(unittest.TestCase):
    def test_four_distinct_models_train_only_on_known_entries_and_score_rows_independently(self):
        model = train(examples())
        query = np.zeros((2, len(FEATURES)))
        query[:, 0] = [1., -1.]
        for delay in DELAYS:
            estimates = predict(model, "2026-09-01", delay, query)
            self.assertEqual(estimates.shape, (2, 2))
            for i, seconds in enumerate(TIMERS):
                spec = model["models"][str(delay)][str(seconds)]
                self.assertEqual(spec["examples"], len(EARLY) * (len(FEATURES) + 1))
                np.testing.assert_array_equal(spec["center"], np.zeros(len(FEATURES)))
                expected = delay / 100 + seconds + 2 * query[:, 0] / 1.1
                np.testing.assert_allclose(estimates[i], expected)
            before = predict(model, "2026-09-01", delay, query[:1])
            np.testing.assert_allclose(before[:, 0], estimates[:, 0])

    def test_reject_contaminated_dates_changed_predictors_and_insufficient_examples(self):
        source = examples()
        model = train(source)
        matrix = source[EARLY[0]][0]
        for data in (dict(reversed(source.items())), {**source, "2026-09-01": source[EARLY[0]]}):
            with self.assertRaises(ValueError):
                train(data)
        for settings, day, delay, x in (
            (model, EARLY[-1], 500, matrix), (model, EARLY[0], 250, matrix),
            (model, "2026-09-01", 100, matrix), (model, "2026-09-01", 250, matrix[:, :-1]),
            ({**model, "features": list(reversed(FEATURES))}, "2026-09-01", 250, matrix),
            ({**model, "l2": 1.}, "2026-09-01", 250, matrix),
            (model, "2026-09-01", 500, np.full_like(matrix, np.nan)),
        ):
            with self.assertRaises(ValueError):
                predict(settings, day, delay, x)
        source[EARLY[1]][1][250].returns[1, 0] = np.nan
        with self.assertRaises(ValueError):
            train(source)

    def test_finite_price_on_miss_unknown_or_ineligible_arrival_is_rejected(self):
        for i in (-2, -1, 0):
            source = examples()
            outcomes = source[EARLY[0]][1][500]
            if i == 0:
                outcomes.eligible[i] = False
            outcomes.returns[1, i] = 100.
            with self.assertRaisesRegex(ValueError, "only eligible fills"):
                train(source)

    def test_forecast_diagnostics_only_compare_known_prices_at_each_horizon(self):
        source = examples()
        # The standardized outlier clips to eight standard deviations, so
        # the fitted intercept no longer equals the training target mean.
        source[EARLY[0]][0][0, 0] = 1e6
        model = train(source)
        fit = model["models"]["500"]["5"]
        self.assertAlmostEqual(fit["training_mean_bps"], 10.)
        self.assertNotAlmostEqual(fit["intercept"], fit["training_mean_bps"])
        actual = np.array([[5., 8., np.nan], [np.nan, np.nan, np.nan]])
        observed = Labels(np.ones(3, dtype=bool), np.array([1., 1., 0.]), actual)
        estimates = np.array([[7., 9., 999.], [7., 9., 999.]])
        result = errors(model, 500, observed, estimates)
        self.assertNotIn("30", result)
        self.assertEqual(result["known_prices"], {"5": 2, "30": 0})
        self.assertEqual(result["5"]["mean_predicted_bps"], 8.)
        self.assertAlmostEqual(result["5"]["rmse_bps"], np.sqrt(2.5))
        self.assertAlmostEqual(result["5"]["training_mean_rmse_bps"], np.sqrt(14.5))

    def test_early_liquid_and_strict_thresholds_are_independent(self):
        self.assertAlmostEqual(COST_BPS, 2.8)
        tape = replace(candidates(range(5)), liquid=np.array([True, True, False, True, True]))
        bursts = Bursts(tape, np.zeros((5, len(FEATURES))), np.array([True, False, True, True, True]))
        estimates = np.array([[1., 1., 1., 0., 1.], [3., 3., 3., 3., COST_BPS]])
        allowed = gates(bursts, estimates)
        for name, ids in (("burst", [0, 1, 2, 3, 4]), ("early", [0, 2, 3, 4]),
                          ("early_liquid", [0, 3, 4]), ("without_early", [0, 1]), ("v9", [0])):
            self.assertEqual(np.flatnonzero(allowed[name]).tolist(), ids)
        for bad in (estimates[:, :-1], estimates.T, np.full_like(estimates, np.nan)):
            with self.assertRaises(ValueError):
                gates(bursts, bad)


if __name__ == "__main__":
    unittest.main()
