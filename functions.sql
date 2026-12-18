-- Выбирает первый доступный заказ из очереди сектора и ищет ближайшего свободного курьера.
CREATE OR REPLACE FUNCTION dispatch_next_order(p_sector_id bigint)
RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_order orders%ROWTYPE;
    v_courier_id bigint;
    v_x integer;
    v_y integer;
BEGIN
    SELECT * INTO v_order
    FROM orders
    WHERE sector_id = p_sector_id AND status = 'awaiting_courier'
    ORDER BY ready_at, id
    LIMIT 1 FOR UPDATE SKIP LOCKED;

    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    SELECT x_m, y_m INTO v_x, v_y
    FROM addresses WHERE id = v_order.pickup_address_id;

    SELECT c.id INTO v_courier_id
    FROM couriers c
    WHERE c.sector_id = p_sector_id
      AND c.on_shift = true
      AND c.archived_at IS NULL
      AND c.location_x_m IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM delivery_assignments da
          WHERE da.courier_id = c.id AND da.delivered_at IS NULL
      )
    ORDER BY ((c.location_x_m::bigint - v_x)^2 + (c.location_y_m::bigint - v_y)^2), c.id
    LIMIT 1 FOR UPDATE SKIP LOCKED;

    IF v_courier_id IS NULL THEN
        RETURN NULL;
    END IF;

    INSERT INTO delivery_assignments (order_id, courier_id)
    VALUES (v_order.id, v_courier_id);
    UPDATE orders SET status = 'courier_assigned' WHERE id = v_order.id;
    RETURN v_order.id;
END $$;

-- Проверяет адрес, сектор и заведение, создаёт заказ и сохраняет позиции по текущим ценам.
CREATE OR REPLACE FUNCTION create_order(
    p_customer_id bigint, p_delivery_address_id bigint,
    p_establishment_id bigint, p_items jsonb
) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_x integer;
    v_y integer;
    v_sector_id bigint;
    v_pickup_id bigint;
    v_order_id bigint;
    v_item jsonb;
    v_price numeric;
BEGIN
    IF jsonb_typeof(p_items) IS DISTINCT FROM 'array' OR p_items = '[]'::jsonb THEN
        RAISE EXCEPTION 'Заказ должен содержать хотя бы один товар';
    END IF;

    SELECT a.x_m, a.y_m INTO v_x, v_y
    FROM customer_addresses ca
    JOIN customers c ON c.id = ca.customer_id
    JOIN addresses a ON a.id = ca.address_id
    WHERE ca.customer_id = p_customer_id AND ca.address_id = p_delivery_address_id
      AND ca.archived_at IS NULL AND c.archived_at IS NULL
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Клиент или сохранённый адрес недоступен';
    END IF;
    IF v_x < -3000 OR v_x >= 3000 OR v_y < -3000 OR v_y >= 3000 THEN
        RAISE EXCEPTION 'Адрес доставки вне зоны [-3000, 3000)';
    END IF;

    SELECT id INTO v_sector_id FROM sectors
    WHERE grid_column = floor(v_x / 1500.0)::int
      AND grid_row = floor(v_y / 1500.0)::int
      AND is_active
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Сектор доставки неактивен или не найден';
    END IF;

    SELECT address_id INTO v_pickup_id FROM establishments
    WHERE id = p_establishment_id AND archived_at IS NULL FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Заведение недоступно';
    END IF;

    INSERT INTO orders (
        customer_id, delivery_address_id, establishment_id, pickup_address_id, sector_id
    ) VALUES (
        p_customer_id, p_delivery_address_id, p_establishment_id, v_pickup_id, v_sector_id
    ) RETURNING id INTO v_order_id;

    FOR v_item IN SELECT * FROM jsonb_array_elements(p_items) LOOP
        SELECT current_price INTO v_price FROM products
        WHERE id = (v_item->>'product_id')::bigint
          AND archived_at IS NULL FOR SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Товар недоступен';
        END IF;
        INSERT INTO order_items (order_id, product_id, quantity, unit_price)
        VALUES (v_order_id, (v_item->>'product_id')::bigint,
                (v_item->>'quantity')::int, v_price);
    END LOOP;
    RETURN v_order_id;
END $$;

-- Назначает ближайшего свободного курьера или переводит готовый заказ в очередь ожидания.
CREATE OR REPLACE FUNCTION mark_order_ready(p_order_id bigint)
RETURNS TABLE(order_id bigint, status order_status, courier_id bigint)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_order orders%ROWTYPE;
    v_courier_id bigint;
    v_status order_status;
BEGIN
    SELECT * INTO v_order FROM orders WHERE id = p_order_id FOR UPDATE;
    IF NOT FOUND OR v_order.status <> 'placed' THEN
        RAISE EXCEPTION 'Заказ не найден или не в статусе placed';
    END IF;

    SELECT c.id INTO v_courier_id FROM couriers c
    JOIN addresses a ON a.id = v_order.pickup_address_id
    WHERE c.sector_id = v_order.sector_id AND c.on_shift
      AND c.archived_at IS NULL AND c.location_x_m IS NOT NULL
      AND NOT EXISTS (
          SELECT FROM delivery_assignments da
          WHERE da.courier_id = c.id AND da.delivered_at IS NULL
      )
    ORDER BY (c.location_x_m::bigint - a.x_m)^2 + (c.location_y_m::bigint - a.y_m)^2, c.id
    LIMIT 1 FOR UPDATE OF c SKIP LOCKED;

    IF FOUND THEN
        INSERT INTO delivery_assignments (order_id, courier_id) VALUES (p_order_id, v_courier_id);
        v_status := 'courier_assigned';
    ELSE
        v_status := 'awaiting_courier';
    END IF;
    UPDATE orders SET status = v_status, ready_at = now() WHERE id = p_order_id;
    RETURN QUERY SELECT p_order_id, v_status, v_courier_id;
