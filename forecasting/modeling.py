"""Stage 3: select on training, evaluate on test, and save the fitted winner."""

from dataclasses import asdict, dataclass
from importlib.metadata import version
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
import warnings

import joblib
import matplotlib
import numpy as np
import pandas as pd
from statsmodels.tools.sm_exceptions import ConvergenceWarning
from statsmodels.tsa.statespace.exponential_smoothing import ExponentialSmoothing
from statsmodels.tsa.statespace.sarimax import SARIMAX

from common import (
    FEATURE_LAG,
    OUTPUT,
    PREDICTORS,
    ROOT,
    TARGET,
    TARGET_ID,
    TEST_DATES,
    TEST_FEATURES,
    TRAIN_DATES,
    TRAIN_FEATURES,
    require_complete,
)

matplotlib.use("Agg")
import matplotlib.pyplot as plt

VALIDATION_YEARS = [(1986, 1990), (1991, 1995), (1996, 2000)]
MODEL_FILE = ROOT / "models" / "unemployment.joblib"
BASELINE = "Last observed rate"
PACKAGE_NAMES = ("numpy", "pandas", "scipy", "statsmodels", "joblib")


@dataclass(frozen=True)
class ModelSpec:
    name: str
    family: str
    order: tuple = (0, 0, 0)
    seasonal_order: tuple = (0, 0, 0, 0)
    exog: tuple = ()
    trend: bool = False
    damped: bool = False
    seasonal: int | None = None


def candidates(columns):
    specs = [
        ModelSpec("Simple exponential smoothing", "Exponential smoothing"),
        ModelSpec("Holt linear", "Exponential smoothing", trend=True),
        ModelSpec("Damped Holt", "Exponential smoothing", trend=True, damped=True),
        ModelSpec("Additive seasonal smoothing", "Exponential smoothing", seasonal=12),
    ]
    orders = [(0, 1, 1), (1, 1, 0), (1, 1, 1), (3, 1, 0)]
    for order in orders:
        specs.append(ModelSpec(f"ARIMA{order}", "ARIMA", order=order))
    for seasonal in [(1, 0, 0, 12), (0, 0, 1, 12), (0, 1, 1, 12)]:
        order = (1, 1, 0)
        specs.append(
            ModelSpec(f"SARIMA{order}x{seasonal}", "Seasonal ARIMA", order, seasonal)
        )
    for payroll in ["nonfarm_payroll", "manufacturing_payroll"]:
        for exog in [(payroll,), (payroll, "participation_rate")]:
            if set(exog) <= set(columns):
                for order in orders[1:]:
                    names = " + ".join(exog)
                    specs.append(
                        ModelSpec(
                            f"ARIMAX{order} [{names}]", "ARIMAX", order, exog=exog
                        )
                    )
    return specs


def exogenous(frame, spec):
    return frame.loc[:, list(spec.exog)] if spec.exog else None


def fit_model(frame, spec):
    y = frame[TARGET]
    if spec.family == "Exponential smoothing":
        model = ExponentialSmoothing(
            y,
            trend=spec.trend,
            damped_trend=spec.damped,
            seasonal=spec.seasonal,
        )
    else:
        model = SARIMAX(
            y,
            exog=exogenous(frame, spec),
            order=spec.order,
            seasonal_order=spec.seasonal_order,
        )
    # Reject unconverged fits and record their failures alongside the CV results.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)
        result = model.fit(disp=False, maxiter=200, cov_type="none")
    if not result.mle_retvals.get("converged", False):
        raise ValueError(
            f"Optimizer did not converge in {result.mle_retvals.get('iterations')} iterations."
        )
    if not np.isfinite(result.params).all():
        raise ValueError("Fit returned nonfinite parameters.")
    return result


def rolling_forecasts(fit, evaluation, spec):
    # Keep coefficients fixed. The predicted information set filters through t - 1 only.
    extended = fit.append(
        evaluation[TARGET], exog=exogenous(evaluation, spec), refit=False
    )
    forecast = extended.get_prediction(
        start=evaluation.index[0],
        end=evaluation.index[-1],
        information_set="predicted",
    ).predicted_mean
    if not forecast.index.equals(evaluation.index):
        raise ValueError("Forecast dates do not match the requested evaluation months.")
    require_complete(forecast.to_frame())
    return forecast


