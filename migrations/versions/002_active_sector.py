"""Включить управление доступностью секторов."""
from pathlib import Path

from alembic import op

revision = "002_active_sector"
down_revision = "001_delivery_comment"

FUNCTIONS = (Path(__file__).parents[1] / "functions_001_002.sql").read_text(encoding="utf-8")


def upgrade():
    op.execute("ALTER TABLE sectors ADD COLUMN IF NOT EXISTS is_active boolean NOT NULL DEFAULT true")
    op.execute(FUNCTIONS.format(sector_filter="AND is_active"))


def downgrade():
    op.execute(FUNCTIONS.format(sector_filter=""))
    op.execute("ALTER TABLE sectors DROP COLUMN is_active")