END $$;

-- Проверяет назначение курьера и порядок действий при заборе и вручении заказа.
CREATE OR REPLACE FUNCTION advance_delivery(p_order_id bigint, p_courier_id bigint, p_action text)
RETURNS TABLE(order_id bigint, status order_status)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_old order_status;
    v_new order_status;
BEGIN
    SELECT o.status INTO v_old FROM orders o
    JOIN delivery_assignments da ON da.order_id = o.id
    WHERE o.id = p_order_id AND da.courier_id = p_courier_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Курьер не назначен на этот заказ';
    END IF;
    IF p_action = 'pickup' AND v_old = 'courier_assigned' THEN
        UPDATE delivery_assignments da SET picked_up_at = now() WHERE da.order_id = p_order_id;
        v_new := 'out_for_delivery';
    ELSIF p_action = 'deliver' AND v_old = 'out_for_delivery' THEN
        UPDATE delivery_assignments da SET delivered_at = now() WHERE da.order_id = p_order_id;
        v_new := 'delivered';
    ELSE
        RAISE EXCEPTION 'Недопустимый переход статуса';
    END IF;
    UPDATE orders SET status = v_new WHERE id = p_order_id;
    RETURN QUERY SELECT p_order_id, v_new;
END $$;

-- Записывает время первой оплаты только для вручённого заказа.
CREATE OR REPLACE FUNCTION mark_order_paid(p_order_id bigint)
RETURNS TABLE(order_id bigint, paid_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    RETURN QUERY UPDATE orders o SET paid_at = COALESCE(o.paid_at, now())
    WHERE o.id = p_order_id AND o.status = 'delivered' RETURNING o.id, o.paid_at;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Оплатить можно только вручённый заказ';
    END IF;
END $$;

-- Проверяет владельца заказа и разрешает отмену до назначения курьера.
CREATE OR REPLACE FUNCTION cancel_order(p_order_id bigint, p_customer_id bigint)
RETURNS TABLE(order_id bigint, status order_status)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_old order_status;
BEGIN
    SELECT o.status INTO v_old FROM orders o
    WHERE o.id = p_order_id AND o.customer_id = p_customer_id FOR UPDATE;
    IF NOT FOUND OR v_old NOT IN ('placed', 'awaiting_courier') THEN
        RAISE EXCEPTION 'Заказ недоступен для отмены';
    END IF;
    UPDATE orders SET status = 'cancelled' WHERE id = p_order_id;
    RETURN QUERY SELECT p_order_id, 'cancelled'::order_status;
END $$;

-- Вызывает основную функцию оформления заказа и добавляет комментарий к доставке.
CREATE OR REPLACE FUNCTION public.create_order(
    p_customer_id bigint,
    p_delivery_address_id bigint,
    p_establishment_id bigint,
    p_items jsonb,
    p_delivery_comment text
) RETURNS bigint LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    v_order_id bigint;
BEGIN
    v_order_id := public.create_order(
        p_customer_id, p_delivery_address_id, p_establishment_id, p_items
    );
    UPDATE public.orders SET delivery_comment = p_delivery_comment WHERE id = v_order_id;
    RETURN v_order_id;
END $$;

REVOKE EXECUTE ON FUNCTION create_order(bigint, bigint, bigint, jsonb),
    create_order(bigint, bigint, bigint, jsonb, text), mark_order_ready,
    dispatch_next_order, advance_delivery, mark_order_paid, cancel_order FROM PUBLIC;
GRANT EXECUTE ON FUNCTION create_order(bigint, bigint, bigint, jsonb),
    create_order(bigint, bigint, bigint, jsonb, text), mark_order_ready,
    dispatch_next_order, advance_delivery, mark_order_paid, cancel_order TO delivery_app;

GRANT USAGE ON SCHEMA public TO delivery_app;
REVOKE ALL ON alembic_version FROM delivery_app;
GRANT SELECT ON customers, addresses, customer_addresses, establishments, products,
    sectors, vehicles, couriers, orders, order_items, order_status_history,
    delivery_assignments TO delivery_app;
REVOKE INSERT, UPDATE ON customers, addresses, customer_addresses, establishments,
    products, vehicles, couriers FROM delivery_app;
-- Курьеров создаёт владелец при загрузке данных. Приложение управляет сменой и транспортом.
GRANT INSERT ON customers, addresses, customer_addresses, establishments,
    products, vehicles TO delivery_app;
GRANT UPDATE (first_name, last_name, phone, email, archived_at) ON customers TO delivery_app;
GRANT UPDATE (label) ON customer_addresses TO delivery_app;
GRANT UPDATE (current_price, archived_at) ON products TO delivery_app;
GRANT UPDATE (on_shift, location_x_m, location_y_m, location_recorded_at, vehicle_id)
    ON couriers TO delivery_app;
