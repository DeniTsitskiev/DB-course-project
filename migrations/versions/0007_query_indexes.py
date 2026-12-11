"""Index customer history, the dispatch queue, and completed deliveries."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE INDEX orders_customer_history_idx
        ON orders (customer_id, created_at DESC, id DESC)
    """)
    op.execute("""
        CREATE INDEX orders_dispatch_queue_idx
        ON orders (ready_at, id)
        WHERE status = 'awaiting_courier'
    """)
    op.execute("""
        CREATE INDEX deliveries_completed_date_idx
        ON delivery_assignments (delivered_at) INCLUDE (order_id)
        WHERE delivered_at IS NOT NULL
    """)


def downgrade():
    op.execute("DROP INDEX deliveries_completed_date_idx, orders_dispatch_queue_idx, orders_customer_history_idx")
