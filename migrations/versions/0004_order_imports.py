"""Keep source identifiers for repeatable order imports."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE imported_orders (
            source text NOT NULL CHECK (length(source) BETWEEN 1 AND 120),
            external_id text NOT NULL CHECK (length(external_id) BETWEEN 1 AND 120),
            order_id bigint NOT NULL UNIQUE REFERENCES orders(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
            imported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY (source, external_id)
        )
    """)


def downgrade():
    op.execute("DROP TABLE imported_orders")
