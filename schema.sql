-- 1. Тип статуса заказа
DO $$ BEGIN CREATE TYPE order_status AS ENUM ( 'placed', 'awaiting_courier', 'courier_assigned', 'out_for_delivery', 'delivered', 'cancelled' ); EXCEPTION WHEN duplicate_object THEN NULL; END $$;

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
    is_active boolean NOT NULL DEFAULT true,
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

-- 4. Серверные функции бизнес-логики
CREATE OR REPLACE FUNCTION create_order(
    p_customer_id bigint,
    p_delivery_address_id bigint,
    p_establishment_id bigint,
    p_items jsonb
) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER AS $$ DECLARE v_x integer; v_y integer; v_sector_id bigint; v_pickup_id bigint; v_order_id bigint; v_item jsonb; v_price numeric(12,2); BEGIN SELECT a.x_m, a.y_m INTO v_x, v_y FROM customer_addresses ca JOIN addresses a ON a.id = ca.address_id WHERE ca.customer_id = p_customer_id AND ca.address_id = p_delivery_address_id; IF NOT FOUND THEN RAISE EXCEPTION 'Адрес не принадлежит клиенту'; END IF;      IF v_x < -3000 OR v_x >= 3000 OR v_y < -3000 OR v_y >= 3000 THEN RAISE EXCEPTION 'Адрес доставки вне зоны [-3000, 3000)'; END IF;      SELECT id INTO v_sector_id FROM sectors WHERE grid_column = floor(v_x / 1500.0)::int AND grid_row = floor(v_y / 1500.0)::int;      SELECT address_id INTO v_pickup_id FROM establishments WHERE id = p_establishment_id; IF NOT FOUND THEN RAISE EXCEPTION 'Заведение не найдено'; END IF;      INSERT INTO orders (customer_id, delivery_address_id, establishment_id, pickup_address_id, sector_id, status) VALUES (p_customer_id, p_delivery_address_id, p_establishment_id, v_pickup_id, v_sector_id, 'placed') RETURNING id INTO v_order_id;      FOR v_item IN SELECT * FROM jsonb_array_elements(p_items) LOOP SELECT current_price INTO v_price FROM products WHERE id = (v_item->>'product_id')::bigint AND establishment_id = p_establishment_id; IF NOT FOUND THEN RAISE EXCEPTION 'Товар не найден в меню заведения'; END IF; INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES (v_order_id, (v_item->>'product_id')::bigint, (v_item->>'quantity')::int, v_price); END LOOP;      INSERT INTO order_status_history (order_id, previous_status, new_status) VALUES (v_order_id, NULL, 'placed');      RETURN v_order_id; END $$;

CREATE OR REPLACE FUNCTION mark_order_ready(p_order_id bigint)
RETURNS TABLE(order_id bigint, status order_status, courier_id bigint)
LANGUAGE plpgsql SECURITY DEFINER AS $$ DECLARE v_order orders\%ROWTYPE; v_courier_id bigint; v_px integer; v_py integer; BEGIN SELECT * INTO v_order FROM orders WHERE id = p_order_id FOR UPDATE; IF NOT FOUND THEN RAISE EXCEPTION 'Заказ не найден'; END IF; IF v_order.status <> 'placed' THEN RAISE EXCEPTION 'Заказ не в статусе placed'; END IF;      SELECT x_m, y_m INTO v_px, v_py FROM addresses WHERE id = v_order.pickup_address_id;      SELECT c.id INTO v_courier_id FROM couriers c WHERE c.sector_id = v_order.sector_id AND c.on_shift = true AND c.archived_at IS NULL AND c.location_x_m IS NOT NULL AND NOT EXISTS ( SELECT 1 FROM delivery_assignments da WHERE da.courier_id = c.id AND da.delivered_at IS NULL ) ORDER BY ((c.location_x_m - v_px)^2 + (c.location_y_m - v_py)^2), c.id LIMIT 1 FOR UPDATE SKIP LOCKED;      IF v_courier_id IS NOT NULL THEN INSERT INTO delivery_assignments (order_id, courier_id) VALUES (p_order_id, v_courier_id); UPDATE orders SET status = 'courier_assigned', ready_at = now() WHERE id = p_order_id; INSERT INTO order_status_history (order_id, previous_status, new_status) VALUES (p_order_id, 'placed', 'courier_assigned'); RETURN QUERY SELECT p_order_id, 'courier_assigned'::order_status, v_courier_id; ELSE UPDATE orders SET status = 'awaiting_courier', ready_at = now() WHERE id = p_order_id; INSERT INTO order_status_history (order_id, previous_status, new_status) VALUES (p_order_id, 'placed', 'awaiting_courier'); RETURN QUERY SELECT p_order_id, 'awaiting_courier'::order_status, NULL::bigint; END IF; END $$;

