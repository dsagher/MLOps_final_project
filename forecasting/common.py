from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "outputs"
DATA = OUTPUT / "data"
RAW_DATA = DATA / "national_monthly.csv"
TRAIN_FEATURES = DATA / "train_features.csv"
TEST_FEATURES = DATA / "test_features.csv"
TARGET_ID = "LNS14000000"
TARGET = "unemployment_rate"
TRAIN_DATES = pd.date_range("1960-01-01", "2000-12-01", freq="MS")
TEST_DATES = pd.date_range("2001-01-01", "2010-12-01", freq="MS")
FEATURE_LAG = 2
WARMUP_DATES = pd.date_range(
    end=TRAIN_DATES[0] - pd.offsets.MonthBegin(), periods=FEATURE_LAG, freq="MS"
)

# BLS series considered for ARIMAX, with a transform for each series.
PREDICTORS = {
    "CES0000000001": ("nonfarm_payroll", "log"),
    "CES3000000001": ("manufacturing_payroll", "log"),
    "LNS11300000": ("participation_rate", "level"),
    "CES0500000002": ("private_weekly_hours", "level"),
    "JTS000000000000000JOL": ("job_openings", "log"),
}


def require_complete(frame):
    bad = ~np.isfinite(frame)
    if bad.to_numpy().any():
        locations = bad.stack()
        raise ValueError(
            f"Missing or invalid monthly values at {locations[locations].index[:5].tolist()}"
        )
