"""Обновить схему, затем установить функции, триггеры и представления одной транзакцией."""
import os
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config


if __name__ == "__main__":
    command.upgrade(Config("alembic.ini"), "head")
    url = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url) as conn:
        for filename in ("functions.sql", "triggers.sql", "views.sql"):
            conn.execute(Path(filename).read_text(encoding="utf-8"))
