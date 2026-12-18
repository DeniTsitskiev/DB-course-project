"""Ускорить чтение истории статусов и выборку активных заказов."""
from alembic import op

revision = "003_order_indexes"
down_revision = "002_active_sector"


def upgrade():
    # История одного заказа в порядке событий, включая совпадающие даты.
    op.create_index("idx_history_order_time", "order_status_history",
                    ["order_id", "changed_at", "id"])
    # Условие совпадает с запросом активных заказов в analytics.sql.
    op.execute("""
        CREATE INDEX idx_orders_active ON orders (created_at, id)
        WHERE status NOT IN ('delivered', 'cancelled')
    """)


def downgrade():
    op.drop_index("idx_orders_active", table_name="orders")
    op.drop_index("idx_history_order_time", table_name="order_status_history")
