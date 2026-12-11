CREATE TABLE audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entity_name text NOT NULL CHECK (entity_name IN ('orders', 'products')),
    entity_id bigint NOT NULL,
    operation text NOT NULL CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE')),
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    old_data jsonb,
    new_data jsonb,
    CHECK ((operation = 'INSERT') = (old_data IS NULL)),
    CHECK ((operation = 'DELETE') = (new_data IS NULL))
);

CREATE FUNCTION audit_entity_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO audit_log (entity_name, entity_id, operation, new_data)
        VALUES (TG_TABLE_NAME, NEW.id, TG_OP, to_jsonb(NEW));
    ELSIF TG_OP = 'DELETE' THEN
        INSERT INTO audit_log (entity_name, entity_id, operation, old_data)
        VALUES (TG_TABLE_NAME, OLD.id, TG_OP, to_jsonb(OLD));
    ELSIF OLD IS DISTINCT FROM NEW THEN
        INSERT INTO audit_log (entity_name, entity_id, operation, old_data, new_data)
        VALUES (TG_TABLE_NAME, NEW.id, TG_OP, to_jsonb(OLD), to_jsonb(NEW));
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION guard_order() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    address_x integer;
    address_y integer;
    resolved_sector bigint;
    resolved_pickup bigint;
    assignment delivery_assignments%ROWTYPE;
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'placed' THEN
            RAISE EXCEPTION 'A new order must be placed' USING ERRCODE = '23514';
        END IF;

        SELECT a.x_m, a.y_m INTO address_x, address_y
        FROM customer_addresses AS ca
        JOIN customers AS c ON c.id = ca.customer_id
        JOIN addresses AS a ON a.id = ca.address_id
        WHERE ca.customer_id = NEW.customer_id AND a.id = NEW.delivery_address_id
          AND ca.archived_at IS NULL AND c.archived_at IS NULL
        FOR SHARE OF ca, c, a;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Customer has no active delivery address with this ID'
                USING ERRCODE = '23514';
        END IF;

        SELECT id INTO resolved_sector
        FROM sectors
        WHERE grid_column = floor(address_x / 1500.0)
          AND grid_row = floor(address_y / 1500.0)
        FOR SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Delivery address is outside the service area'
                USING ERRCODE = '23514';
        END IF;

        SELECT e.address_id INTO resolved_pickup
        FROM establishments AS e
        JOIN addresses AS a ON a.id = e.address_id
        WHERE e.id = NEW.establishment_id AND e.archived_at IS NULL
        FOR SHARE OF e, a;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Establishment is unavailable' USING ERRCODE = '23514';
        END IF;

        IF (NEW.sector_id IS NOT NULL AND NEW.sector_id <> resolved_sector)
           OR (NEW.pickup_address_id IS NOT NULL AND NEW.pickup_address_id <> resolved_pickup) THEN
            RAISE EXCEPTION 'Order sector or pickup address contradicts the source data'
                USING ERRCODE = '23514';
        END IF;
        NEW.sector_id := resolved_sector;
        NEW.pickup_address_id := resolved_pickup;
        RETURN NEW;
    END IF;

    IF (NEW.customer_id, NEW.delivery_address_id, NEW.establishment_id,
        NEW.pickup_address_id, NEW.sector_id, NEW.created_at)
        IS DISTINCT FROM
       (OLD.customer_id, OLD.delivery_address_id, OLD.establishment_id,
        OLD.pickup_address_id, OLD.sector_id, OLD.created_at) THEN
        RAISE EXCEPTION 'An order retains its original addresses, sector and parties'
            USING ERRCODE = '23514';
    END IF;

    IF OLD.status = 'placed' AND NEW.status = 'awaiting_courier' THEN
        IF NOT EXISTS (SELECT FROM order_items WHERE order_id = NEW.id) THEN
            RAISE EXCEPTION 'An order must contain at least one item' USING ERRCODE = '23514';
        END IF;
        NEW.ready_at := COALESCE(NEW.ready_at, clock_timestamp());
    ELSIF NEW.ready_at IS DISTINCT FROM OLD.ready_at THEN
        RAISE EXCEPTION 'Only marking the order ready sets its readiness time'
            USING ERRCODE = '23514';
    END IF;

    IF NEW.status = OLD.status THEN
        RETURN NEW;
    END IF;

    IF ((OLD.status, NEW.status) IN (
        ('placed', 'awaiting_courier'), ('placed', 'cancelled'),
        ('awaiting_courier', 'cancelled')
    )) THEN
        RETURN NEW;
    END IF;

    SELECT * INTO assignment FROM delivery_assignments WHERE order_id = NEW.id;
    IF FOUND AND (
        (OLD.status = 'awaiting_courier' AND NEW.status = 'courier_assigned'
            AND assignment.picked_up_at IS NULL)
        OR (OLD.status = 'courier_assigned' AND NEW.status = 'out_for_delivery'
            AND assignment.picked_up_at IS NOT NULL AND assignment.delivered_at IS NULL)
        OR (OLD.status = 'out_for_delivery' AND NEW.status = 'delivered'
            AND assignment.delivered_at IS NOT NULL)
    ) THEN
        RETURN NEW;
    END IF;

    RAISE EXCEPTION 'Invalid order transition from % to %', OLD.status, NEW.status
        USING ERRCODE = '23514';
