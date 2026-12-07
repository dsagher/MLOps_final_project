# Monthly unemployment forecasting

The target is the U.S. seasonally adjusted unemployment rate (`LNS14000000`), in percent. The source is the project's PostgreSQL `national_results` table.

- **Training** covers January 1960 through December 2000 (492 months).
- **Test** covers January 2001 through December 2010 (120 months).
- **Reserved for scoring** are 2011–2019 and June 2023–December 2026. The development data extraction ends in December 2010. November and December 1959 are read for predictor lag history only. See [Batch scoring](#batch-scoring) to run inference.

## Run from the project root

Put the PostgreSQL settings in `forecasting/.env` (copy `forecasting/.env.example`) and use the project's virtual environment. The package is self-contained: its dependencies, including the DB driver, SQLAlchemy, and python-dotenv, are all in `forecasting/requirements.txt`.

```powershell
& .\venv\Scripts\python.exe -m pip install -r forecasting/requirements.txt
& .\venv\Scripts\python.exe -m forecasting.eda
& .\venv\Scripts\python.exe -m forecasting.features
& .\venv\Scripts\python.exe -m forecasting.modeling
```

Run each stage after the previous one succeeds. EDA performs a read-only database query. The feature and modeling stages use the CSVs in `outputs/data/` locally and can rerun without a database connection.

## 1. Exploratory data analysis

The training rate ranged from **3.4% to 10.8%** and averaged **5.96%**. Its lag-one autocorrelation was **0.993**. The augmented Dickey–Fuller p-value was **0.216** for the level and below **0.001** after first differencing, which supports trying integrated models. The STL seasonal-strength estimate was **0.00**, suggesting little stable annual seasonality in the seasonally adjusted target. Seasonal ARIMA and seasonal smoothing were still included in the comparison.

There were 134 series with at least one nonmissing monthly-coded observation in training, and 47 had a value for all 492 months. The hours series had zero months of coverage, and job openings had one month. Both were removed from the predictor set.

[Feature coverage and selection report](feature_coverage_report.md)

[Target plots](outputs/eda/training_unemployment.png) · [Predictor coverage plot](outputs/eda/candidate_coverage.png) · [Coverage by series](outputs/eda/training_coverage.csv) · [Diagnostics](outputs/eda/diagnostics.json)

## 2. Feature engineering and transformation

Every ARIMAX predictor for month `t` uses data from reference month `t−2`. Payroll levels use `100 × ln(value)`, and the civilian labor force participation rate stays in percent. With `d=1`, the ARIMAX specification differences the regression residual. This lets the model relate month-to-month changes in unemployment to changes in the lagged predictors. The target stays in percent for forecasting and evaluation.

In training, the correlation of unemployment changes with lagged payroll changes was **−0.32** for manufacturing and **−0.31** for total nonfarm employment. The payroll changes were correlated with each other (**0.82**), so each payroll series was tested separately, with and without participation. Lagged participation changes had a marginal correlation of **−0.01** with unemployment changes.

[Lagged predictor plots](outputs/features/lagged_predictors.png) · [Feature manifest](outputs/features/feature_manifest.json) · [Training correlations](outputs/features/training_change_correlations.csv)

## 3. Model selection and test

The comparison uses rolling one-month-ahead forecasts. Three expanding-window validation folds within training cover 1986–1990, 1991–1995, and 1996–2000. Each fold fits parameters on the preceding months. During validation and test, each forecast uses the prior observed unemployment rate through the model's updated state, while model parameters stay fixed. Mean absolute error (MAE) ranks the models, with root mean squared error (RMSE) as the tiebreaker. The validation leader in each fitted family was refit through December 2000 and evaluated on the test years.

**ARIMAX(1,1,0) with lagged manufacturing employment (`CES3000000001`)** won the training comparison with a validation MAE of **0.10484 percentage points**, close to the **0.10500** persistence baseline. It also led on test, with **0.1220 pp MAE** and **0.1543 pp RMSE**. Its test MAE improved by about **6.1%** and its RMSE by about **13.9%** versus carrying forward the last observed rate. The test plot shows several underpredictions during the sharp rise in 2008–2009.

- Last observed rate baseline had **0.1300 pp MAE** and **0.1794 pp RMSE**.
- Simple exponential smoothing had **0.1300 pp MAE** and **0.1794 pp RMSE**.
- ARIMA(0,1,1) had **0.1300 pp MAE** and **0.1773 pp RMSE**.
- SARIMA(1,1,0) × (0,1,1)₁₂ had **0.1318 pp MAE** and **0.1773 pp RMSE**.

These errors describe forecasts made one month at a time on the historical values stored in PostgreSQL. BLS revises seasonally adjusted payroll and unemployment data, so results using first-release values could differ. [BLS payroll revisions](https://www.bls.gov/web/empsit/cesfaq.htm) · [BLS household survey seasonal adjustment](https://www.bls.gov/cps/seasonal-adjustment-methodology.htm)

[Test forecast plot](outputs/modeling/test_forecasts.png) · [Test metrics](outputs/modeling/test_metrics.csv) · [Monthly forecasts](outputs/modeling/test_predictions.csv) · [Validation ranking](outputs/modeling/validation_ranking.csv) · [Validation by fold](outputs/modeling/validation_folds.csv)

## Saved model

[`models/unemployment.joblib`](models/unemployment.joblib) contains the fitted statsmodels result, training dates, target ID, ordered predictor metadata, and dependency versions. It is fitted through December 2000. Using the prepared first test row as an example:

```python
import joblib
import pandas as pd

bundle = joblib.load("forecasting/models/unemployment.joblib")
columns = [feature["column"] for feature in bundle["features"]]
rows = pd.read_csv("forecasting/outputs/data/test_features.csv", parse_dates=["month"])
january = rows.set_index("month").iloc[:1]
forecast = bundle["model"].forecast(steps=1, exog=january[columns])
print(forecast)
```

For a subsequent month, update the result state with `result.extend(observed, exog=the_previous_forecast_row)` after receiving that month's target. The `exog` row passed to `extend` corresponds to the same month as `observed`. A replay from the reloaded model reproduced all 120 saved forecasts, and changing a test observation affected subsequent predictions while leaving its own prediction unchanged.

## Batch scoring

Scoring runs as the `score_unemployment` task in the ETL's Airflow image (`etl/Dockerfile.airflow`), which bakes in [`score.py`](score.py) and [`models_containerized/unemployment.joblib`](models_containerized/unemployment.joblib). To run it once by hand, install `requirements.txt`, put the `DB_*` settings in `forecasting/.env`, and run `python -m score` from `forecasting/`.

To rebuild the model in a container (the same pinned dependencies the Airflow image installs), from the repository root in PowerShell:

```powershell
docker build -f forecasting/Dockerfile.train -t unemployment-train forecasting

docker run --rm `
  --env-file forecasting/.env `
  --env DB_HOST=host.docker.internal `
  -v "${PWD}/forecasting/models_containerized:/output" `
  unemployment-train
```

The build context is `forecasting/`, so the image needs nothing from `etl/`. The `DB_HOST` override lets the Docker Desktop container reach PostgreSQL running on the host. Training needs `national_results` to reach back to November 1959 for the lag history. Rebuild the Airflow image afterwards so it picks up the new model.

The scorer reads unemployment and manufacturing payroll from `national_results`. It writes one-month-ahead forecasts for January 2001 through December 2019 and for June 2023 through the latest observed unemployment month, capped at December 2026. The months from January 2020 through May 2023 are used to advance the model state between output windows.

The scorer creates `national_scores` if needed and stores one row per forecast month. Each row contains `year`, `period` (the BLS month code, such as `M01`), and `predicted_unemployment_pct` (the forecast rate in percent). The primary key is `(year, period)`. A rerun inserts new forecasts and updates changed values. Identical forecasts produce zero inserted or updated rows.
