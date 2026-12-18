"""Контрольные данные для отчётов. Запускать под владельцем в тестовой базе."""
import os
import re
from datetime import timedelta
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row


@pytest.fixture(scope="module")
def reports():
    sql = Path("analytics.sql").read_text(encoding="utf-8")
    queries = re.split(r"^-- \d+\. .*\n", sql, flags=re.MULTILINE)[1:]
    assert len(queries) == 10
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        with conn.transaction(force_rollback=True):
            # Отдельное заведение, курьер и товары не смешиваются с данными генератора.
            conn.execute("""
                INSERT INTO establishments (address_id, name, phone)
                VALUES (1, 'Контрольное кафе', 'test-reports');
                INSERT INTO products (establishment_id, name, current_price)
                SELECT id, item, 999 FROM establishments
                CROSS JOIN unnest(ARRAY['Чай','Пирог','Сок']) AS item
                WHERE phone = 'test-reports';
                INSERT INTO couriers (sector_id, first_name, last_name, phone)
                SELECT id, 'Иван', 'Тестов', 'test-reports' FROM sectors
                WHERE grid_column = 0 AND grid_row = 0;
            """)
            for day, minutes in [(1, 30), (3, 40), (4, None)]:
                oid = conn.execute("""
                    INSERT INTO orders (customer_id, delivery_address_id, establishment_id,
                                        pickup_address_id, sector_id, status, created_at)
                    SELECT 1, 1, e.id, 1, c.sector_id, 'placed',
                           timestamptz '2026-11-01 10:00+03' + (%s - 1) * interval '1 day'
                    FROM establishments e JOIN couriers c ON c.phone = e.phone
                    WHERE e.phone = 'test-reports' RETURNING id
                """, (day,)).fetchone()["id"]
                conn.execute("""
                    INSERT INTO order_items (order_id, product_id, quantity, unit_price)
                    SELECT o.id, p.id, CASE WHEN p.name = 'Чай' THEN 2 ELSE 1 END,
                           CASE WHEN p.name = 'Чай' THEN 50 ELSE 200 END
                    FROM orders o JOIN products p ON p.establishment_id = o.establishment_id
                    WHERE o.id = %s AND p.name <> 'Сок'
                """, (oid,))
                if minutes is None:
                    conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = %s", (oid,))
                    continue
                conn.execute("""
                    INSERT INTO delivery_assignments
                    SELECT o.id, c.id, o.created_at + interval '10 minutes',
                           o.created_at + interval '15 minutes',
                           o.created_at + (10 + %s) * interval '1 minute'
                    FROM orders o CROSS JOIN couriers c
                    WHERE o.id = %s AND c.phone = 'test-reports'
                """, (minutes, oid))
                conn.execute("""
                    UPDATE orders SET status = 'delivered', paid_at = d.delivered_at,
                                      ready_at = d.assigned_at
                    FROM delivery_assignments d WHERE orders.id = d.order_id AND orders.id = %s
                """, (oid,))
            conn.execute("REFRESH MATERIALIZED VIEW mv_daily_sales")
            sales = conn.execute("""
                SELECT orders_count, revenue, average_check, units_sold
                FROM mv_daily_sales m JOIN establishments e ON e.id = m.establishment_id
                WHERE e.phone = 'test-reports'
            """).fetchall()
            assert [tuple(r.values()) for r in sales] == [(1, 300, 300, 3)] * 2
            results = {i: conn.execute(q).fetchall() for i, q in enumerate(queries, 1)}
            results["courier"] = conn.execute(
                "SELECT id FROM couriers WHERE phone = 'test-reports'"
            ).fetchone()["id"]
            yield results


def test_revenue(reports):
    row, = [r for r in reports[2] if r["establishment"] == "Контрольное кафе"]
    assert (row["orders_count"], row["revenue"]) == (2, 600)


def test_unsold(reports):
    assert [r["product"] for r in reports[4] if r["establishment"] == "Контрольное кафе"] == ["Сок"]


def test_popularity(reports):
    rows = [r for r in reports[5] if r["establishment"] == "Контрольное кафе"]
    assert [(r["product"], r["units"], r["place"]) for r in rows] == [
        ("Чай", 4, 1), ("Пирог", 2, 2)
    ]


def test_efficiency(reports):
    row, = [r for r in reports[9] if r["courier_id"] == reports["courier"]]
    assert row["avg_total"] == timedelta(minutes=35)
    assert row["on_time_pct"] == 50