END;
$$;

CREATE FUNCTION record_order_status() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    event_time timestamptz;
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO order_status_history (order_id, new_status, changed_at)
        VALUES (NEW.id, NEW.status, NEW.created_at);
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        CASE NEW.status
            WHEN 'awaiting_courier' THEN event_time := NEW.ready_at;
            WHEN 'courier_assigned' THEN
                SELECT assigned_at INTO event_time FROM delivery_assignments WHERE order_id = NEW.id;
            WHEN 'out_for_delivery' THEN
                SELECT picked_up_at INTO event_time FROM delivery_assignments WHERE order_id = NEW.id;
            WHEN 'delivered' THEN
                SELECT delivered_at INTO event_time FROM delivery_assignments WHERE order_id = NEW.id;
            ELSE event_time := clock_timestamp();
        END CASE;
        INSERT INTO order_status_history (order_id, previous_status, new_status, changed_at)
        VALUES (NEW.id, OLD.status, NEW.status, event_time);
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION guard_order_item() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    order_establishment bigint;
    sale_price numeric(12, 2);
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Ordered items are immutable' USING ERRCODE = '23514';
    END IF;

    SELECT establishment_id INTO order_establishment
    FROM orders
    WHERE id = NEW.order_id AND status = 'placed'
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Items can only be recorded for a placed order' USING ERRCODE = '23514';
    END IF;

    SELECT current_price INTO sale_price
    FROM products
    WHERE id = NEW.product_id AND establishment_id = order_establishment
      AND archived_at IS NULL
    FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Product % is unavailable in the order establishment', NEW.product_id
            USING ERRCODE = '23514';
    END IF;

    IF NEW.unit_price IS NOT NULL AND NEW.unit_price <> sale_price THEN
        RAISE EXCEPTION 'An item must record the agreed catalogue price' USING ERRCODE = '23514';
    END IF;
    NEW.unit_price := sale_price;
    RETURN NEW;
END;
$$;

