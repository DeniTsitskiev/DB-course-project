"""Включить управление доступностью секторов."""
from alembic import op

revision = "002_active_sector"
down_revision = "001_delivery_comment"


def upgrade():
    op.execute("ALTER TABLE sectors ADD COLUMN IF NOT EXISTS is_active boolean NOT NULL DEFAULT true")


def downgrade():
    op.execute("ALTER TABLE sectors DROP COLUMN is_active")
