FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY scripts scripts
COPY data/products.csv data/products.csv
COPY app app
COPY tests tests
COPY migrations migrations
COPY alembic.ini setup_db.py functions.sql triggers.sql views.sql analytics.sql ./
USER 10001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
