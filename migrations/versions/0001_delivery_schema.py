"""Create the delivery schema and its initial sector grid."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TYPE order_status AS ENUM (
            'placed', 'awaiting_courier', 'courier_assigned',
            'out_for_delivery', 'delivered', 'cancelled'
        )
    """)
    op.execute("""
        CREATE TABLE sectors (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            grid_column integer NOT NULL,
            grid_row integer NOT NULL,
            UNIQUE (grid_column, grid_row)
        )
    """)
    op.execute("""
        INSERT INTO sectors (grid_column, grid_row)
        SELECT grid_column, grid_row
        FROM generate_series(-2, 1) AS cols(grid_column)
        CROSS JOIN generate_series(-2, 1) AS rows(grid_row)
        ORDER BY grid_column, grid_row
    """)
    op.execute("""
        CREATE TABLE addresses (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            address_text text NOT NULL CHECK (btrim(address_text) <> ''),
            x_m integer NOT NULL,
            y_m integer NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE customers (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            first_name text NOT NULL CHECK (btrim(first_name) <> ''),
            last_name text NOT NULL CHECK (btrim(last_name) <> ''),
            phone text NOT NULL UNIQUE CHECK (btrim(phone) <> ''),
            email text CHECK (btrim(email) <> ''),
            registered_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            archived_at timestamptz
        )
    """)
    op.execute("CREATE UNIQUE INDEX customers_email_key ON customers (lower(email))")
    op.execute("""
        CREATE TABLE customer_addresses (
            customer_id bigint NOT NULL REFERENCES customers(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            address_id bigint NOT NULL REFERENCES addresses(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            label text CHECK (btrim(label) <> ''),
            archived_at timestamptz,
            PRIMARY KEY (customer_id, address_id)
        )
    """)
    op.execute("""
        CREATE TABLE establishments (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            address_id bigint NOT NULL REFERENCES addresses(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            name text NOT NULL CHECK (btrim(name) <> ''),
            phone text NOT NULL UNIQUE CHECK (btrim(phone) <> ''),
            archived_at timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE vehicles (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            plate_number text NOT NULL CHECK (btrim(plate_number) <> ''),
            model text NOT NULL CHECK (btrim(model) <> ''),
            load_capacity_kg numeric(10, 2) NOT NULL
                CHECK (load_capacity_kg > 0 AND load_capacity_kg <> 'NaN'::numeric)
        )
    """)
    op.execute("CREATE UNIQUE INDEX vehicles_plate_number_key ON vehicles (upper(plate_number))")
    op.execute("""
        CREATE TABLE couriers (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            sector_id bigint NOT NULL REFERENCES sectors(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            vehicle_id bigint UNIQUE REFERENCES vehicles(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            first_name text NOT NULL CHECK (btrim(first_name) <> ''),
            last_name text NOT NULL CHECK (btrim(last_name) <> ''),
            phone text NOT NULL UNIQUE CHECK (btrim(phone) <> ''),
            on_shift boolean NOT NULL DEFAULT false,
            archived_at timestamptz,
            CONSTRAINT courier_archive_off_shift CHECK (archived_at IS NULL OR NOT on_shift)
        )
    """)
    op.execute("""
        CREATE TABLE products (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            establishment_id bigint NOT NULL REFERENCES establishments(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            name text NOT NULL CHECK (btrim(name) <> ''),
            description text,
            current_price numeric(12, 2) NOT NULL
                CHECK (current_price >= 0 AND current_price <> 'NaN'::numeric),
            archived_at timestamptz
        )
    """)
    op.execute("""
        CREATE TABLE orders (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            customer_id bigint NOT NULL,
            delivery_address_id bigint NOT NULL,
            establishment_id bigint NOT NULL REFERENCES establishments(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            pickup_address_id bigint NOT NULL REFERENCES addresses(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            sector_id bigint NOT NULL REFERENCES sectors(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            status order_status NOT NULL DEFAULT 'placed',
            created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            ready_at timestamptz,
            paid_at timestamptz,
            CONSTRAINT order_customer_address_fk
                FOREIGN KEY (customer_id, delivery_address_id)
                REFERENCES customer_addresses(customer_id, address_id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            CONSTRAINT order_ready_after_creation CHECK (ready_at >= created_at),
            CONSTRAINT order_paid_after_creation CHECK (paid_at >= created_at),
            CONSTRAINT order_status_matches_readiness CHECK (
                status = 'cancelled' OR (status = 'placed') = (ready_at IS NULL)
            )
        )
    """)
    op.execute("""
        CREATE TABLE order_items (
            order_id bigint NOT NULL REFERENCES orders(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            product_id bigint NOT NULL REFERENCES products(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            quantity integer NOT NULL CHECK (quantity > 0),
            unit_price numeric(12, 2) NOT NULL
                CHECK (unit_price >= 0 AND unit_price <> 'NaN'::numeric),
            PRIMARY KEY (order_id, product_id)
        )
    """)
    op.execute("""
        CREATE TABLE delivery_assignments (
            order_id bigint PRIMARY KEY REFERENCES orders(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            courier_id bigint NOT NULL REFERENCES couriers(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            assigned_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            picked_up_at timestamptz,
            delivered_at timestamptz,
            CONSTRAINT delivery_pickup_after_assignment CHECK (picked_up_at >= assigned_at),
            CONSTRAINT delivery_completion_after_pickup CHECK (
                delivered_at IS NULL OR (picked_up_at IS NOT NULL AND delivered_at >= picked_up_at)
            )
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX deliveries_one_active_per_courier_idx
        ON delivery_assignments (courier_id)
        WHERE delivered_at IS NULL
    """)
    op.execute("""
        CREATE TABLE order_status_history (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            order_id bigint NOT NULL REFERENCES orders(id)
                ON DELETE RESTRICT ON UPDATE RESTRICT,
            previous_status order_status,
            new_status order_status NOT NULL,
            changed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT order_history_transition CHECK (
                previous_status IS DISTINCT FROM new_status
                AND (previous_status IS NULL) = (new_status = 'placed')
            )
        )
    """)


def downgrade():
    op.execute("""
        DROP TABLE
            order_status_history, delivery_assignments, order_items, orders,
            products, couriers, vehicles, establishments, customer_addresses,
            customers, addresses, sectors
    """)
    op.execute("DROP TYPE order_status")
