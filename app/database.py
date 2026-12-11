import os
from typing import Annotated

import psycopg
from fastapi import Depends, Path
from psycopg.rows import dict_row
from sqlalchemy.engine import URL, make_url

from .schemas import MAX_ID


def application_dsn():
    value = os.environ.get("DELIVERY_APP_DATABASE_URL")
    if value:
        url = make_url(value)
        if url.drivername not in {"postgresql", "postgresql+psycopg"}:
            raise ValueError("DELIVERY_APP_DATABASE_URL must use PostgreSQL.")
    else:
        password = os.environ.get("DELIVERY_APP_DB_PASSWORD")
        if not password:
            raise ValueError("Set DELIVERY_APP_DATABASE_URL or DELIVERY_APP_DB_PASSWORD.")
        url = URL.create(
            "postgresql",
            username=os.environ.get("DELIVERY_APP_DB_USER", "delivery_app"),
            password=password,
            host=os.environ.get("DELIVERY_DB_HOST", "localhost"),
            database=os.environ.get("POSTGRES_DB", "delivery"),
        )
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def get_connection():
    with psycopg.connect(application_dsn(), autocommit=True, row_factory=dict_row) as connection:
        yield connection


Database = Annotated[psycopg.Connection, Depends(get_connection)]
PathId = Annotated[int, Path(gt=0, le=MAX_ID)]