def naive_forecasts(train, evaluation):
    return pd.concat([train[TARGET].iloc[[-1]], evaluation[TARGET]]).shift(1).iloc[1:]


def metrics(actual, predicted):
    error = predicted - actual
    return {
        "mae_pp": float(error.abs().mean()),
        "rmse_pp": float(np.sqrt(error.pow(2).mean())),
        "bias_pp": float(error.mean()),
    }


def training_validation(train, specs):
    folds = [
        (
            f"{first}–{last}",
            train.loc[: str(first - 1)],
            train.loc[str(first) : str(last)],
        )
        for first, last in VALIDATION_YEARS
    ]
    score_rows, fold_rows = [], []
    for spec in [None, *specs]:
        name, family = (spec.name, spec.family) if spec else (BASELINE, "Baseline")
        actual, predicted = [], []
        for fold, fitting, validation in folds:
            row = {"model": name, "family": family, "fold": fold}
            try:
                if spec:
                    forecast = rolling_forecasts(
                        fit_model(fitting, spec), validation, spec
                    )
                else:
                    forecast = naive_forecasts(fitting, validation)
                actual.append(validation[TARGET])
                predicted.append(forecast)
                row.update(metrics(validation[TARGET], forecast), status="ok")
            except (ValueError, np.linalg.LinAlgError) as error:
                row.update(status=str(error))
            fold_rows.append(row)
        if len(predicted) == len(folds):
            score_rows.append(
                {
                    "model": name,
                    "family": family,
                    **metrics(
                        pd.concat(actual),
                        pd.concat(predicted),
                    ),
                }
            )
        print(f"{name}: {len(predicted)}/{len(folds)} folds completed", flush=True)
    if not score_rows:
        raise ValueError("No model completed all training validation folds.")
    ranking = pd.DataFrame(score_rows).sort_values(["mae_pp", "rmse_pp", "model"])
    return ranking, pd.DataFrame(fold_rows)


def fit_family_leaders(train, specs, ranking):
    by_name = {spec.name: spec for spec in specs}
    leaders, failures = {}, []
    for row in ranking.itertuples(index=False):
        if row.family == "Baseline" or row.family in leaders:
            continue
        spec = by_name[row.model]
        try:
            leaders[row.family] = (spec, fit_model(train, spec))
        except (ValueError, np.linalg.LinAlgError) as error:
            failures.append({"model": spec.name, "error": str(error)})
    missing = {spec.family for spec in specs} - leaders.keys()
    if missing:
        raise RuntimeError(
            f"No eligible full-training fit for {sorted(missing)}. {failures}"
        )
    return leaders, failures


def read_split(path, dates):
    frame = pd.read_csv(path, index_col="month", parse_dates=["month"])
    if not frame.index.equals(dates):
        raise ValueError(
            f"{path.name} must contain every expected month in chronological order."
        )
    frame = frame.asfreq("MS")
    require_complete(frame)
    return frame


def plot_test(predictions, selected_name, folder):
    actual = predictions[TARGET]
    forecast = predictions[selected_name]
    figure, axes = plt.subplots(
        2,
        1,
        figsize=(11, 6.5),
        sharex=True,
        height_ratios=[2, 1],
        layout="constrained",
    )
    axes[0].plot(actual, label="Observed", color="#22313b", linewidth=2.4)
    axes[0].plot(
        forecast,
        label="Selected forecast",
        color="#b34616",
        linewidth=1.3,
        linestyle="--",
    )
    axes[0].set(ylabel="Unemployment rate (%)", title=selected_name.replace("_", " "))
    axes[0].legend(frameon=False)
    axes[1].plot(
        forecast - actual, color="#b34616", linewidth=1.1, label="Selected forecast"
    )
    axes[1].plot(
        predictions[BASELINE] - actual,
        color="#22577a",
        alpha=0.7,
        linewidth=0.8,
        label="Baseline",
    )
    axes[1].axhline(0, color="0.55", linewidth=0.8)
    axes[1].set(ylabel="Forecast error (pp)", xlabel="Forecast month")
    pad = pd.Timedelta(days=14)
    axes[1].set_xlim(actual.index[0] - pad, actual.index[-1] + pad)
    axes[1].legend(frameon=False, ncols=2)
    for axis in axes:
        axis.grid(axis="y", alpha=0.25)
    figure.suptitle("Rolling one-month-ahead test forecasts | 2001–2010")
    figure.savefig(folder / "test_forecasts.png", dpi=150)
    plt.close(figure)


