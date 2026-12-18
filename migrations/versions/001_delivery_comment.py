"""Добавить необязательный комментарий к доставке заказа.

Revision ID: 001_delivery_comment
Revises: None
"""

from alembic import op

revision = "001_delivery_comment"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_comment text")


def downgrade():
    op.execute("ALTER TABLE orders DROP COLUMN delivery_comment")
