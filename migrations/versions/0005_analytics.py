"""Expose operational views and materialized daily revenue."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE VIEW order_summary AS
        SELECT o.id AS order_id, o.customer_id, o.establishment_id, e.name AS establishment_name,
               o.sector_id, o.delivery_address_id, a.address_text AS delivery_address,
               o.status, o.created_at, o.ready_at, o.paid_at,
               d.courier_id, d.assigned_at, d.picked_up_at, d.delivered_at,
               COALESCE(items.item_quantity, 0) AS item_quantity,
               COALESCE(items.order_total, 0) AS order_total
        FROM orders AS o
        JOIN establishments AS e ON e.id = o.establishment_id
        JOIN addresses AS a ON a.id = o.delivery_address_id
        LEFT JOIN delivery_assignments AS d ON d.order_id = o.id
        LEFT JOIN LATERAL (
            SELECT SUM(i.quantity) AS item_quantity,
                   SUM(i.quantity * i.unit_price) AS order_total
            FROM order_items AS i WHERE i.order_id = o.id
        ) AS items ON true
    """)
    op.execute("""
        CREATE VIEW courier_availability AS
        SELECT c.id AS courier_id, c.sector_id,
               c.on_shift AND c.archived_at IS NULL AND c.location_recorded_at IS NOT NULL
               AND NOT EXISTS (
                   SELECT FROM delivery_assignments AS d
                   WHERE d.courier_id = c.id AND d.delivered_at IS NULL
               ) AS is_available
        FROM couriers AS c
    """)
    op.execute("""
        CREATE MATERIALIZED VIEW daily_establishment_sales AS
        WITH paid_orders AS (
            SELECT o.id AS order_id, o.establishment_id,
                   (d.delivered_at AT TIME ZONE 'Europe/Moscow')::date AS delivered_on,
                   SUM(i.quantity * i.unit_price) AS order_total
            FROM orders AS o
            JOIN delivery_assignments AS d ON d.order_id = o.id
            JOIN order_items AS i ON i.order_id = o.id
            WHERE o.status = 'delivered' AND o.paid_at IS NOT NULL AND d.delivered_at IS NOT NULL
            GROUP BY o.id, d.delivered_at
        )
        SELECT delivered_on, establishment_id, COUNT(*) AS paid_orders, SUM(order_total) AS revenue
        FROM paid_orders
        GROUP BY delivered_on, establishment_id
    """)
    op.execute("""
        CREATE UNIQUE INDEX daily_establishment_sales_day_establishment_idx
        ON daily_establishment_sales (delivered_on, establishment_id)
    """)


def downgrade():
    op.execute("DROP MATERIALIZED VIEW daily_establishment_sales")
    op.execute("DROP VIEW courier_availability, order_summary")
