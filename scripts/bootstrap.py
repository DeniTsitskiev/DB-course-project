import os
import re
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import URL

from .database import connect


ROOT = Path(__file__).resolve().parents[1]
ROLE_MARKER = "Delivery course project application login"
READ_TABLES = (
    "addresses", "customer_addresses", "customers", "establishments", "products",
    "couriers", "vehicles", "sectors", "orders", "order_items", "delivery_assignments",
    "order_status_history", "order_summary", "daily_establishment_sales", "courier_availability",
)
INSERT_TABLES = ("addresses", "customer_addresses", "customers", "establishments", "products", "couriers", "vehicles")
UPDATE_COLUMNS = {
    "customer_addresses": ("label", "archived_at"),
    "customers": ("first_name", "last_name", "phone", "email", "archived_at"),
    "establishments": ("address_id", "name", "phone", "archived_at"),
    "products": ("name", "description", "current_price", "archived_at"),
    "couriers": (
        "first_name", "last_name", "phone", "sector_id", "vehicle_id", "on_shift",
        "location_x_m", "location_y_m", "location_recorded_at", "archived_at",
    ),
    "vehicles": ("plate_number", "model", "load_capacity_kg"),
}
APP_FUNCTIONS = (
    ("create_order", "bigint, bigint, bigint, jsonb"),
    ("mark_order_ready", "bigint"),
    ("cancel_order", "bigint, bigint"),
    ("advance_delivery", None),
    ("dispatch_next_order", "bigint"),
    ("mark_order_paid", "bigint"),
)


def provision_role(connection, username, password):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", username) or username.startswith("pg_"):
        raise ValueError("DELIVERY_APP_DB_USER must be a lowercase PostgreSQL role name.")
    if not password:
        raise ValueError("Set DELIVERY_APP_DB_PASSWORD.")
    role = sql.Identifier(username)

    with connection.transaction():
        schema, database, owner = connection.execute(
            "SELECT current_schema(), current_database(), current_user"
        ).fetchone()
        if not schema or username == owner:
            raise ValueError("Choose an application login distinct from the migration owner.")
        connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended('delivery.provision:' || %s, 0))", (username,)
        )
        existing = connection.execute("""
            SELECT shobj_description(oid, 'pg_authid'),
                   rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                   OR EXISTS (SELECT FROM pg_auth_members WHERE member = r.oid)
            FROM pg_roles AS r WHERE rolname = %s
        """, (username,)).fetchone()
        verifier = connection.pgconn.encrypt_password(
            password.encode("utf-8"), username.encode("ascii"), b"scram-sha-256",
        ).decode("ascii")
        if existing is None:
            connection.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(verifier)))
            connection.execute(sql.SQL("COMMENT ON ROLE {} IS {}").format(role, sql.Literal(ROLE_MARKER)))
        else:
            marker, elevated = existing
            if marker != ROLE_MARKER or elevated:
                raise ValueError("The requested application role belongs to another setup or has elevated privileges.")
            connection.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(role, sql.Literal(verifier)))

        if connection.execute("SELECT has_schema_privilege(%s, %s, 'CREATE')", (username, schema)).fetchone()[0]:
            raise ValueError("The application login must not have CREATE privileges in the migration schema.")

        connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(database), role))
        connection.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(sql.Identifier(schema), role))
        connection.execute(sql.SQL("ALTER ROLE {} IN DATABASE {} SET search_path TO pg_catalog, {}, pg_temp")
                           .format(role, sql.Identifier(database), sql.Identifier(schema)))
        connection.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(
            sql.SQL(", ").join(sql.Identifier(schema, name) for name in READ_TABLES), role
        ))
        connection.execute(sql.SQL("GRANT INSERT ON {} TO {}").format(
            sql.SQL(", ").join(sql.Identifier(schema, name) for name in INSERT_TABLES), role
        ))
        for name, columns in UPDATE_COLUMNS.items():
            connection.execute(sql.SQL("GRANT UPDATE ({}) ON {} TO {}").format(
                sql.SQL(", ").join(sql.Identifier(column) for column in columns),
                sql.Identifier(schema, name), role,
            ))
        connection.execute(sql.SQL("GRANT DELETE ON {} TO {}").format(sql.Identifier(schema, "vehicles"), role))
        for name in INSERT_TABLES:
            if name != "customer_addresses":
                connection.execute(sql.SQL("GRANT USAGE ON SEQUENCE {} TO {}").format(
                    sql.Identifier(schema, f"{name}_id_seq"), role
                ))
        for name, signature in APP_FUNCTIONS:
            arguments = (
                sql.SQL(signature) if signature is not None
                else sql.SQL("bigint, bigint, {}").format(sql.Identifier(schema, "order_status"))
            )
            connection.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {}({}) TO {}").format(
                sql.Identifier(schema, name), arguments, role,
            ))


def main():
    username = os.environ.get("DELIVERY_APP_DB_USER", "delivery_app")
    password = os.environ.get("DELIVERY_APP_DB_PASSWORD", "")
    if not password:
        raise SystemExit("Set DELIVERY_APP_DB_PASSWORD.")
    if not os.environ.get("DATABASE_URL"):
        os.environ["DATABASE_URL"] = URL.create(
            "postgresql+psycopg",
            username=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"],
            host=os.environ.get("DELIVERY_DB_HOST", "localhost"),
            database=os.environ["POSTGRES_DB"],
        ).render_as_string(hide_password=False)

    try:
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        with connect() as connection:
            provision_role(connection, username, password)
    except ValueError as error:
        raise SystemExit(str(error)) from None
    except psycopg.Error as error:
        raise SystemExit(f"Application role setup failed (SQLSTATE {error.sqlstate}).") from None
    print("Application role is ready.")


if __name__ == "__main__":
    main()
