"""Write monthly unemployment predictions to PostgreSQL using the saved ARIMAX model."""

import joblib
import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import text

from common import ROOT, TARGET, TEST_DATES, require_complete
from db import get_engine
from modeling import ModelSpec, rolling_forecasts

MODEL_FILE = ROOT / "unemployment.joblib"
PRE_COVID_END = pd.Timestamp("2019-12-01")
LATER_SCORING_START = pd.Timestamp("2023-06-01")

LOCK_SCORING = text("SELECT pg_advisory_xact_lock(hashtext('national_scores'))")

OBSERVATIONS = text("""
    SELECT series_id, year, period, value
    FROM national_results
    WHERE period ~ '^M(0[1-9]|1[0-2])$'
      AND (
        (series_id = :target_id AND (year, period) >= (:target_start_year, :target_start_period))
        OR
        (series_id = :payroll_id AND (year, period) >= (:payroll_start_year, :payroll_start_period))
      )
""")

CREATE_SCORES_TABLE = text("""
    CREATE TABLE IF NOT EXISTS national_scores (
        year integer,
        period varchar(3),
        predicted_unemployment_pct double precision NOT NULL,
        PRIMARY KEY (year, period)
    )
""")

UPSERT_SCORE = text("""
    INSERT INTO national_scores (year, period, predicted_unemployment_pct)
    VALUES (:year, :period, :predicted_unemployment_pct)
    ON CONFLICT (year, period) DO UPDATE
    SET predicted_unemployment_pct = EXCLUDED.predicted_unemployment_pct
    WHERE national_scores.predicted_unemployment_pct IS DISTINCT FROM EXCLUDED.predicted_unemployment_pct
""")


def load_observations(connection, target_id, feature, first_month):
    lag = pd.offsets.MonthBegin(feature["lag_months"])
    params = {"target_id": target_id, "payroll_id": feature["series_id"]}
    for bound, month in (
        ("target_start", first_month),
        ("payroll_start", first_month - lag),
    ):
        params[f"{bound}_year"] = month.year
        params[f"{bound}_period"] = month.strftime("M%m")
    observations = pd.read_sql_query(OBSERVATIONS, connection, params=params)
    observations["month"] = pd.to_datetime(
        observations.pop("year").astype(str) + observations.pop("period").str[1:],
        format="%Y%m",
    )
    return observations


def score_observations(observations, bundle, first_month):
    target_id = bundle["target_series_id"]
    (feature,) = bundle["features"]
    lag = feature["lag_months"]
    payroll_id = feature["series_id"]
    payroll_column = feature["column"]
    monthly = observations.pivot(index="month", columns="series_id", values="value")
    monthly = monthly.reindex(columns=[target_id, payroll_id]).astype(float)

    last_month = monthly[target_id].last_valid_index()
    if last_month is None or last_month < TEST_DATES[-1]:
        raise ValueError(
            "Unemployment observations must reach the end of the test period."
        )

    forecast_month = last_month + pd.offsets.MonthBegin()
    months = pd.date_range(
        first_month - pd.offsets.MonthBegin(lag), forecast_month, freq="MS"
    )
    monthly = monthly.reindex(months)
    payroll = monthly[payroll_id].shift(lag)
    evaluation = pd.DataFrame(
        {
            TARGET: monthly[target_id],
            payroll_column: 100 * np.log(payroll.where(payroll > 0)),
        }
    ).loc[first_month:forecast_month]
    require_complete(evaluation[[payroll_column]])
    require_complete(evaluation[[TARGET]].dropna())

    # Keep gaps in the filter and leave the forecast month's unemployment unobserved.
    spec = ModelSpec(**bundle["model_spec"])
    forecasts = rolling_forecasts(bundle["model"], evaluation, spec)
    publish = (
        (forecasts.index >= TEST_DATES[0]) & (forecasts.index <= PRE_COVID_END)
    ) | (forecasts.index >= LATER_SCORING_START)
    return forecasts.loc[publish]


def write_scores(connection, forecasts):
    rows = [
        {
            "year": month.year,
            "period": month.strftime("M%m"),
            "predicted_unemployment_pct": float(rate),
        }
        for month, rate in forecasts.items()
    ]
    connection.execute(CREATE_SCORES_TABLE)
    return connection.execute(UPSERT_SCORE, rows).rowcount


def main():
    bundle = joblib.load(MODEL_FILE)
    (feature,) = bundle["features"]
    first_month = pd.Timestamp(bundle["training_end"]) + pd.offsets.MonthBegin()
    load_dotenv(ROOT / ".env")
    engine = get_engine()
    try:
        with engine.begin() as connection:
            # A concurrent run must read observations only after the previous run publishes.
            connection.execute(LOCK_SCORING)
            observations = load_observations(
                connection, bundle["target_series_id"], feature, first_month
            )
            forecasts = score_observations(observations, bundle, first_month)
            changed = write_scores(connection, forecasts)
    finally:
        engine.dispose()
    print(
        f"Scored {len(forecasts)} months through {forecasts.index[-1]:%Y-%m}. "
        f"Inserted or updated {changed} rows in national_scores."
    )


if __name__ == "__main__":
    main()
