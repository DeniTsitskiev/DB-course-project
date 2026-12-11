"""Add guarded delivery operations, status history, and audit."""

from pathlib import Path

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

SQL_DIR = Path(__file__).resolve().parents[1] / "sql"


def run_sql(filename):
    script = (SQL_DIR / filename).read_text(encoding="utf-8").strip()
    if op.get_context().as_sql:
        op.execute(script)
    else:
        # Psycopg accepts a batch of SQL statements when no parameters are sent.
        op.get_bind().exec_driver_sql(script, execution_options={"no_parameters": True})


def upgrade():
    run_sql("0003_integrity.sql")
    run_sql("0003_operations.sql")


def downgrade():
    run_sql("0003_downgrade.sql")
