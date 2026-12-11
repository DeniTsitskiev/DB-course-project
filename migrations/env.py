from os import environ

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url


def database_url():
    value = context.config.attributes.get("database_url") or environ.get("DATABASE_URL")
    if not value:
        if context.is_offline_mode():
            return make_url("postgresql+psycopg://")
        raise RuntimeError("Set DATABASE_URL before running migrations.")

    url = make_url(value)
    if url.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise RuntimeError("DATABASE_URL must use PostgreSQL and Psycopg 3.")
    return url.set(drivername="postgresql+psycopg")


if context.is_offline_mode():
    context.configure(url=database_url(), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