CREATE OR REPLACE FUNCTION advance_delivery(p_order_id bigint, p_courier_id bigint, p_action text)
RETURNS TABLE(order_id bigint, status order_status)
LANGUAGE plpgsql SECURITY DEFINER AS $$ DECLARE v_da delivery_assignments\%ROWTYPE; v_old order_status; BEGIN SELECT * INTO v_da FROM delivery_assignments WHERE delivery_assignments.order_id = p_order_id FOR UPDATE; IF NOT FOUND OR v_da.courier_id <> p_courier_id THEN RAISE EXCEPTION 'Курьер не назначен на этот заказ'; END IF; SELECT orders.status INTO v_old FROM orders WHERE id = p_order_id FOR UPDATE;      IF p_action = 'pickup' AND v_old = 'courier_assigned' THEN UPDATE delivery_assignments SET picked_up_at = now() WHERE delivery_assignments.order_id = p_order_id; UPDATE orders SET status = 'out_for_delivery' WHERE id = p_order_id; INSERT INTO order_status_history (order_id, previous_status, new_status) VALUES (p_order_id, v_old, 'out_for_delivery'); RETURN QUERY SELECT p_order_id, 'out_for_delivery'::order_status; ELSIF p_action = 'deliver' AND v_old = 'out_for_delivery' THEN UPDATE delivery_assignments SET delivered_at = now() WHERE delivery_assignments.order_id = p_order_id; UPDATE orders SET status = 'delivered' WHERE id = p_order_id; INSERT INTO order_status_history (order_id, previous_status, new_status) VALUES (p_order_id, v_old, 'delivered'); RETURN QUERY SELECT p_order_id, 'delivered'::order_status; ELSE RAISE EXCEPTION 'Недопустимый переход статуса'; END IF; END $$;

CREATE OR REPLACE FUNCTION mark_order_paid(p_order_id bigint)
RETURNS TABLE(order_id bigint, paid_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER AS $$ BEGIN RETURN QUERY UPDATE orders SET paid_at = COALESCE(orders.paid_at, now()) WHERE id = p_order_id RETURNING id, orders.paid_at; END $$;

CREATE OR REPLACE FUNCTION cancel_order(p_order_id bigint, p_customer_id bigint)
RETURNS TABLE(order_id bigint, status order_status)
LANGUAGE plpgsql SECURITY DEFINER AS $$ DECLARE v_order orders\%ROWTYPE; BEGIN SELECT * INTO v_order FROM orders WHERE id = p_order_id FOR UPDATE; IF NOT FOUND OR v_order.customer_id <> p_customer_id THEN RAISE EXCEPTION 'Заказ не найден или не принадлежит клиенту'; END IF; IF v_order.status NOT IN ('placed', 'awaiting_courier') THEN RAISE EXCEPTION 'Нельзя отменить заказ в текущем статусе'; END IF; UPDATE orders SET status = 'cancelled' WHERE id = p_order_id; INSERT INTO order_status_history (order_id, previous_status, new_status) VALUES (p_order_id, v_order.status, 'cancelled'); RETURN QUERY SELECT p_order_id, 'cancelled'::order_status; END $$;

-- 5. Роль приложения с ограниченными правами
DO $$ BEGIN CREATE ROLE delivery_app LOGIN PASSWORD 'app_secret'; EXCEPTION WHEN duplicate_object THEN NULL; END $$;

GRANT USAGE ON SCHEMA public TO delivery_app;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO delivery_app;
GRANT INSERT, UPDATE ON customers, addresses, customer_addresses, establishments, products, vehicles, couriers TO delivery_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO delivery_app;
GRANT EXECUTE ON FUNCTION create_order, mark_order_ready, advance_delivery, mark_order_paid, cancel_order TO delivery_app;

-- 6. Тестовые данные (id=1 для клиентов, адресов, заведений, товаров)
INSERT INTO customers (first_name, last_name, phone) VALUES ('Иван', 'Петров', '+79001112233') ON CONFLICT DO NOTHING;
INSERT INTO addresses (address_text, x_m, y_m) VALUES ('ул. Центральная, 1', 100, 100) ON CONFLICT DO NOTHING;
INSERT INTO customer_addresses (customer_id, address_id, label) VALUES (1, 1, 'Дом') ON CONFLICT DO NOTHING;
INSERT INTO establishments (address_id, name, phone) VALUES (1, 'Пиццерия №1', '+79005556677') ON CONFLICT DO NOTHING;
INSERT INTO products (establishment_id, name, current_price) VALUES (1, 'Маргарита', 500.00) ON CONFLICT DO NOTHING;
INSERT INTO couriers (sector_id, first_name, last_name, phone, on_shift, location_x_m, location_y_m, location_recorded_at)
SELECT id, 'Алексей', 'Курьер', '+79007778899', true, 120, 120, now()
FROM sectors WHERE grid_column = 0 AND grid_row = 0 LIMIT 1
ON CONFLICT DO NOTHING;
