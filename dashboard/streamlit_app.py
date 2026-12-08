"""Read and display the forecasts published by the project's scoring job."""

import os
from contextlib import closing
from pathlib import Path

import altair as alt
from dotenv import dotenv_values
import pandas as pd
import psycopg2
import streamlit as st


ROOT = Path(__file__).resolve().parents[1]
TEST_END = pd.Timestamp("2010-12-01")
ACTUAL = "actual_unemployment_pct"
FORECAST = "predicted_unemployment_pct"
PAYROLL = "manufacturing_jobs_thousands"
TEST = "Held-out test forecast"
SCORING = "Scoring forecast"
SERIES = ["Observed unemployment", TEST, SCORING]

MONTHLY_DATA = """
WITH observations AS (
    SELECT year, period,
           max(value) FILTER (WHERE series_id = %(target)s) AS actual_unemployment_pct,
           max(value) FILTER (WHERE series_id = %(payroll)s) AS manufacturing_jobs_thousands
    FROM national_results
    WHERE series_id IN (%(target)s, %(payroll)s)
      AND year >= 2001 AND period ~ '^M(0[1-9]|1[0-2])$'
    GROUP BY year, period
), forecasts AS (
    SELECT year, period, predicted_unemployment_pct
    FROM national_scores
    WHERE year >= 2001 AND period ~ '^M(0[1-9]|1[0-2])$'
)
SELECT make_date(year, right(period, 2)::integer, 1) AS month,
       actual_unemployment_pct, predicted_unemployment_pct, manufacturing_jobs_thousands
FROM observations FULL OUTER JOIN forecasts USING (year, period)
ORDER BY month
"""


def connection_settings():
    local = dotenv_values(ROOT / ".env")
    keys = {
        "host": "DB_HOST",
        "port": "DB_PORT",
        "dbname": "DB_DATABASE",
        "user": "DB_USERNAME",
        "password": "DB_PASSWORD",
    }
    settings = {setting: os.getenv(key, local.get(key)) for setting, key in keys.items()}
    missing = [key for setting, key in keys.items() if not settings[setting]]
    if missing:
        raise ValueError(f"Set {', '.join(missing)} to connect to PostgreSQL.")
    settings["sslmode"] = os.getenv("DB_SSLMODE", local.get("DB_SSLMODE") or "prefer")
    return settings


@st.cache_data(ttl=300, show_spinner="Loading monthly observations and forecasts…")
def load_monthly_data():
    with closing(psycopg2.connect(**connection_settings(), connect_timeout=5)) as connection:
        connection.set_session(readonly=True)
        with connection, connection.cursor() as cursor:
            cursor.execute(MONTHLY_DATA, {"target": "LNS14000000", "payroll": "CES3000000001"})
            monthly = pd.DataFrame(cursor.fetchall(), columns=[col.name for col in cursor.description])

    monthly["month"] = pd.to_datetime(monthly["month"])
    for column in (ACTUAL, FORECAST, PAYROLL):
        monthly[column] = pd.to_numeric(monthly[column])
    monthly["forecast_period"] = pd.Series(pd.NA, index=monthly.index, dtype="string")
    scored = monthly[FORECAST].notna()
    monthly.loc[scored & monthly["month"].le(TEST_END), "forecast_period"] = TEST
    monthly.loc[scored & monthly["month"].gt(TEST_END), "forecast_period"] = SCORING
    return monthly.set_index("month")


def forecast_chart(monthly):
    rates = monthly.reset_index().melt(
        id_vars=["month", "forecast_period"],
        value_vars=[ACTUAL, FORECAST],
        var_name="measure",
        value_name="rate",
    ).dropna(subset=["rate"])
    rates["series"] = rates["forecast_period"].where(rates["measure"].eq(FORECAST), SERIES[0])
    rates = rates.sort_values(["series", "month"])
    month_number = rates["month"].dt.year * 12 + rates["month"].dt.month
    # Split series wherever a calendar month is missing, including the scoring gap.
    rates["segment"] = month_number.groupby(rates["series"]).diff().ne(1).cumsum()

    return (
        alt.Chart(rates)
        .mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=14, filled=True))
        .encode(
            x=alt.X("month:T", title=None, axis=alt.Axis(format="%b %Y", tickCount=8)),
            y=alt.Y("rate:Q", title="Unemployment rate (%)", scale=alt.Scale(zero=False)),
            color=alt.Color(
                "series:N",
                title=None,
                scale=alt.Scale(domain=SERIES, range=["#26364B", "#007F80", "#B95120"]),
                legend=alt.Legend(orient="top", direction="horizontal", columns=2),
            ),
            strokeDash=alt.StrokeDash(
                "series:N",
                scale=alt.Scale(domain=SERIES, range=[[1, 0], [6, 3], [2, 3]]),
                legend=None,
            ),
            detail=alt.Detail("segment:N"),
            tooltip=[
                alt.Tooltip("month:T", title="Month", format="%B %Y"),
                alt.Tooltip("series:N", title="Series"),
                alt.Tooltip("rate:Q", title="Unemployment (%)", format=".2f"),
            ],
        )
        .properties(height=390)
    )


