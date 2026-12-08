# U.S. Unemployment Outlook

The dashboard reads observed unemployment and manufacturing payrolls from `national_results` and published forecasts from `national_scores`. The chart distinguishes held-out test forecasts (2001–2010) from scoring forecasts (2011–2019 and June 2023 onward). The next-month card shows **Pending** until the scorer writes that month to the database.

## Run locally

From the repository root, with the project virtual environment and PostgreSQL running, use the existing `DB_HOST`, `DB_PORT`, `DB_DATABASE`, `DB_USERNAME`, and `DB_PASSWORD` in the root `.env`. If needed, use `forecasting/.env.example` as a template. The database needs `national_results` and `national_scores`.

```powershell
& .\venv\Scripts\python.exe -m pip install -r dashboard/requirements.txt
& .\venv\Scripts\python.exe -m streamlit run dashboard/streamlit_app.py
```

Open [localhost:8501](http://localhost:8501).

## Host on Streamlit Community Cloud

1. Push the app to GitHub. A repository admin signs in to [Streamlit Community Cloud](https://share.streamlit.io/) and selects **Create app**. Choose the repository, `main` after merge or the feature branch for a preview, and `dashboard/streamlit_app.py`. Select Python 3.13 in **Advanced settings**.
2. In **Advanced settings → Secrets**, enter the connection below with the production values. Use a read-only role with `SELECT` on `national_results` and `national_scores`. If the database is on Railway, Streamlit needs its approved external PostgreSQL host and port, such as a [Railway TCP proxy](https://docs.railway.com/networking/tcp-proxy).

   ```toml
   DB_HOST = "your-external-postgres-host"
   DB_PORT = "your-external-postgres-port"
   DB_DATABASE = "your-database"
   DB_USERNAME = "dashboard-reader"
   DB_PASSWORD = "your-secret"
   DB_SSLMODE = "require"
   ```

3. Click **Deploy**. Open the `streamlit.app` URL and check the latest month on each card, the chart legend, and the CSV download. Set the app to public if anyone with the link should be able to open it.

Streamlit installs `dashboard/requirements.txt` and picks up pushes to the selected branch. New scores from Airflow appear on the next app refresh after the five-minute data cache expires. [Streamlit deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)
