import os

import psycopg
from sqlalchemy.engine import make_url


def connect(value=None, **options):
    value = value or os.environ.get("DATABASE_URL")
    if not value:
        raise ValueError("Set DATABASE_URL before loading data.")
    url = make_url(value)
    if url.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise ValueError("DATABASE_URL must use PostgreSQL.")
    dsn = url.set(drivername="postgresql", query={}).render_as_string(hide_password=False)
    return psycopg.connect(dsn, **{**url.query, **options})
