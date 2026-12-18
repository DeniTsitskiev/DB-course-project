import os
from contextlib import contextmanager
import psycopg
from psycopg.rows import dict_row


class Database:
    """Обёртка над подключением к PostgreSQL под ограниченной ролью."""

    def __init__(self, dsn: str | None = None):
        self.dsn = dsn or os.getenv("DELIVERY_APP_DATABASE_URL")
        if not self.dsn:
            raise RuntimeError("Не задана переменная окружения DELIVERY_APP_DATABASE_URL")

    @contextmanager
    def connection(self):
        with psycopg.connect(self.dsn, row_factory=dict_row, autocommit=False) as conn:
            yield conn
