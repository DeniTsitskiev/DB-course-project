from datetime import date, datetime, timedelta
from decimal import Decimal

from scripts.analytics import refresh_sales, run_query
from scripts.seed_data import seed_data
from test_migrations import PostgresTestCase


class AnalyticsTests(PostgresTestCase):
    def setUp(self):
        super().setUp()
        self.upgrade("0005")
        self.connection.execute("""
            INSERT INTO addresses (address_text, x_m, y_m)
            VALUES ('Delivery', 1700, 200), ('Pickup', 850, 100);
            INSERT INTO customers (first_name, last_name, phone)
            VALUES ('Test', 'Customer', '+70000000001');
            INSERT INTO customer_addresses (customer_id, address_id) VALUES (1, 1);
            INSERT INTO establishments (address_id, name, phone)
            VALUES (2, 'Kitchen One', '+70000000002'), (2, 'Kitchen Two', '+70000000003'),
                   (2, 'No Orders', '+70000000004'), (2, 'No Menu', '+70000000005');
            INSERT INTO products (establishment_id, name, current_price)
            VALUES (1, 'Main dish', 100), (1, 'Drink', 50), (2, 'Combo', 300), (3, 'Snack', 75);
            INSERT INTO couriers (sector_id, first_name, last_name, phone, on_shift,
                                  location_x_m, location_y_m, location_recorded_at)
            SELECT id, c.name, 'Courier', c.phone, c.on_shift, 900, 100, CURRENT_TIMESTAMP
            FROM sectors CROSS JOIN (VALUES
                (1, 'First', '+70000000006', true),
                (2, 'Second', '+70000000007', true),
                (3, 'Third', '+70000000008', false)
            ) AS c(n, name, phone, on_shift)
            WHERE grid_column = 1 AND grid_row = 0 ORDER BY c.n;
        """)
        self.sector_id = self.connection.execute("""
            SELECT id FROM sectors WHERE grid_column = 1 AND grid_row = 0
        """).fetchone()[0]

        self.previous = self.deliver("2026-11-08T20:59:00+00:00", 1, [(1, 1)], courier=1)
        self.connection.execute("UPDATE products SET current_price = 120 WHERE id = 1")
        self.first = self.deliver("2026-11-08T21:00:00+00:00", 1, [(1, 2), (2, 1)], courier=2)
        self.second = self.deliver("2026-11-13T09:40:00+00:00", 2, [(3, 1)], courier=1)
        self.unpaid = self.deliver("2026-11-15T21:00:00+00:00", 1, [(1, 1)], courier=1, paid=False)
        with self.connection.transaction():
            self.waiting = self.place(datetime.fromisoformat("2026-11-17T12:00:00+00:00"), 1, [(1, 1)], False)
            self.connection.execute("""
                UPDATE orders SET status = 'awaiting_courier', ready_at = created_at + interval '10 minutes'
                WHERE id = %s
            """, (self.waiting,))
            cancelled = self.place(datetime.fromisoformat("2026-11-18T09:00:00+00:00"), 1, [(1, 1)], False)
            self.connection.execute("SELECT cancel_order(%s, 1)", (cancelled,))

    def place(self, created_at, establishment, items, paid):
        order_id = self.connection.execute("""
            INSERT INTO orders (customer_id, delivery_address_id, establishment_id, created_at, paid_at)
            VALUES (1, 1, %s, %s, %s) RETURNING id
        """, (establishment, created_at, created_at if paid else None)).fetchone()[0]
        product_ids, quantities = zip(*items)
        self.connection.execute("""
            INSERT INTO order_items (order_id, product_id, quantity)
            SELECT %s, product_id, quantity
            FROM unnest(%s::bigint[], %s::integer[]) AS item(product_id, quantity)
        """, (order_id, list(product_ids), list(quantities)))
        return order_id

    def deliver(self, delivered, establishment, items, courier, paid=True):
        end = datetime.fromisoformat(delivered)
        start = end - timedelta(minutes=40)
        with self.connection.transaction():
            order_id = self.place(start, establishment, items, paid)
            self.connection.execute("""
                UPDATE orders SET status = 'awaiting_courier', ready_at = %s WHERE id = %s
            """, (start + timedelta(minutes=10), order_id))
            self.connection.execute("""
                INSERT INTO delivery_assignments (order_id, courier_id, assigned_at) VALUES (%s, %s, %s)
            """, (order_id, courier, end - timedelta(minutes=25)))
            self.connection.execute("UPDATE orders SET status = 'courier_assigned' WHERE id = %s", (order_id,))
            self.connection.execute("""
                UPDATE delivery_assignments SET picked_up_at = %s WHERE order_id = %s
            """, (end - timedelta(minutes=20), order_id))
            self.connection.execute("UPDATE orders SET status = 'out_for_delivery' WHERE id = %s", (order_id,))
            self.connection.execute("""
                UPDATE delivery_assignments SET delivered_at = %s WHERE order_id = %s
            """, (end, order_id))
            self.connection.execute("UPDATE orders SET status = 'delivered' WHERE id = %s", (order_id,))
        return order_id

    def test_weekly_revenue_preserves_snapshot_prices_and_global_rank(self):
        params = {"from_date": "2026-11-09", "to_date": "2026-11-23", "establishment_id": 1}
        self.assertEqual(
            [row["revenue"] for row in run_query(self.connection, "weekly_establishment_revenue", **params)],
            [0, 0],
        )
        refresh_sales(self.connection)
        results = run_query(self.connection, "weekly_establishment_revenue", **params)
        self.assertEqual(
            [(row["week_start"], row["paid_orders"], row["revenue"],
              row["previous_revenue"], row["revenue_change_pct"], row["revenue_rank"]) for row in results],
            [(date(2026, 11, 9), 1, Decimal("290"), Decimal("100"), Decimal("190.00"), 2),
             (date(2026, 11, 16), 0, 0, Decimal("290"), Decimal("-100.00"), 1)],
        )
        with self.assertRaisesRegex(ValueError, "Mondays"):
            run_query(self.connection, "weekly_establishment_revenue",
                      from_date="2026-11-10", to_date="2026-11-23")

    def test_courier_performance_counts_boundaries_and_zero_load(self):
        rows = run_query(self.connection, "courier_sector_performance",
                         from_date="2026-11-09", to_date="2026-11-16", sector_id=self.sector_id)
        self.assertEqual(
            [(r["courier_id"], r["assignments_started"], r["deliveries_completed"], r["active_before_end"],
              r["busy_minutes"], r["avg_queue_minutes"], r["avg_transit_minutes"], r["avg_total_minutes"],
              r["sector_deliveries"], r["sector_rank"]) for r in rows],
            [(1, 2, 1, 1, Decimal("50"), Decimal("5"), Decimal("20"), Decimal("40"), 2, 1),
             (2, 0, 1, 0, 0, Decimal("5"), Decimal("20"), Decimal("40"), 2, 1),
             (3, 0, 0, 0, 0, None, None, None, 2, 2)],
        )

    def test_top_products_uses_historical_price_and_minimum_quantity(self):
        rows = run_query(self.connection, "top_products",
                         from_date="2026-11-09", to_date="2026-11-16", min_units=2)
        self.assertEqual(
            [(r["product_id"], r["units_sold"], r["orders_with_product"], r["revenue"]) for r in rows],
            [(1, 2, 1, Decimal("240"))],
        )

    def test_sector_order_counts_and_operational_queries(self):
        period = {"from_date": "2026-11-09", "to_date": "2026-11-23"}
        counts = run_query(self.connection, "sector_order_counts", **period)
        self.assertEqual(
            (counts[0]["sector_id"], counts[0]["orders_placed"], counts[0]["orders_delivered"],
             counts[0]["orders_cancelled"], counts[0]["cancellation_pct"]),
            (self.sector_id, 4, 2, 1, Decimal("25.00")),
        )
        self.assertEqual(len(counts), 16)
        self.assertIsNone(counts[-1]["cancellation_pct"])

        queue = run_query(self.connection, "dispatch_queue", sector_id=self.sector_id)
        self.assertEqual([(r["order_id"], r["available_couriers"]) for r in queue], [(self.waiting, 2)])
        self.assertEqual(
            [r["order_id"] for r in run_query(self.connection, "customer_orders",
                                            customer_id=1, status="delivered", limit=2, offset=1)],
            [self.second, self.first],
        )
        self.assertEqual(
            [r["order_id"] for r in run_query(self.connection, "courier_deliveries", courier_id=1, **period)],
            [self.unpaid, self.second],
        )
        self.assertEqual(
            [r["establishment_id"] for r in run_query(self.connection, "establishments_without_orders", **period)],
            [3],
        )


class AnalyticsMigrationTests(PostgresTestCase):
    def test_first_snapshot_includes_preexisting_orders(self):
        self.upgrade("0004")
        summary = seed_data(self.connection, "demo", order_count=32)
        paid_orders = self.connection.execute("""
            SELECT count(*) FROM orders WHERE status = 'delivered' AND paid_at IS NOT NULL
        """).fetchone()[0]
        self.assertGreater(paid_orders, 0)

        self.upgrade("0005")

        self.assertEqual(
            self.connection.execute("SELECT count(*) FROM order_summary").fetchone()[0],
            summary["counts"]["orders"],
        )
        self.assertEqual(
            self.connection.execute("SELECT sum(paid_orders) FROM daily_establishment_sales").fetchone()[0],
            paid_orders,
        )
