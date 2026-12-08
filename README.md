# MLOps final project: BLS unemployment forecasting

Pulls Bureau of Labor Statistics series into PostgreSQL, forecasts the monthly U.S. unemployment rate, and displays the results in Streamlit.

| Folder | What it does |
|---|---|
| [`etl/`](etl/README.md) | BLS API extract/transform/load into PostgreSQL, plus the Airflow DAG that refreshes it weekly. |
| [`forecasting/`](forecasting/README.md) | ARIMAX unemployment model: EDA, features, training, and a batch-scoring container that writes `national_scores`. |
| [`dashboard/`](dashboard/README.md) | Streamlit dashboard with observed unemployment, held-out and scoring forecasts, and manufacturing employment. |

The ETL's Airflow image bundles the scoring code and trained model and runs scoring after each national refresh; the two sides share the PostgreSQL database.

```
.
├── .github/workflows/   # scheduled BLS refresh (runs inside etl/)
├── assets/              # proposal and process diagram
├── dashboard/           # Streamlit app and its dependencies
├── etl/
└── forecasting/
```
