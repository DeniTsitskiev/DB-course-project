"""Record a courier's last known coordinates without changing existing rows."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE couriers
            ADD COLUMN location_x_m integer,
            ADD COLUMN location_y_m integer,
            ADD COLUMN location_recorded_at timestamptz,
            ADD CONSTRAINT courier_location_complete CHECK (
                num_nonnulls(location_x_m, location_y_m, location_recorded_at) IN (0, 3)
            )
    """)


def downgrade():
    op.execute("""
        ALTER TABLE couriers
            DROP CONSTRAINT courier_location_complete,
            DROP COLUMN location_recorded_at,
            DROP COLUMN location_y_m,
            DROP COLUMN location_x_m
    """)