CREATE FUNCTION require_order_items() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM order_items WHERE order_id = NEW.id) THEN
        RAISE EXCEPTION 'An order must contain at least one item' USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION guard_order_reference() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'addresses' THEN
        IF EXISTS (
            SELECT FROM orders WHERE pickup_address_id = OLD.id OR delivery_address_id = OLD.id
        ) THEN
            RAISE EXCEPTION 'Create a new address instead of editing an address used by an order'
                USING ERRCODE = '23514';
        END IF;
    ELSIF TG_TABLE_NAME = 'products' THEN
        RAISE EXCEPTION 'A catalogue item belongs to its original establishment'
            USING ERRCODE = '23514';
    ELSE
        RAISE EXCEPTION 'A generated sector retains its grid coordinates'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION guard_delivery_assignment() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    waiting_order orders%ROWTYPE;
    candidate couriers%ROWTYPE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'A delivery assignment is part of the order history'
            USING ERRCODE = '23514';
    ELSIF TG_OP = 'UPDATE' THEN
        IF (NEW.order_id, NEW.courier_id, NEW.assigned_at)
           IS DISTINCT FROM (OLD.order_id, OLD.courier_id, OLD.assigned_at)
           OR (OLD.picked_up_at IS NOT NULL AND NEW.picked_up_at IS DISTINCT FROM OLD.picked_up_at)
           OR (OLD.delivered_at IS NOT NULL AND NEW.delivered_at IS DISTINCT FROM OLD.delivered_at) THEN
            RAISE EXCEPTION 'An assignment retains its courier and recorded times'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    SELECT * INTO waiting_order FROM orders WHERE id = NEW.order_id FOR UPDATE;
    IF NOT FOUND OR waiting_order.status <> 'awaiting_courier'
       OR NEW.picked_up_at IS NOT NULL OR NEW.delivered_at IS NOT NULL THEN
        RAISE EXCEPTION 'Only an order awaiting a courier can receive a new assignment'
            USING ERRCODE = '23514';
    END IF;

    SELECT * INTO candidate FROM couriers WHERE id = NEW.courier_id FOR NO KEY UPDATE;
    IF NOT FOUND OR candidate.sector_id <> waiting_order.sector_id OR NOT candidate.on_shift
       OR candidate.archived_at IS NOT NULL OR candidate.location_recorded_at IS NULL THEN
        RAISE EXCEPTION 'Courier % is unavailable for order %', NEW.courier_id, NEW.order_id
            USING ERRCODE = 'P2001';
    END IF;

    IF NEW.assigned_at IS NULL THEN
        NEW.assigned_at := clock_timestamp();
    END IF;
    IF NEW.assigned_at < waiting_order.ready_at THEN
        RAISE EXCEPTION 'An assignment cannot precede order readiness' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION check_delivery_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    -- Use final row data because a transaction can record multiple transitions.
    IF NOT EXISTS (
        SELECT
        FROM delivery_assignments AS d
        JOIN orders AS o ON o.id = d.order_id
        WHERE d.order_id = NEW.order_id AND o.status = CASE
            WHEN d.delivered_at IS NOT NULL THEN 'delivered'::order_status
            WHEN d.picked_up_at IS NOT NULL THEN 'out_for_delivery'::order_status
            ELSE 'courier_assigned'::order_status
        END
    ) THEN
        RAISE EXCEPTION 'Order status and delivery assignment must change together'
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER orders_guard
BEFORE INSERT OR UPDATE ON orders
FOR EACH ROW EXECUTE FUNCTION guard_order();

CREATE TRIGGER orders_record_status
AFTER INSERT OR UPDATE OF status ON orders
FOR EACH ROW EXECUTE FUNCTION record_order_status();

CREATE CONSTRAINT TRIGGER orders_require_items
AFTER INSERT ON orders DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION require_order_items();

CREATE TRIGGER order_items_guard
BEFORE INSERT OR UPDATE OR DELETE ON order_items
FOR EACH ROW EXECUTE FUNCTION guard_order_item();

CREATE TRIGGER addresses_preserve_order_reference
BEFORE UPDATE OF address_text, x_m, y_m ON addresses
FOR EACH ROW WHEN (
    (OLD.address_text, OLD.x_m, OLD.y_m) IS DISTINCT FROM (NEW.address_text, NEW.x_m, NEW.y_m)
) EXECUTE FUNCTION guard_order_reference();

CREATE TRIGGER products_preserve_establishment
BEFORE UPDATE OF establishment_id ON products
FOR EACH ROW WHEN (OLD.establishment_id IS DISTINCT FROM NEW.establishment_id)
EXECUTE FUNCTION guard_order_reference();

CREATE TRIGGER sectors_preserve_grid
BEFORE UPDATE OF grid_column, grid_row ON sectors
FOR EACH ROW WHEN ((OLD.grid_column, OLD.grid_row) IS DISTINCT FROM (NEW.grid_column, NEW.grid_row))
EXECUTE FUNCTION guard_order_reference();

CREATE TRIGGER delivery_assignments_guard
BEFORE INSERT OR UPDATE OR DELETE ON delivery_assignments
FOR EACH ROW EXECUTE FUNCTION guard_delivery_assignment();

CREATE CONSTRAINT TRIGGER delivery_status_matches_assignment
AFTER INSERT OR UPDATE ON delivery_assignments DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW EXECUTE FUNCTION check_delivery_status();

CREATE TRIGGER orders_audit
AFTER INSERT OR UPDATE OR DELETE ON orders
FOR EACH ROW EXECUTE FUNCTION audit_entity_change();

CREATE TRIGGER products_audit
AFTER INSERT OR UPDATE OR DELETE ON products
FOR EACH ROW EXECUTE FUNCTION audit_entity_change();
