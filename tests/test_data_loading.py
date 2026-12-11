import io
import json
import os
import unittest

from psycopg import errors

from scripts.import_orders import import_orders
from scripts.seed_data import seed_data
from test_migrations import PostgresTestCase


class DataLoadingTests(PostgresTestCase):
    def setUp(self):
        super().setUp()
        self.upgrade("0004")

    def test_demo_seed_has_history_and_protects_existing_data(self):
        summary = seed_data(self.connection, "demo")
        self.assertGreaterEqual(summary["total_operational_rows"], 1000)
        self.assertEqual(summary["counts"]["orders"], 420)
        self.assertEqual(set(summary["order_statuses"]), {
            "placed", "awaiting_courier", "courier_assigned", "out_for_delivery",
            "delivered", "cancelled",
        })
        dates_and_prices = self.connection.execute("""
            SELECT bool_and(h.changed_at >= o.created_at),
                   bool_or(i.unit_price <> p.current_price)
            FROM orders AS o
            JOIN order_status_history AS h ON h.order_id = o.id
            JOIN order_items AS i ON i.order_id = o.id
            JOIN products AS p ON p.id = i.product_id
        """).fetchone()
        self.assertEqual(dates_and_prices, (True, True))

        overlap = self.connection.execute("""
            WITH schedule AS (
                SELECT assigned_at, lag(delivered_at) OVER (
                    PARTITION BY courier_id ORDER BY assigned_at, order_id
                ) AS previous_end
                FROM delivery_assignments
            )
            SELECT EXISTS (SELECT FROM schedule WHERE previous_end > assigned_at)
        """).fetchone()[0]
        self.assertFalse(overlap)

        with self.assertRaisesRegex(errors.CheckViolation, "empty delivery database"):
            seed_data(self.connection, "demo")
        self.assertEqual(self.connection.execute("SELECT count(*) FROM orders").fetchone()[0], 420)

    def test_import_reports_rejections_and_accepts_safe_retries(self):
        seed_data(self.connection, "demo", order_count=12)
        customer, home = self.connection.execute("""
            SELECT customer_id, address_id FROM customer_addresses
            WHERE label = 'Дом' ORDER BY customer_id LIMIT 1
        """).fetchone()
        outside = self.connection.execute("""
            SELECT address_id FROM customer_addresses WHERE customer_id = %s AND label = 'Дача'
        """, (customer,)).fetchone()[0]
        establishment, product = self.connection.execute("""
            SELECT establishment_id, id FROM products ORDER BY id LIMIT 1
        """).fetchone()
        wrong_product = self.connection.execute("""
            SELECT id FROM products WHERE establishment_id <> %s ORDER BY id LIMIT 1
        """, (establishment,)).fetchone()[0]

        valid = {
            "external_id": "order-1", "customer_id": customer, "delivery_address_id": home,
            "establishment_id": establishment, "items": [{"product_id": product, "quantity": 2}],
        }
        source = [
            valid, b'{bad json}', b'\n',
            {**valid, "external_id": "outside", "delivery_address_id": outside},
            {**valid, "external_id": "wrong-menu", "items": [{"product_id": wrong_product, "quantity": 1}]},
            valid,
            {**valid, "items": [{"product_id": product, "quantity": 3}]},
            {**valid, "external_id": "order-2"},
        ]
        lines = [line if isinstance(line, bytes) else json.dumps(line).encode() for line in source]
        report = io.StringIO()
        self.assertEqual(
            import_orders(self.connection, lines, "test-source", 3, report),
            {"imported": 2, "skipped": 1, "rejected": 4},
        )
        rejected = [json.loads(line) for line in report.getvalue().splitlines()]
        self.assertEqual([entry["line"] for entry in rejected], [2, 4, 5, 7])
        self.assertEqual([entry["code"] for entry in rejected], ["invalid_input", "23514", "23514", "invalid_input"])

        self.assertEqual(
            import_orders(self.connection, lines, "test-source", 100, io.StringIO()),
            {"imported": 0, "skipped": 3, "rejected": 4},
        )
        self.assertEqual(self.connection.execute("SELECT count(*) FROM orders").fetchone()[0], 14)
        self.assertEqual(self.connection.execute("SELECT count(*) FROM imported_orders").fetchone()[0], 2)

    @unittest.skipUnless(os.environ.get("DELIVERY_TEST_LOAD") == "1", "enable to build the load profile")
    def test_load_profile_meets_required_volume(self):
        summary = seed_data(self.connection, "load")
        self.assertEqual(summary["counts"]["orders"], 40000)
        self.assertGreaterEqual(summary["total_operational_rows"], 100000)
        print(json.dumps(summary))
