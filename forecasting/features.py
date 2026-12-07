"""Stage 2: align monthly predictors to the forecast month and split the data."""

import json

import matplotlib
import numpy as np
import pandas as pd

from common import (
    FEATURE_LAG,
    OUTPUT,
    PREDICTORS,
    RAW_DATA,
    TARGET,
    TARGET_ID,
    TEST_DATES,
    TEST_FEATURES,
    TRAIN_DATES,
    TRAIN_FEATURES,
    WARMUP_DATES,
    require_complete,
)

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def build_features(observations):
    dates = WARMUP_DATES.append(TRAIN_DATES).append(TEST_DATES)
    monthly = observations.pivot(index="month", columns="series_id", values="value")
    monthly = monthly.reindex(index=dates, columns=[TARGET_ID, *PREDICTORS])
    featured = monthly[[TARGET_ID]].rename(columns={TARGET_ID: TARGET})
    metadata = []
    for series_id, (name, transform) in PREDICTORS.items():
        # The row at t can use a BLS reference month no later than t - 2.
        lagged = monthly[series_id].shift(FEATURE_LAG)
        values = (
            100 * np.log(lagged.where(lagged > 0)) if transform == "log" else lagged
        )
        missing = int((~np.isfinite(values.loc[TRAIN_DATES])).sum())
        details = {
            "series_id": series_id,
            "feature": name,
            "transform": "100 * natural log" if transform == "log" else "level",
            "reference_month_lag": FEATURE_LAG,
            "training_months_missing_after_transform": missing,
            "eligible": missing == 0,
        }
        metadata.append(details)
        if details["eligible"]:
            featured[name] = values
    return featured.loc[TRAIN_DATES], featured.loc[TEST_DATES], metadata


def save_training_diagnostics(train, folder):
    # An ARIMAX with d=1 differences both the response and the lagged regressors.
    changes = train.diff().dropna()
    changes.corr().to_csv(
        folder / "training_change_correlations.csv", index_label="feature"
    )
    features = train.columns.drop(TARGET)
    if features.empty:
        return
    figure, axes = plt.subplots(
        1,
        len(features),
        figsize=(4.3 * len(features), 4.1),
        sharey=True,
        squeeze=False,
        layout="constrained",
    )
    for axis, feature in zip(axes[0], features, strict=True):
        x, y = changes[feature], changes[TARGET]
        axis.scatter(x, y, s=12, color="#22577a", alpha=0.38, linewidths=0)
        axis.axhline(0, color="0.7", linewidth=0.8)
        axis.axvline(0, color="0.7", linewidth=0.8)
        label = (
            "Point change" if feature == "participation_rate" else "Log change × 100"
        )
        axis.set(
            title=f"{feature.replace('_', ' ').capitalize()} | r = {x.corr(y):.2f}",
            xlabel=f"{label} two months earlier",
        )
    axes[0, 0].set_ylabel("Unemployment change (percentage points)")
    figure.suptitle("Lagged predictor changes and unemployment change | 1960–2000")
    figure.savefig(folder / "lagged_predictors.png", dpi=150)
    plt.close(figure)


def main():
    folder = OUTPUT / "features"
    folder.mkdir(parents=True, exist_ok=True)
    observations = pd.read_csv(RAW_DATA, parse_dates=["month"])
    train, test, metadata = build_features(observations)
    require_complete(train)
    require_complete(test)
    train.to_csv(TRAIN_FEATURES, index_label="month")
    test.to_csv(TEST_FEATURES, index_label="month")
    (folder / "feature_manifest.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    save_training_diagnostics(train, folder)
    print(f"Prepared {len(train)} training months and {len(test)} test months.")
    print("Eligible features:", ", ".join(train.columns.drop(TARGET)))


if __name__ == "__main__":
    main()
