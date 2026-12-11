CREATE FUNCTION create_order(
    p_customer_id bigint,
    p_delivery_address_id bigint,
    p_establishment_id bigint,
    p_items jsonb
) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    created_order_id bigint;
BEGIN
    IF jsonb_typeof(p_items) IS DISTINCT FROM 'array' THEN
        RAISE EXCEPTION 'Order items must be a JSON array' USING ERRCODE = '22023';
    END IF;
    IF jsonb_array_length(p_items) = 0 THEN
        RAISE EXCEPTION 'An order must contain at least one item' USING ERRCODE = '23514';
    END IF;

    INSERT INTO orders (customer_id, delivery_address_id, establishment_id)
    VALUES (p_customer_id, p_delivery_address_id, p_establishment_id)
    RETURNING id INTO created_order_id;

    INSERT INTO order_items (order_id, product_id, quantity)
    SELECT created_order_id, item.product_id, item.quantity
    FROM jsonb_to_recordset(p_items) AS item(product_id bigint, quantity integer)
    ORDER BY item.product_id;

    RETURN created_order_id;
END;
$$;

CREATE FUNCTION assign_courier(p_order_id bigint) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    waiting_order orders%ROWTYPE;
    pickup addresses%ROWTYPE;
    candidate_id bigint;
    conflict_constraint text;
BEGIN
    SELECT * INTO waiting_order FROM orders WHERE id = p_order_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Order % does not exist', p_order_id USING ERRCODE = 'P0002';
    END IF;
    IF waiting_order.status IN ('courier_assigned', 'out_for_delivery', 'delivered') THEN
        SELECT courier_id INTO candidate_id FROM delivery_assignments WHERE order_id = p_order_id;
        RETURN candidate_id;
    END IF;
    IF waiting_order.status <> 'awaiting_courier' THEN
        RAISE EXCEPTION 'Order % is not awaiting a courier', p_order_id USING ERRCODE = '23514';
    END IF;

    SELECT * INTO STRICT pickup FROM addresses WHERE id = waiting_order.pickup_address_id;
    FOR candidate_id IN
        SELECT c.id
        FROM couriers AS c
        WHERE c.sector_id = waiting_order.sector_id AND c.on_shift
          AND c.archived_at IS NULL AND c.location_recorded_at IS NOT NULL
          AND NOT EXISTS (
              SELECT FROM delivery_assignments AS d
              WHERE d.courier_id = c.id AND d.delivered_at IS NULL
          )
        ORDER BY (c.location_x_m::numeric - pickup.x_m) ^ 2
               + (c.location_y_m::numeric - pickup.y_m) ^ 2, c.id
    LOOP
        -- Each failed attempt rolls back its reservation and releases the courier lock.
        BEGIN
            INSERT INTO delivery_assignments (order_id, courier_id, assigned_at)
            VALUES (p_order_id, candidate_id, NULL);
        EXCEPTION
            WHEN SQLSTATE 'P2001' THEN
                CONTINUE;
            WHEN unique_violation THEN
                GET STACKED DIAGNOSTICS conflict_constraint = CONSTRAINT_NAME;
                IF conflict_constraint <> 'deliveries_one_active_per_courier_idx' THEN
                    RAISE;
                END IF;
                CONTINUE;
        END;

        UPDATE orders SET status = 'courier_assigned' WHERE id = p_order_id;
        RETURN candidate_id;
    END LOOP;
    RETURN NULL;
END;
$$;

CREATE FUNCTION mark_order_ready(p_order_id bigint) RETURNS bigint
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE orders SET status = 'awaiting_courier' WHERE id = p_order_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Order % does not exist', p_order_id USING ERRCODE = 'P0002';
    END IF;
    RETURN assign_courier(p_order_id);
END;
$$;

CREATE FUNCTION cancel_order(p_order_id bigint, p_customer_id bigint) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    UPDATE orders SET status = 'cancelled' WHERE id = p_order_id AND customer_id = p_customer_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'No order % for customer %', p_order_id, p_customer_id
            USING ERRCODE = 'P0002';
    END IF;
END;
$$;

CREATE FUNCTION advance_delivery(
    p_order_id bigint, p_courier_id bigint, p_status order_status
) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    order_sector bigint;
    event_time timestamptz;
BEGIN
    IF p_status IS NULL OR p_status NOT IN ('out_for_delivery', 'delivered') THEN
        RAISE EXCEPTION 'Choose pickup or completion' USING ERRCODE = '22023';
    END IF;
    SELECT sector_id INTO order_sector FROM orders WHERE id = p_order_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Order % does not exist', p_order_id USING ERRCODE = 'P0002';
    END IF;

    event_time := clock_timestamp();
    UPDATE delivery_assignments
    SET picked_up_at = CASE WHEN p_status = 'out_for_delivery' THEN event_time ELSE picked_up_at END,
        delivered_at = CASE WHEN p_status = 'delivered' THEN event_time ELSE delivered_at END
    WHERE order_id = p_order_id AND courier_id = p_courier_id AND delivered_at IS NULL;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Courier % has no active assignment for order %', p_courier_id, p_order_id
            USING ERRCODE = 'P0002';
    END IF;

    UPDATE orders SET status = p_status WHERE id = p_order_id;
    RETURN order_sector;
END;
$$;

CREATE FUNCTION dispatch_next_order(p_sector_id bigint) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    waiting_order_id bigint;
BEGIN
    SELECT id INTO waiting_order_id
    FROM orders
    WHERE sector_id = p_sector_id AND status = 'awaiting_courier'
    ORDER BY ready_at, id
    LIMIT 1 FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF assign_courier(waiting_order_id) IS NULL THEN
        RETURN NULL;
    END IF;
    RETURN waiting_order_id;
END;
$$;