def show_summary(monthly, error_margin):
    actual = monthly[ACTUAL].dropna()
    payroll = monthly[PAYROLL].dropna()
    forecasts = monthly[FORECAST].dropna()
    actual_card, forecast_card, payroll_card = st.columns(3)

    if actual.empty:
        actual_card.metric("Observed unemployment", "Unavailable")
        forecast_card.metric("Next-month forecast", "Unavailable")
    else:
        last_month = actual.index[-1]
        actual_card.metric("Observed unemployment", f"{actual.iloc[-1]:.1f}%", border=True)
        actual_card.caption(last_month.strftime("%B %Y"))
        next_month = last_month + pd.offsets.MonthBegin()
        prediction = forecasts.get(next_month)
        forecast_card.metric(
            "Next-month forecast", f"{prediction:.2f}%" if prediction is not None else "Pending", border=True
        )
        forecast_card.caption(next_month.strftime("%B %Y"))
        if prediction is not None and error_margin is not None:
            low, high = prediction - error_margin, prediction + error_margin
            forecast_card.caption(f"Historical error range {low:.2f}%–{high:.2f}%")
        elif prediction is None and not forecasts.empty:
            forecast_card.caption(f"Latest score {forecasts.index[-1]:%b %Y} · {forecasts.iloc[-1]:.2f}%")

    payroll_card.metric(
        "Manufacturing employment", f"{payroll.iloc[-1] / 1000:.2f}M" if not payroll.empty else "Unavailable",
        border=True,
    )
    if not payroll.empty:
        payroll_card.caption(f"{payroll.index[-1]:%B %Y} · payroll jobs")


def main():
    st.set_page_config(page_title="U.S. Unemployment Outlook", layout="wide")
    st.title("U.S. Unemployment Outlook")
    st.caption("Monthly U.S. labor-market data and one-month-ahead ARIMAX forecasts")

    try:
        monthly = load_monthly_data()
    except ValueError as error:
        st.error(str(error))
        return
    except psycopg2.errors.UndefinedTable:
        st.error("The database needs the national_results and national_scores tables from the ETL and scoring jobs.")
        return
    except psycopg2.Error:
        st.error("Could not read PostgreSQL. Check the database connection and access to the two national tables.")
        return

    if monthly[[ACTUAL, FORECAST, PAYROLL]].dropna(how="all").empty:
        st.info("The database has no monthly unemployment, forecast, or manufacturing values yet.")
        return

    test = monthly.loc[monthly["forecast_period"].eq(TEST).fillna(False)]
    test_error = (test[FORECAST] - test[ACTUAL]).abs().dropna()
    error_margin = test_error.quantile(0.90, interpolation="higher") if not test_error.empty else None
    show_summary(monthly, error_margin)

    st.subheader("Observed and forecast unemployment")
    view = st.segmented_control("Chart range", ["Full history", "Latest 36 months"], default="Full history")
    chart_data = monthly
    if view == "Latest 36 months":
        last_month = monthly[[ACTUAL, FORECAST]].dropna(how="all").last_valid_index()
        if last_month is not None:
            chart_data = monthly.loc[last_month - pd.offsets.MonthBegin(35):last_month]
    st.altair_chart(forecast_chart(chart_data), width="stretch", theme=None)
    st.caption("The held-out test covers 2001–2010. Scoring covers 2011–2019 and June 2023 onward where forecasts are available.")

    if error_margin is not None:
        st.caption(
            f"Held-out accuracy · MAE {test_error.mean():.3f} percentage points. "
            f"The 90th percentile of {len(test_error)} absolute test errors was {error_margin:.3f} points. "
            "The historical error range uses that margin around the forecast."
        )
    st.download_button(
        "Download monthly data (CSV)", monthly.to_csv(date_format="%Y-%m-%d"),
        file_name="us_unemployment_outlook.csv", mime="text/csv",
    )
    st.caption(
        "BLS supplies seasonally adjusted unemployment and manufacturing payrolls. Airflow publishes model forecasts. "
        "The model uses manufacturing payrolls from two months before the forecast month."
    )


if __name__ == "__main__":
    main()
