-- 1. Тип статуса заказа
DO $$
BEGIN
    CREATE TYPE order_status AS ENUM (
        'placed', 'awaiting_courier', 'courier_assigned', 'out_for_delivery', 'delivered', 'cancelled'
    );
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;

-- 2. Таблицы
CREATE TABLE IF NOT EXISTS customers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    first_name text NOT NULL,
    last_name text NOT NULL,
    phone text NOT NULL UNIQUE,
    email text UNIQUE,
    registered_at timestamptz NOT NULL DEFAULT now(),
    archived_at timestamptz
);

CREATE TABLE IF NOT EXISTS addresses (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    address_text text NOT NULL,
    x_m integer NOT NULL,
    y_m integer NOT NULL
);

CREATE TABLE IF NOT EXISTS customer_addresses (
    customer_id bigint NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    address_id bigint NOT NULL REFERENCES addresses(id) ON DELETE RESTRICT,
    label text,
    archived_at timestamptz,
    PRIMARY KEY (customer_id, address_id)
);

CREATE TABLE IF NOT EXISTS establishments (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    address_id bigint NOT NULL REFERENCES addresses(id) ON DELETE RESTRICT,
    name text NOT NULL,
    phone text NOT NULL UNIQUE,
    archived_at timestamptz
);

CREATE TABLE IF NOT EXISTS products (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    establishment_id bigint NOT NULL REFERENCES establishments(id) ON DELETE RESTRICT,
    name text NOT NULL,
    description text,
    current_price numeric(12,2) NOT NULL CHECK (current_price >= 0),
    archived_at timestamptz
);

CREATE TABLE IF NOT EXISTS sectors (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    grid_column integer NOT NULL,
    grid_row integer NOT NULL,
    UNIQUE (grid_column, grid_row)
);

CREATE TABLE IF NOT EXISTS vehicles (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    plate_number text NOT NULL UNIQUE,
    model text NOT NULL,
    load_capacity_kg numeric(10,2) NOT NULL CHECK (load_capacity_kg > 0)
);

CREATE TABLE IF NOT EXISTS couriers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sector_id bigint NOT NULL REFERENCES sectors(id) ON DELETE RESTRICT,
    vehicle_id bigint UNIQUE REFERENCES vehicles(id) ON DELETE SET NULL,
    first_name text NOT NULL,
    last_name text NOT NULL,
    phone text NOT NULL UNIQUE,
    on_shift boolean NOT NULL DEFAULT false,
    archived_at timestamptz,
    location_x_m integer,
    location_y_m integer,
    location_recorded_at timestamptz,
    CHECK (
        (location_x_m IS NULL AND location_y_m IS NULL AND location_recorded_at IS NULL)
        OR (location_x_m IS NOT NULL AND location_y_m IS NOT NULL AND location_recorded_at IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS orders (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id bigint NOT NULL,
    delivery_address_id bigint NOT NULL,
    establishment_id bigint NOT NULL REFERENCES establishments(id) ON DELETE RESTRICT,
    pickup_address_id bigint NOT NULL REFERENCES addresses(id) ON DELETE RESTRICT,
    sector_id bigint NOT NULL REFERENCES sectors(id) ON DELETE RESTRICT,
    status order_status NOT NULL DEFAULT 'placed',
    created_at timestamptz NOT NULL DEFAULT now(),
    ready_at timestamptz,
    paid_at timestamptz,
    FOREIGN KEY (customer_id, delivery_address_id)
        REFERENCES customer_addresses(customer_id, address_id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS order_items (
    order_id bigint NOT NULL REFERENCES orders(id) ON DELETE RESTRICT,
    product_id bigint NOT NULL REFERENCES products(id) ON DELETE RESTRICT,
    quantity integer NOT NULL CHECK (quantity > 0),
    unit_price numeric(12,2) NOT NULL CHECK (unit_price >= 0),
    PRIMARY KEY (order_id, product_id)
);

CREATE TABLE IF NOT EXISTS delivery_assignments (
    order_id bigint PRIMARY KEY REFERENCES orders(id) ON DELETE RESTRICT,
    courier_id bigint NOT NULL REFERENCES couriers(id) ON DELETE RESTRICT,
    assigned_at timestamptz NOT NULL DEFAULT now(),
    picked_up_at timestamptz,
    delivered_at timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_active_courier_delivery
    ON delivery_assignments(courier_id) WHERE delivered_at IS NULL;

CREATE TABLE IF NOT EXISTS order_status_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id bigint NOT NULL REFERENCES orders(id) ON DELETE RESTRICT,
    previous_status order_status,
    new_status order_status NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT now()
);

-- 3. Сетка 4x4 (ячейки 1500x1500 м, диапазон [-3000, 3000))
INSERT INTO sectors (grid_column, grid_row)
SELECT c, r FROM generate_series(-2, 1) AS c, generate_series(-2, 1) AS r
ON CONFLICT DO NOTHING;

-- 4. Демонстрационные записи для новой базы
DO $$
DECLARE
    customer bigint;
    address bigint;
    shop bigint;
BEGIN
    IF EXISTS (SELECT FROM customers) OR EXISTS (SELECT FROM establishments) THEN
        RETURN;
    END IF;

    INSERT INTO customers (first_name, last_name, phone)
    VALUES ('Иван', 'Петров', '+79001112233') RETURNING id INTO customer;
    INSERT INTO addresses (address_text, x_m, y_m)
    VALUES ('ул. Центральная, 1', 100, 100) RETURNING id INTO address;
    INSERT INTO customer_addresses (customer_id, address_id, label)
    VALUES (customer, address, 'Дом');
    INSERT INTO establishments (address_id, name, phone)
    VALUES (address, 'Пиццерия №1', '+79005556677') RETURNING id INTO shop;
    INSERT INTO products (establishment_id, name, current_price)
    VALUES (shop, 'Маргарита', 500.00);
    INSERT INTO couriers (
        sector_id, first_name, last_name, phone, on_shift,
        location_x_m, location_y_m, location_recorded_at
    )
    SELECT id, 'Алексей', 'Курьер', '+79007778899', true, 120, 120, now()
    FROM sectors WHERE grid_column = 0 AND grid_row = 0;
END $$;
