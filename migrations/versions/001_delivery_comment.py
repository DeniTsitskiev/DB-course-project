"""Добавить необязательный комментарий к доставке заказа.

Revision ID: 001_delivery_comment
Revises: None
"""

from pathlib import Path

from alembic import op

revision = "001_delivery_comment"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_comment text")
    sql = (Path(__file__).parents[1] / "functions_001_002.sql").read_text(encoding="utf-8")
    op.execute(sql.format(sector_filter=""))


def downgrade():
    # Удаление поля уничтожает сохранённые комментарии.
    op.execute("DROP FUNCTION public.create_order(bigint, bigint, bigint, jsonb, text)")
    op.execute("ALTER TABLE orders DROP COLUMN delivery_comment")
