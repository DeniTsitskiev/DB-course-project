import argparse
import json
from pathlib import Path

import psycopg

from .database import connect


SQL_PATH = Path(__file__).resolve().with_suffix(".sql")
PROFILES = {
    "demo": (420, 180, 16, 4, 10800),
    "load": (40000, 6000, 56, 7, 240),
}


def seed_data(connection, profile, order_count=None):
    default_orders, customers, establishments, couriers_per_sector, order_spacing = PROFILES[profile]
    orders = default_orders if order_count is None else order_count
    if orders < 1:
        raise ValueError("Order count must be positive.")

    with connection.transaction():
        connection.execute("""
            CREATE TEMP TABLE seed_config (
                orders integer, customers integer, establishments integer,
                couriers_per_sector integer, order_spacing integer
            ) ON COMMIT DROP
        """)
        connection.execute(
            "INSERT INTO seed_config VALUES (%s, %s, %s, %s, %s)",
            (orders, customers, establishments, couriers_per_sector, order_spacing),
        )
        connection.execute(SQL_PATH.read_text(encoding="utf-8"))
        counts = connection.execute("""
            SELECT 'addresses', count(*) FROM addresses
            UNION ALL SELECT 'customers', count(*) FROM customers
            UNION ALL SELECT 'customer_addresses', count(*) FROM customer_addresses
            UNION ALL SELECT 'establishments', count(*) FROM establishments
            UNION ALL SELECT 'products', count(*) FROM products
            UNION ALL SELECT 'couriers', count(*) FROM couriers
            UNION ALL SELECT 'vehicles', count(*) FROM vehicles
            UNION ALL SELECT 'orders', count(*) FROM orders
            UNION ALL SELECT 'order_items', count(*) FROM order_items
            UNION ALL SELECT 'delivery_assignments', count(*) FROM delivery_assignments
        """).fetchall()
        statuses = connection.execute("""
            SELECT status::text, count(*) FROM orders GROUP BY status ORDER BY status
        """).fetchall()

    return {
        "profile": profile,
        "counts": dict(counts),
        "total_operational_rows": sum(count for _, count in counts),
        "order_statuses": dict(statuses),
    }


def main():
    parser = argparse.ArgumentParser(description="Generate a reproducible dataset in an empty delivery database.")
    parser.add_argument("--profile", choices=PROFILES, default="demo")
    parser.add_argument("--orders", type=int, help="Override the number of generated orders.")
    args = parser.parse_args()

    try:
        with connect() as connection:
            summary = seed_data(connection, args.profile, args.orders)
    except (ValueError, psycopg.Error) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
