import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import errors, sql
from sqlalchemy.engine import make_url


ROOT = Path(__file__).resolve().parents[1]


class PostgresTestCase(unittest.TestCase):
    def setUp(self):
        url = make_url(os.environ["DATABASE_URL"])
        self.dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
        self.schema = f"delivery_test_{uuid4().hex}"
        with psycopg.connect(self.dsn, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_test_schema)

        self.options = f"-c search_path={self.schema}"
        self.database_url = url.update_query_dict({"options": self.options}).render_as_string(
            hide_password=False
        )
        self.connection = psycopg.connect(self.dsn, autocommit=True, options=self.options)
        self.addCleanup(self.connection.close)

    def drop_test_schema(self):
        with psycopg.connect(self.dsn, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema))
            )

    def upgrade(self, revision):
        with patch.dict(os.environ, DATABASE_URL=self.database_url):
            command.upgrade(Config(str(ROOT / "alembic.ini")), revision)


class MigrationTests(PostgresTestCase):
    def insert_example_orders(self):
        self.connection.execute("""
            INSERT INTO addresses (address_text, x_m, y_m)
            VALUES ('Delivery address', 1700, 200), ('Pickup address', 850, 100);

            INSERT INTO customers (first_name, last_name, phone)
            VALUES ('Test', 'Customer', '+70000000001'), ('Other', 'Customer', '+70000000002');

            INSERT INTO customer_addresses (customer_id, address_id) VALUES (1, 1);
            INSERT INTO establishments (address_id, name, phone)
            VALUES (2, 'Test Kitchen', '+70000000003');
            INSERT INTO products (establishment_id, name, current_price)
            VALUES (1, 'Test Menu Item', 250.00);

            INSERT INTO couriers (sector_id, first_name, last_name, phone, on_shift)
            SELECT id, 'Test', 'Courier', '+70000000004', true
            FROM sectors WHERE grid_column = 1 AND grid_row = 0;

            INSERT INTO orders (
                customer_id, delivery_address_id, establishment_id, pickup_address_id, sector_id
            )
            SELECT 1, 1, 1, 2, sector_id FROM couriers CROSS JOIN generate_series(1, 2);

            INSERT INTO order_items (order_id, product_id, quantity, unit_price)
            VALUES (1, 1, 2, 250.00), (2, 1, 1, 250.00);
        """)

    def test_upgrade_preserves_existing_courier_and_orders(self):
        self.upgrade("0001")
        self.insert_example_orders()
        before = self.connection.execute("SELECT * FROM couriers").fetchone()
        orders_before = self.connection.execute("SELECT * FROM orders ORDER BY id").fetchall()
        items_before = self.connection.execute("SELECT * FROM order_items ORDER BY order_id").fetchall()

        self.upgrade("0002")

        self.assertEqual(
            self.connection.execute("SELECT * FROM couriers").fetchone(),
            before + (None, None, None),
        )
        self.assertEqual(
            self.connection.execute("SELECT * FROM orders ORDER BY id").fetchall(), orders_before
        )
        self.assertEqual(
            self.connection.execute("SELECT * FROM order_items ORDER BY order_id").fetchall(),
            items_before,
        )
        self.assertEqual(
            self.connection.execute("SELECT version_num FROM alembic_version").fetchone(),
            ("0002",),
        )

        with self.assertRaises(errors.CheckViolation) as error:
            self.connection.execute("UPDATE couriers SET location_x_m = 80 WHERE id = 1")
        self.assertEqual(error.exception.diag.constraint_name, "courier_location_complete")
        self.connection.execute("""
            UPDATE couriers SET location_x_m = 80, location_y_m = -20,
                location_recorded_at = CURRENT_TIMESTAMP WHERE id = 1
        """)

    def test_fresh_install_enforces_sector_and_assignment_rules(self):
        self.upgrade("0002")
        self.insert_example_orders()

        self.assertEqual(self.connection.execute("SELECT count(*) FROM sectors").fetchone(), (16,))
        matches = self.connection.execute("""
            SELECT x_m, grid_column
            FROM (VALUES (-3000), (-1), (1499), (1500), (3000)) AS points(x_m)
            LEFT JOIN sectors ON grid_column = floor(x_m / 1500.0) AND grid_row = 0
            ORDER BY x_m
        """).fetchall()
        self.assertEqual(matches, [(-3000, -2), (-1, -1), (1499, 0), (1500, 1), (3000, None)])

        with self.assertRaises(errors.ForeignKeyViolation) as error:
            self.connection.execute("UPDATE orders SET customer_id = 2 WHERE id = 1")
        self.assertEqual(error.exception.diag.constraint_name, "order_customer_address_fk")

        self.connection.execute("""
            UPDATE orders SET status = 'awaiting_courier', ready_at = CURRENT_TIMESTAMP
        """)
        self.connection.execute("INSERT INTO delivery_assignments (order_id, courier_id) VALUES (1, 1)")
        with self.assertRaises(errors.UniqueViolation) as error:
            self.connection.execute("INSERT INTO delivery_assignments (order_id, courier_id) VALUES (2, 1)")
        self.assertEqual(error.exception.diag.constraint_name, "deliveries_one_active_per_courier_idx")

        with self.assertRaises(errors.CheckViolation) as error:
            self.connection.execute("""
                UPDATE delivery_assignments SET delivered_at = CURRENT_TIMESTAMP WHERE order_id = 1
            """)
        self.assertEqual(error.exception.diag.constraint_name, "delivery_completion_after_pickup")
        self.connection.execute("""
            UPDATE delivery_assignments
            SET picked_up_at = CURRENT_TIMESTAMP, delivered_at = CURRENT_TIMESTAMP
            WHERE order_id = 1
        """)
        self.connection.execute("INSERT INTO delivery_assignments (order_id, courier_id) VALUES (2, 1)")
