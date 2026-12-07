"""Stage 1: extract development data and explore the training period."""

import json

from dotenv import load_dotenv
import matplotlib
import pandas as pd
from sqlalchemy import text
from statsmodels.graphics.tsaplots import plot_acf
from statsmodels.tsa.seasonal import STL
from statsmodels.tsa.stattools import adfuller

from common import (
    DATA,
    OUTPUT,
    PREDICTORS,
    RAW_DATA,
    ROOT,
    TARGET_ID,
    TEST_DATES,
    TRAIN_DATES,
    WARMUP_DATES,
    require_complete,
)
from db import get_engine

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def load_observations():
    load_dotenv(ROOT / ".env")
    start = TRAIN_DATES[0]
    query = text("""
        SELECT series_id, year, period, value
        FROM national_results
        WHERE period ~ '^M(0[1-9]|1[0-2])$'
          AND (
            year BETWEEN :train_start AND :train_end
            OR (year BETWEEN :test_start AND :test_end AND series_id = ANY(:development_ids))
            OR (year = :warmup_year AND period >= :warmup_period AND series_id = ANY(:predictor_ids))
          )
        ORDER BY series_id, year, period
    """)
    engine = get_engine().execution_options(
        isolation_level="REPEATABLE READ", postgresql_readonly=True
    )
    try:
        with engine.connect() as connection:
            observations = pd.read_sql_query(
                query,
                connection,
                params={
                    "train_start": start.year,
                    "train_end": TRAIN_DATES[-1].year,
                    "test_start": TEST_DATES[0].year,
                    "test_end": TEST_DATES[-1].year,
                    "development_ids": [TARGET_ID, *PREDICTORS],
                    "warmup_year": WARMUP_DATES[0].year,
                    "warmup_period": WARMUP_DATES[0].strftime("M%m"),
                    "predictor_ids": list(PREDICTORS),
                },
            )
    finally:
        engine.dispose()
    observations["month"] = pd.to_datetime(
        observations.pop("year").astype(str) + observations.pop("period").str[1:],
        format="%Y%m",
    )
    if observations.duplicated(["series_id", "month"]).any():
        raise ValueError("Duplicate series/month observations in national_results.")
    return observations[["series_id", "month", "value"]]


def plot_training(target, changes, folder):
    figure, axes = plt.subplots(2, 2, figsize=(13, 8), layout="constrained")
    axes[0, 0].plot(target, color="#22577a")
    axes[0, 0].set(title="Monthly unemployment rate", ylabel="Percent")
    axes[0, 1].plot(changes, color="#315f59", linewidth=0.8)
    axes[0, 1].axhline(0, color="0.6", linewidth=0.8)
    axes[0, 1].set(title="Month-to-month change", ylabel="Percentage points")
    plot_acf(target, lags=36, ax=axes[1, 0], title="Autocorrelation of the rate")
    plot_acf(
        changes, lags=36, ax=axes[1, 1], title="Autocorrelation of monthly changes"
    )
    for axis in axes[1]:
        axis.set_xlabel("Lag in months")
    figure.suptitle(f"Training data | {TARGET_ID} | 1960–2000")
    figure.savefig(folder / "training_unemployment.png", dpi=150)
    plt.close(figure)


def plot_coverage(training, folder):
    series_ids = [TARGET_ID, *PREDICTORS]
    labels = ["Unemployment rate"] + [
        name.replace("_", " ").capitalize() for name, _ in PREDICTORS.values()
    ]
    figure, axis = plt.subplots(figsize=(11, 3.8), layout="constrained")
    for y, series_id in enumerate(series_ids):
        available = training.index[training[series_id].notna()]
        axis.scatter(available, [y] * len(available), marker="|", s=45, color="#22577a")
    axis.set_yticks(range(len(labels)), labels)
    axis.set_xlim(
        TRAIN_DATES[0] - pd.Timedelta(days=21), TRAIN_DATES[-1] + pd.Timedelta(days=21)
    )
    axis.invert_yaxis()
    axis.set(
        title="Availability of target and candidate predictors in training",
        xlabel="Month",
    )
    axis.grid(axis="x", alpha=0.3)
    figure.savefig(folder / "candidate_coverage.png", dpi=150)
    plt.close(figure)


def main():
    folder = OUTPUT / "eda"
    folder.mkdir(parents=True, exist_ok=True)
    DATA.mkdir(parents=True, exist_ok=True)
    observations = load_observations()
    training = observations.pivot(
        index="month", columns="series_id", values="value"
    ).reindex(TRAIN_DATES)
    target = training[TARGET_ID]
    require_complete(target.to_frame())
    changes = target.diff().dropna()
    decomposition = STL(target, period=12, robust=True).fit()
    acf = changes.autocorr(lag=12)
    coverage = pd.DataFrame(
        {
            "series_id": training.columns,
            "first_present": [
                training[column].first_valid_index() for column in training
            ],
            "last_present": [
                training[column].last_valid_index() for column in training
            ],
            "months_present": training.count().to_numpy(),
            "months_missing": training.isna().sum().to_numpy(),
        }
    ).sort_values(["months_missing", "series_id"])
    coverage.to_csv(folder / "training_coverage.csv", index=False)
    diagnostics = {
        "source": "PostgreSQL national_results",
        "training_months": len(target),
        "monthly_coded_series_in_training": int((training.count() > 0).sum()),
        "complete_monthly_series_in_training": int(
            (training.count() == len(target)).sum()
        ),
        "target_min_pct": float(target.min()),
        "target_min_month": target.idxmin().strftime("%Y-%m"),
        "target_max_pct": float(target.max()),
        "target_max_month": target.idxmax().strftime("%Y-%m"),
        "target_mean_pct": float(target.mean()),
        "level_lag_1_autocorrelation": float(target.autocorr(lag=1)),
        "change_lag_12_autocorrelation": float(acf),
        "adf_level_p_value": float(
            adfuller(target, autolag="AIC", result_object=True).pvalue
        ),
        "adf_change_p_value": float(
            adfuller(changes, autolag="AIC", result_object=True).pvalue
        ),
        "stl_seasonal_strength": max(
            0.0,
            float(
                1
                - decomposition.resid.var()
                / (decomposition.seasonal + decomposition.resid).var()
            ),
        ),
    }
    (folder / "diagnostics.json").write_text(
        json.dumps(diagnostics, indent=2) + "\n", encoding="utf-8"
    )
    plot_training(target, changes, folder)
    plot_coverage(training.reindex(columns=[TARGET_ID, *PREDICTORS]), folder)
    observations.to_csv(RAW_DATA, index=False)
    print(json.dumps(diagnostics, indent=2))
    print(coverage.set_index("series_id").reindex([TARGET_ID, *PREDICTORS]).to_string())


if __name__ == "__main__":
    main()
