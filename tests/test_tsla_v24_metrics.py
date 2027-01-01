"""Synthetic V24 paired errors and first-alert cash checks."""

import json
import unittest

from lane_z.tsla_v24_metrics import metrics


BASE = [1., 1.]


def check(episode, t, hold, exit_net, prediction, *, alert=True, mark=0., notional=10.):
    return dict(episode=episode, t=t, hold_bps=hold, exit_bps=exit_net, prediction=prediction,
                mark_bps=mark, notional_usd=notional, alert=alert)


class ExitMetricsTests(unittest.TestCase):
    def setUp(self):
        self.rows = [check("a", 30, 2., -2., [0., -3.], mark=-2.),
                     check("b", 50, -8., 1., [6., 8.], mark=2., notional=20.),
                     check("a", 20, -4., -1., [3., 2.], mark=-5.)]

    def test_equal_episode_errors_and_signed_calibration(self):
        report = metrics(self.rows, BASE)
        json.dumps(report, allow_nan=False)
        self.assertTrue(report["forecast_pass"])
        self.assertEqual((report["observations"], report["paired"], report["paired_episodes"]), (3, 3, 2))
        # a's two paired checks weigh 1/4 each. b's one check weighs 1/2.
        for key, model, base, naive in (("severity", 2.25, 27., 33.25), ("advantage", 1., 39.25, 46.75)):
            self.assertEqual(report["errors"][key], dict(model=model, constant=base, simple=naive,
                                                        beats_constant=True, beats_simple=True, improved=True))
        self.assertEqual(report["calibration"]["observed_severity_bps"], 5.)
        self.assertEqual(report["calibration"]["observed_advantage_bps"], 4.25)
        self.assertEqual(report["calibration"]["predicted_advantage_bps"], 3.75)

    def test_earliest_alert_per_episode_uses_actual_remaining_notional(self):
        report = metrics(self.rows + [check("a", 10, -5., 5., [1., 1.], alert=False)], BASE)
        self.assertEqual(report["alerts"], 3)
        first = report["first_alerts"]
        self.assertEqual((first["episodes"], first["paired"], first["better"]), (2, 2, 2))
        self.assertAlmostEqual(first["hold_usd"], -.020)
        self.assertAlmostEqual(first["exit_usd"], .001)
        self.assertAlmostEqual(first["delta_usd"], .021)
        self.assertEqual(first["predicted_advantage_bps"], 5.)
        self.assertEqual(first["observed_advantage_bps"], 6.)
        self.assertEqual(first["predicted_severity_bps"], 4.5)
        self.assertEqual(first["observed_severity_bps"], 6.)

    def test_no_later_substitute_when_earliest_alert_has_missing_exit(self):
        missing = [check("a", 10, -50., None, [10., 4.]), check("c", 30, 2., None, [1., 0.])]
        report = metrics(self.rows + missing, BASE)
        self.assertEqual(report["errors"], metrics(self.rows, BASE)["errors"])
        self.assertEqual((report["episodes"], report["paired_episodes"], report["missing"]), (3, 2, 2))
        first = report["first_alerts"]
        self.assertEqual((first["episodes"], first["paired"], first["missing"]), (3, 1, 2))
        self.assertAlmostEqual(first["delta_usd"], .018)

    def test_losing_exit_tie_and_no_credit_for_equal_errors(self):
        rows = [check("a", 1, 0., -1., [0., 0.]), check("b", 2, 1., 1., [0., 0.])]
        report = metrics(rows, BASE)
        first = report["first_alerts"]
        self.assertEqual((first["better"], first["worse"], first["tied"]), (0, 1, 1))
        self.assertFalse(report["errors"]["advantage"]["beats_simple"])
        self.assertFalse(report["forecast_pass"])

    def test_empty_missing_and_no_alerts(self):
        for rows in ([], [check("a", 1, -2., None, [0., 1.])]):
            report = metrics(rows, BASE)
            json.dumps(report, allow_nan=False)
            self.assertIsNone(report["errors"]["severity"]["model"])
            self.assertFalse(report["forecast_pass"])
            self.assertIsNone(report["first_alerts"]["delta_usd"])
        result = metrics([check("a", 1, -2., 0., [0., 1.], alert=False)], BASE)
        self.assertEqual(result["first_alerts"]["episodes"], 0)
        self.assertIsNone(result["first_alerts"]["hold_bps"])
        self.assertEqual(result["calibration"]["hold_bps"], -2.)

    def test_bad_rows(self):
        for bad in (dict(exit_bps=float("nan")), dict(hold_bps=float("inf")), dict(episode=""),
                    dict(notional_usd=0.), dict(prediction=[-1., 0.]), dict(alert="yes")):
            with self.assertRaises(ValueError):
                metrics([{**self.rows[0], **bad}], BASE)


if __name__ == "__main__":
    unittest.main()
