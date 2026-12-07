"""Fit the selected unemployment ARIMAX on the full development period."""

from argparse import ArgumentParser
from pathlib import Path

from dotenv import load_dotenv
import pandas as pd
from sqlalchemy import text

from common import (
    FEATURE_LAG,
    PREDICTORS,
    ROOT,
    TARGET_ID,
    TRAIN_DATES,
    WARMUP_DATES,
    require_complete,
)
from db import get_engine
from features import build_features
from modeling import MODEL_FILE, ModelSpec, fit_model, save_model

PAYROLL_ID = "CES3000000001"
PAYROLL_COLUMN, _ = PREDICTORS[PAYROLL_ID]
SELECTED_MODEL = ModelSpec(
    name=f"ARIMAX(1, 1, 0) [{PAYROLL_COLUMN}]",
    family="ARIMAX",
    order=(1, 1, 0),
    exog=(PAYROLL_COLUMN,),
)


def load_training_observations():
    load_dotenv(ROOT / ".env")
    first_target, last_target = TRAIN_DATES[0], TRAIN_DATES[-1]
    first_payroll = WARMUP_DATES[0]
    last_payroll = last_target - pd.offsets.MonthBegin(FEATURE_LAG)
    query = text("""
        SELECT series_id, year, period, value
        FROM national_results
        WHERE period ~ '^M(0[1-9]|1[0-2])$'
          AND (
            (series_id = :target_id AND (year, period) BETWEEN
                (:first_target_year, :first_target_period) AND (:last_target_year, :last_target_period))
            OR
            (series_id = :payroll_id AND (year, period) BETWEEN
                (:first_payroll_year, :first_payroll_period) AND (:last_payroll_year, :last_payroll_period))
          )
    """)
    params = {"target_id": TARGET_ID, "payroll_id": PAYROLL_ID}
    for bound, month in (
        ("first_target", first_target),
        ("last_target", last_target),
        ("first_payroll", first_payroll),
        ("last_payroll", last_payroll),
    ):
        params[f"{bound}_year"] = month.year
        params[f"{bound}_period"] = month.strftime("M%m")

    engine = get_engine().execution_options(postgresql_readonly=True)
    try:
        with engine.connect() as connection:
            observations = pd.read_sql_query(query, connection, params=params)
    finally:
        engine.dispose()
    observations["month"] = pd.to_datetime(
        observations.pop("year").astype(str) + observations.pop("period").str[1:],
        format="%Y%m",
    )
    if observations.duplicated(["series_id", "month"]).any():
        raise ValueError("Duplicate series/month observations in national_results.")
    return observations


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        required=True,
        type=Path,
        help="Directory for unemployment.joblib",
    )
    args = parser.parse_args()

    train, _, _ = build_features(load_training_observations())
    if PAYROLL_COLUMN not in train:
        raise ValueError(
            "Missing or invalid manufacturing payroll observations in the training lag window."
        )
    require_complete(train)

    fit = fit_model(train, SELECTED_MODEL)
    output_path = args.output_dir / MODEL_FILE.name
    save_model(train, SELECTED_MODEL, fit, output_path=output_path)
    print(f"Saved {SELECTED_MODEL.name} fitted on {fit.nobs} months to {output_path}")


if __name__ == "__main__":
    main()
