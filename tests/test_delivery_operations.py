from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from time import monotonic, sleep

import psycopg
from psycopg import errors
from psycopg.types.json import Jsonb

from test_migrations import PostgresTestCase


class DeliveryOperationTests(PostgresTestCase):
    def setUp(self):
        super().setUp()
        self.upgrade("0003")
        self.connection.execute("""
            INSERT INTO addresses (address_text, x_m, y_m)
            VALUES ('Delivery', 1700, 200), ('Pickup', 850, 100), ('Out of area', 3000, 100);
            INSERT INTO customers (first_name, last_name, phone)
            VALUES ('Test', 'Customer', '+70000000001'), ('Other', 'Customer', '+70000000002');
            INSERT INTO customer_addresses (customer_id, address_id) VALUES (1, 1), (1, 3);
            INSERT INTO establishments (address_id, name, phone)
            VALUES (2, 'Test Kitchen', '+70000000003'), (2, 'Other Kitchen', '+70000000004');
            INSERT INTO products (establishment_id, name, current_price)
            VALUES (1, 'Main dish', 250.00), (2, 'Foreign dish', 300.00);
            INSERT INTO couriers (
                sector_id, first_name, last_name, phone, on_shift,
                location_x_m, location_y_m, location_recorded_at
            )
            SELECT s.id, c.first_name, 'Courier', c.phone, true, c.x_m, 100, CURRENT_TIMESTAMP
            FROM (VALUES
                (1, 'Nearest', '+70000000005', 900, 1),
                (2, 'Second', '+70000000006', 1150, 1),
                (3, 'Other sector', '+70000000007', 851, 0)
            ) AS c(position, first_name, phone, x_m, grid_column)
            JOIN sectors AS s ON s.grid_column = c.grid_column AND s.grid_row = 0
            ORDER BY c.position;
        """)

    def scalar(self, statement, args=()):
        return self.connection.execute(statement, args).fetchone()[0]

    def create_order(self, items=None, *, customer=1, address=1):
        if items is None:
            items = [{"product_id": 1, "quantity": 2}]
        return self.scalar("SELECT create_order(%s, %s, 1, %s)", (customer, address, Jsonb(items)))

    def get_status(self, order_id):
        return self.scalar("SELECT status FROM orders WHERE id = %s", (order_id,))

    def test_order_keeps_price_and_rolls_back_invalid_items(self):
        with self.assertRaisesRegex(errors.CheckViolation, "unavailable in the order establishment"):
            self.create_order([{"product_id": 1, "quantity": 1}, {"product_id": 2, "quantity": 1}])
        with self.assertRaisesRegex(errors.CheckViolation, "outside the service area"):
            self.create_order(address=3)
        with self.assertRaisesRegex(errors.CheckViolation, "no active delivery address"):
            self.create_order(customer=2)
        with self.assertRaisesRegex(errors.CheckViolation, "at least one item"):
            self.connection.execute("""
                INSERT INTO orders (customer_id, delivery_address_id, establishment_id)
                VALUES (1, 1, 1)
            """)

        self.assertEqual(self.scalar("SELECT count(*) FROM orders"), 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM order_items"), 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM order_status_history"), 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM audit_log WHERE entity_name = 'orders'"), 0)

        order_id = self.create_order()
        self.connection.execute("UPDATE products SET current_price = 275 WHERE id = 1")
        self.assertEqual(
            self.scalar("SELECT sum(quantity * unit_price) FROM order_items WHERE order_id = %s", (order_id,)),
            Decimal("500.00"),
        )
        self.assertEqual(
            self.connection.execute("""
                SELECT (old_data->>'current_price')::numeric, (new_data->>'current_price')::numeric
                FROM audit_log
                WHERE entity_name = 'products' AND entity_id = 1 AND operation = 'UPDATE'
            """).fetchone(),
            (Decimal("250.00"), Decimal("275.00")),
        )
        self.assertEqual(
            self.connection.execute("""
                SELECT operation, new_data->>'status' FROM audit_log
                WHERE entity_name = 'orders' AND entity_id = %s
            """, (order_id,)).fetchone(),
            ("INSERT", "placed"),
        )
        with self.assertRaises(errors.CheckViolation):
            self.connection.execute("UPDATE addresses SET x_m = 1600 WHERE id = 1")
        with self.assertRaises(errors.CheckViolation):
            self.connection.execute("UPDATE orders SET status = 'delivered' WHERE id = %s", (order_id,))

    def test_delivery_rollback_status_history_and_queue(self):
        order_id = self.create_order()
        audit_before = self.scalar("SELECT count(*) FROM audit_log")
        with self.assertRaises(errors.DivisionByZero):
            with self.connection.transaction():
                self.assertEqual(self.scalar("SELECT mark_order_ready(%s)", (order_id,)), 1)
                self.connection.execute("SELECT 1 / 0")
        self.assertEqual(self.get_status(order_id), "placed")
        self.assertEqual(self.scalar("SELECT count(*) FROM delivery_assignments"), 0)
        self.assertEqual(self.scalar("SELECT count(*) FROM audit_log"), audit_before)

        self.connection.execute("UPDATE couriers SET on_shift = false WHERE id = 2")
        self.assertEqual(self.scalar("SELECT mark_order_ready(%s)", (order_id,)), 1)
        self.assertEqual(self.scalar("SELECT assign_courier(%s)", (order_id,)), 1)
        next_order = self.create_order()
        self.assertIsNone(self.scalar("SELECT mark_order_ready(%s)", (next_order,)))
        self.assertEqual(self.get_status(next_order), "awaiting_courier")

        with self.assertRaises(errors.NoDataFound):
            self.scalar("SELECT advance_delivery(%s, 2, 'out_for_delivery')", (order_id,))
        with self.assertRaises(errors.CheckViolation):
            self.connection.execute("""
                UPDATE delivery_assignments SET picked_up_at = clock_timestamp() WHERE order_id = %s
            """, (order_id,))
        self.scalar("SELECT advance_delivery(%s, 1, 'out_for_delivery')", (order_id,))
        sector = self.scalar("SELECT advance_delivery(%s, 1, 'delivered')", (order_id,))
        self.assertEqual(self.scalar("SELECT dispatch_next_order(%s)", (sector,)), next_order)
        self.assertEqual(self.get_status(next_order), "courier_assigned")

        history = self.scalar("""
            SELECT array_agg(new_status::text ORDER BY id) FROM order_status_history WHERE order_id = %s
        """, (order_id,))
        self.assertEqual(history, ["placed", "awaiting_courier", "courier_assigned", "out_for_delivery", "delivered"])
        self.assertTrue(self.scalar("""
            SELECT h.changed_at = d.delivered_at FROM order_status_history AS h
            JOIN delivery_assignments AS d ON d.order_id = h.order_id
            WHERE h.order_id = %s AND h.new_status = 'delivered'
        """, (order_id,)))
        with self.assertRaises(errors.CheckViolation):
            self.scalar("SELECT cancel_order(%s, 1)", (next_order,))
        cancelled_order = self.create_order()
        self.scalar("SELECT cancel_order(%s, 1)", (cancelled_order,))
        self.assertEqual(self.get_status(cancelled_order), "cancelled")

    def test_concurrent_dispatch_tries_the_next_courier_after_conflict(self):
        first_order, second_order = self.create_order(), self.create_order()
        self.connection.execute("UPDATE orders SET status = 'awaiting_courier'")

        with (
            psycopg.connect(self.dsn, options=self.options) as first,
            psycopg.connect(self.dsn, options=self.options) as second,
            ThreadPoolExecutor(max_workers=1) as worker,
        ):
            def assign_second_order():
                second.execute("SET LOCAL lock_timeout = '8s'")
                courier_id = second.execute(
                    "SELECT assign_courier(%s)", (second_order,)
                ).fetchone()[0]
                second.commit()
                return courier_id

            self.assertEqual(first.execute("SELECT assign_courier(%s)", (first_order,)).fetchone()[0], 1)
            pending = worker.submit(assign_second_order)
            deadline = monotonic() + 4
            blocked_by_first = False
            try:
                while monotonic() < deadline and not pending.done():
                    blockers = self.scalar("SELECT pg_blocking_pids(%s)", (second.info.backend_pid,))
                    if first.info.backend_pid in blockers:
                        blocked_by_first = True
                        break
                    sleep(0.02)
            finally:
                first.commit()

            self.assertTrue(blocked_by_first)
            self.assertEqual(pending.result(timeout=8), 2)

        self.assertEqual(
            self.connection.execute("""
                SELECT order_id, courier_id FROM delivery_assignments
                WHERE delivered_at IS NULL ORDER BY order_id
            """).fetchall(),
            [(first_order, 1), (second_order, 2)],
        )