def save_model(
    train,
    spec,
    fit,
    validation_mae=None,
    test_forecasts=None,
    test=None,
    *,
    output_path=MODEL_FILE,
):
    payload = {
        "model": fit,
        "model_spec": asdict(spec),
        "target_series_id": TARGET_ID,
        "training_start": train.index[0].strftime("%Y-%m"),
        "training_end": train.index[-1].strftime("%Y-%m"),
        "forecast_horizon_months": 1,
        "validation_mae_pp": (
            float(validation_mae) if validation_mae is not None else None
        ),
        "features": [
            {
                "column": name,
                "series_id": series_id,
                "transform": transform,
                "lag_months": FEATURE_LAG,
            }
            for name in spec.exog
            for series_id, (feature, transform) in PREDICTORS.items()
            if name == feature
        ],
        "versions": {name: version(name) for name in PACKAGE_NAMES},
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=output_path.parent, suffix=".tmp", delete=False
    ) as file:
        temporary = Path(file.name)
    try:
        joblib.dump(payload, temporary, compress=3)
        reloaded = joblib.load(temporary)["model"]
        if reloaded.nobs != len(train):
            raise ValueError(
                "The saved fit does not contain the expected training sample."
            )
        if test is not None:
            first_month = test.iloc[:1]
            first_forecast = reloaded.forecast(
                steps=1, exog=exogenous(first_month, spec)
            )
            np.testing.assert_allclose(
                first_forecast, test_forecasts.iloc[:1], rtol=0, atol=1e-9
            )
        os.replace(temporary, output_path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    folder = OUTPUT / "modeling"
    folder.mkdir(parents=True, exist_ok=True)
    train = read_split(TRAIN_FEATURES, TRAIN_DATES)
    specs = candidates(train.columns)
    ranking, folds = training_validation(train, specs)
    ranking.to_csv(folder / "validation_ranking.csv", index=False)
    folds.to_csv(folder / "validation_folds.csv", index=False)
    leaders, failures = fit_family_leaders(train, specs, ranking)
    selected, fit = next(iter(leaders.values()))
    validation_mae = ranking.set_index("model").loc[selected.name, "mae_pp"]

    # Test values are read only after the fitted winner has been chosen.
    test = read_split(TEST_FEATURES, TEST_DATES)
    predictions = test[[TARGET]].copy()
    comparisons = [(BASELINE, "Baseline", naive_forecasts(train, test))]
    for spec, result in leaders.values():
        comparisons.append(
            (spec.name, spec.family, rolling_forecasts(result, test, spec))
        )
    score_rows = []
    for name, family, forecast in comparisons:
        predictions[name] = forecast
        score_rows.append(
            {
                "model": name,
                "family": family,
                "selected_on_training": name == selected.name,
                "validation_mae_pp": ranking.set_index("model").loc[name, "mae_pp"],
                **metrics(test[TARGET], forecast),
            }
        )
    scores = pd.DataFrame(score_rows).sort_values("mae_pp")
    scores.to_csv(folder / "test_metrics.csv", index=False)
    predictions.to_csv(folder / "test_predictions.csv", index_label="month")
    (folder / "fit_failures.json").write_text(
        json.dumps(failures, indent=2) + "\n", encoding="utf-8"
    )
    plot_test(predictions, selected.name, folder)
    save_model(train, selected, fit, validation_mae, predictions[selected.name], test)
    print(f"Selected on training validation: {selected.name}")
    print(scores.to_string(index=False))
    print(f"Saved and reloaded {MODEL_FILE}")


if __name__ == "__main__":
    main()
