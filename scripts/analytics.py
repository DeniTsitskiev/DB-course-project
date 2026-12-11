import argparse
import json
from datetime import date
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .database import connect


SQL_DIR = Path(__file__).resolve().parents[1] / "queries"
DATE_RANGE = ("from_date", "to_date")
PAGINATION = ("limit", "offset")
QUERY_PARAMETERS = {
    "customer_orders": ("customer_id", "status", *PAGINATION),
    "dispatch_queue": ("sector_id", *PAGINATION),
    "courier_deliveries": ("courier_id", *DATE_RANGE, *PAGINATION),
    "establishments_without_orders": DATE_RANGE,
    "top_products": (*DATE_RANGE, "establishment_id", "min_units", "limit"),
    "sector_order_counts": (*DATE_RANGE, "sector_id"),
    "weekly_establishment_revenue": (*DATE_RANGE, "establishment_id"),
    "courier_sector_performance": (*DATE_RANGE, "sector_id"),
}
DEFAULTS = {
    "sector_id": None,
    "establishment_id": None,
    "status": None,
    "min_units": 1,
    "limit": 50,
    "offset": 0,
}
ORDER_STATUSES = {
    "placed", "awaiting_courier", "courier_assigned", "out_for_delivery", "delivered", "cancelled",
}


def query_arguments(name, provided):
    if name not in QUERY_PARAMETERS:
        raise ValueError(f"Unknown query: {name}")
    parameters = QUERY_PARAMETERS[name]
    extras = sorted(provided.keys() - set(parameters))
    if extras:
        raise ValueError(f"Unknown parameters for {name}: {', '.join(extras)}")

    values = {}
    for key in parameters:
        if key not in provided and key not in DEFAULTS:
            raise ValueError(f"{key} is required.")
        value = provided.get(key, DEFAULTS.get(key))
        if value is None and key in DEFAULTS and DEFAULTS[key] is None:
            values[key] = None
            continue

        if key in DATE_RANGE:
            if isinstance(value, str):
                value = date.fromisoformat(value)
            if type(value) is not date:
                raise ValueError(f"{key} must be a date in YYYY-MM-DD format.")
        elif key == "status":
            if not isinstance(value, str) or value not in ORDER_STATUSES:
                raise ValueError(f"Invalid order status: {value}")
        else:
            minimum = 0 if key == "offset" else 1
            if type(value) is not int or not (minimum <= value < 2**63):
                raise ValueError(f"{key} must be an integer from {minimum} to {2**63 - 1}.")
        values[key] = value

    if "from_date" in values:
        start, end = values["from_date"], values["to_date"]
        if start >= end:
            raise ValueError("from_date must precede to_date.")
        if name == "weekly_establishment_revenue" and (start.weekday() or end.weekday()):
            raise ValueError("Both interval boundaries must be Mondays for full-week comparisons.")
    return values


def run_query(connection, name, **parameters):
    values = query_arguments(name, parameters)
    query = (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8")
    with connection.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(query, values).fetchall()


def refresh_sales(connection):
    with connection.transaction():
        connection.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY daily_establishment_sales")


def main():
    parser = argparse.ArgumentParser(description="Run delivery queries or refresh the sales materialized view.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("refresh", help="Refresh the daily sales cache.")
    for name, parameters in QUERY_PARAMETERS.items():
        query = commands.add_parser(name)
        for key in parameters:
            options = {"required": key not in DEFAULTS}
            if key not in DATE_RANGE and key != "status":
                options["type"] = int
            if key == "status":
                options["choices"] = sorted(ORDER_STATUSES)
            query.add_argument("--" + key.replace("_", "-"), default=argparse.SUPPRESS, **options)

    arguments = vars(parser.parse_args())
    name = arguments.pop("command")
    try:
        with connect() as connection:
            if name == "refresh":
                refresh_sales(connection)
                result = {"refreshed": "daily_establishment_sales"}
            else:
                result = run_query(connection, name, **arguments)
    except (ValueError, psycopg.Error) as error:
        parser.exit(2, f"{error}\n")

    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
