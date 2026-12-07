# MLOps final project: BLS unemployment forecasting

Pulls Bureau of Labor Statistics series into PostgreSQL, then forecasts the monthly U.S. unemployment rate from that data. The two parts are separate roots, each with its own dependencies, `.env`, and Docker image.

| Folder | What it does |
|---|---|
| [`etl/`](etl/README.md) | BLS API extract/transform/load into PostgreSQL, plus the Airflow DAG that refreshes it weekly. |
| [`forecasting/`](forecasting/README.md) | ARIMAX unemployment model: EDA, features, training, and a batch-scoring container that writes `national_scores`. |

The ETL's Airflow image bundles the scoring code and trained model and runs scoring after each national refresh; the two sides share the PostgreSQL database.

```
.
├── .github/workflows/   # scheduled BLS refresh (runs inside etl/)
├── assets/              # proposal and process diagram
├── etl/
└── forecasting/
```
