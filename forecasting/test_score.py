import unittest

import joblib
import numpy as np
import pandas as pd

from common import TARGET
from score import MODEL_FILE, score_observations


class ScoringHorizonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        model_path = MODEL_FILE.parent / "models_containerized" / MODEL_FILE.name
        cls.bundle = joblib.load(model_path)
        cls.target_id = cls.bundle["target_series_id"]
        (cls.feature,) = cls.bundle["features"]
        training_end = pd.Timestamp(cls.bundle["training_end"])
        cls.first_month = training_end + pd.offsets.MonthBegin()

    def observations(self, last_actual):
        months = pd.date_range("2000-11-01", "2027-06-01", freq="MS")
        unemployment = pd.Series(5 + np.sin(np.arange(len(months)) / 12), index=months)
        first_forecast = last_actual + pd.offsets.MonthBegin()
        unemployment.loc[first_forecast:] = np.nan
        return pd.DataFrame(
            {
                self.target_id: unemployment,
                self.feature["series_id"]: 10_000 + 5 * np.arange(len(months)),
            },
            index=months,
        )

    def score(self, monthly):
        observations = monthly.rename_axis(index="month", columns="series_id").stack()
        return score_observations(
            observations.rename("value").reset_index(), self.bundle, self.first_month
        )

    def test_latest_actual_sets_horizon_even_when_payroll_runs_later(self):
        for last_actual, expected in (("2026-12", "2027-01"), ("2027-01", "2027-02")):
            with self.subTest(last_actual=last_actual):
                scores = self.score(self.observations(pd.Timestamp(last_actual)))
                self.assertEqual(scores.index[-1], pd.Timestamp(expected))
                self.assertTrue(np.isfinite(scores.iloc[-1]))
                self.assertTrue(scores.loc["2020-01":"2023-05"].empty)

    def test_next_month_matches_one_step_forecast_with_observed_lagged_payroll(self):
        last_actual = pd.Timestamp("2026-12-01")
        forecast_month = pd.Timestamp("2027-01-01")
        monthly = self.observations(last_actual)
        payroll = monthly[self.feature["series_id"]].shift(self.feature["lag_months"])
        exog = (100 * np.log(payroll)).to_frame(self.feature["column"])
        updated = self.bundle["model"].append(
            monthly.loc[self.first_month:last_actual, self.target_id].rename(TARGET),
            exog=exog.loc[self.first_month:last_actual],
            refit=False,
        )
        expected = updated.get_forecast(steps=1, exog=exog.loc[[forecast_month]])
        self.assertAlmostEqual(
            self.score(monthly).loc[forecast_month], expected.predicted_mean.iloc[0]
        )

    def test_missing_lagged_payroll_stops_publication(self):
        monthly = self.observations(pd.Timestamp("2026-12-01"))
        monthly.loc["2026-11-01", self.feature["series_id"]] = np.nan
        with self.assertRaisesRegex(
            ValueError, "Missing or invalid monthly values.*2027-01-01"
        ):
            self.score(monthly)
