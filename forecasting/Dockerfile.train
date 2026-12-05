FROM python:3.13-slim
WORKDIR /app

COPY forecasting/requirements.txt ./forecasting/
RUN pip install --no-cache-dir -r forecasting/requirements.txt

COPY forecasting/__init__.py forecasting/train.py forecasting/common.py forecasting/features.py forecasting/modeling.py ./forecasting/
COPY src/__init__.py ./src/
COPY src/db/connect_db.py ./src/db/

CMD ["python", "-m", "forecasting.train", "--output-dir", "/output"]

