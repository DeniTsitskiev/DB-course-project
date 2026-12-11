-- Keep the emptiness check and the entire seed run in the same transaction.
LOCK TABLE addresses, customers, vehicles, couriers, sectors IN SHARE ROW EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (SELECT FROM addresses) OR EXISTS (SELECT FROM customers)
       OR EXISTS (SELECT FROM vehicles) OR EXISTS (SELECT FROM couriers) THEN
        RAISE EXCEPTION 'Seed requires an empty delivery database; use a separate database for each profile'
            USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (SELECT FROM sectors) THEN
        RAISE EXCEPTION 'Sector grid is empty' USING ERRCODE = '23514';
    END IF;
END;
$$;

CREATE TEMP TABLE seed_sectors ON COMMIT DROP AS
SELECT id, grid_column, grid_row, row_number() OVER (ORDER BY grid_column, grid_row) AS position
FROM sectors;

CREATE TEMP TABLE seed_sites ON COMMIT DROP AS
WITH site_numbers AS (
    SELECT 'customer' AS kind, n FROM seed_config, generate_series(1, customers) AS n
    UNION ALL
    SELECT 'secondary', n FROM seed_config, generate_series(1, customers / 4) AS n
    UNION ALL
    SELECT 'establishment', n FROM seed_config, generate_series(1, establishments) AS n
)
SELECT kind, n, s.id AS sector_id,
       format('Учебный город, ул. %s, д. %s', CASE kind
           WHEN 'customer' THEN 'Липовая'
           WHEN 'secondary' THEN 'Парковая'
           ELSE 'Торговая'
       END, n) AS address_text,
       s.grid_column * 1500 + (n * 137 + s.position * 23) % 1500 AS x_m,
       s.grid_row * 1500 + (n * 193 + s.position * 29) % 1500 AS y_m
FROM site_numbers
JOIN seed_sectors AS s ON s.position = 1 + (n - 1 +
    CASE kind WHEN 'secondary' THEN 5 WHEN 'establishment' THEN 3 ELSE 0 END
) % (SELECT count(*) FROM seed_sectors)
UNION ALL
SELECT 'outside', 1, NULL, 'Учебный город, дачный посёлок, д. 1',
       1500 * (SELECT max(grid_column) + 1 FROM seed_sectors), 0;

INSERT INTO addresses (address_text, x_m, y_m)
SELECT address_text, x_m, y_m FROM seed_sites ORDER BY kind, n;

ALTER TABLE seed_sites ADD COLUMN address_id bigint;
UPDATE seed_sites AS s SET address_id = a.id
FROM addresses AS a WHERE a.address_text = s.address_text;
ALTER TABLE seed_sites ADD PRIMARY KEY (kind, n);

INSERT INTO customers (first_name, last_name, phone, email, registered_at)
SELECT (ARRAY['Анна', 'Иван', 'Мария', 'Алексей', 'Елена', 'Сергей'])[1 + (n - 1) % 6],
       (ARRAY['Ким', 'Смирновых', 'Бондарь', 'Поповых', 'Коваль'])[1 + (n - 1) % 5],
       '+7999' || lpad(n::text, 7, '0'), format('customer%s@example.test', n),
       timestamptz '2026-12-01 20:00+00' - cfg.orders::bigint * cfg.order_spacing * interval '1 second'
           - (60 + n % 30) * interval '1 day'
FROM seed_sites CROSS JOIN seed_config AS cfg
WHERE kind = 'customer'
ORDER BY n;

CREATE TEMP TABLE seed_customers ON COMMIT DROP AS
SELECT s.n, c.id, s.address_id
FROM seed_sites AS s
JOIN customers AS c ON c.phone = '+7999' || lpad(s.n::text, 7, '0')
WHERE s.kind = 'customer';
ALTER TABLE seed_customers ADD PRIMARY KEY (n);

INSERT INTO customer_addresses (customer_id, address_id, label)
SELECT id, address_id, 'Дом' FROM seed_customers
UNION ALL
SELECT c.id, s.address_id, CASE s.kind WHEN 'secondary' THEN 'Работа' ELSE 'Дача' END
FROM seed_sites AS s
JOIN seed_customers AS c USING (n)
WHERE s.kind IN ('secondary', 'outside');

INSERT INTO establishments (address_id, name, phone)
SELECT address_id,
       format('%s %s', (ARRAY['Бистро Лист', 'Пекарня Зёрна', 'Кухня Двор',
                            'Кафе Печь', 'Лапшичная Север', 'Столовая Обед'])[1 + (n - 1) % 6], n),
       '+7998' || lpad(n::text, 7, '0')
FROM seed_sites
WHERE kind = 'establishment'
ORDER BY n;

CREATE TEMP TABLE seed_establishments ON COMMIT DROP AS
SELECT s.n, e.id
FROM seed_sites AS s
JOIN establishments AS e ON e.address_id = s.address_id
WHERE s.kind = 'establishment';
ALTER TABLE seed_establishments ADD PRIMARY KEY (n);

INSERT INTO products (establishment_id, name, description, current_price)
SELECT e.id,
       (ARRAY['Овощной салат', 'Куриный суп', 'Паста с грибами', 'Рис с овощами',
              'Сэндвич с индейкой', 'Чечевичный суп', 'Печёный картофель', 'Гречка с грибами',
              'Морс', 'Чай', 'Лимонад', 'Яблочный пирог'])[slot],
       'Позиция учебного меню',
       120 + (17 * e.n + 31 * slot) % 530
FROM seed_establishments AS e CROSS JOIN generate_series(1, 12) AS slot
ORDER BY e.n, slot;

CREATE TEMP TABLE seed_menu ON COMMIT DROP AS
SELECT id, establishment_id, row_number() OVER (PARTITION BY establishment_id ORDER BY id) AS slot
FROM products;
ALTER TABLE seed_menu ADD PRIMARY KEY (establishment_id, slot);

CREATE TEMP TABLE seed_courier_slots ON COMMIT DROP AS
SELECT s.id AS sector_id, slot,
       (s.position - 1) * cfg.couriers_per_sector + slot AS n,
       slot < cfg.couriers_per_sector AS on_shift,
       s.grid_column * 1500 + 200 * slot AS x_m,
       s.grid_row * 1500 + 200 AS y_m
FROM seed_sectors AS s CROSS JOIN seed_config AS cfg
CROSS JOIN LATERAL generate_series(1, cfg.couriers_per_sector) AS slot;

INSERT INTO vehicles (plate_number, model, load_capacity_kg)
SELECT 'TEST-' || lpad(n::text, 5, '0'), 'Учебный фургон', 250 + n % 4 * 50
FROM seed_courier_slots
WHERE n % 2 = 0
ORDER BY n;

INSERT INTO couriers (
    sector_id, vehicle_id, first_name, last_name, phone, on_shift,
    location_x_m, location_y_m, location_recorded_at
)
SELECT s.sector_id, v.id,
       (ARRAY['Денис', 'Артур', 'Ольга', 'Роман'])[1 + (s.n - 1) % 4],
       'Курьер ' || s.n, '+7997' || lpad(s.n::text, 7, '0'), s.on_shift,
       s.x_m, s.y_m, timestamptz '2026-12-01 20:30+00'
FROM seed_courier_slots AS s
LEFT JOIN vehicles AS v ON v.plate_number = 'TEST-' || lpad(s.n::text, 5, '0')
ORDER BY s.n;

CREATE TEMP TABLE seed_plan ON COMMIT DROP AS
SELECT g.n, c.id AS customer_id, COALESCE(s.address_id, c.address_id) AS delivery_address_id,
       e.id AS establishment_id,
       timestamptz '2026-12-01 20:00+00' - (cfg.orders - g.n)::bigint * cfg.order_spacing * interval '1 second'
           AS created_at,
       g.n > cfg.orders / 2 AS new_prices,
       CASE
           WHEN g.n <= cfg.orders - least(32, cfg.orders / 2) THEN
               CASE WHEN g.n % 17 = 0 THEN 'cancelled' ELSE 'delivered' END
           WHEN g.n % 8 = 0 THEN 'placed'
           WHEN g.n % 8 IN (1, 2, 3) THEN 'awaiting_courier'
           WHEN g.n % 8 = 4 THEN 'cancelled'
           WHEN g.n % 8 IN (5, 6) THEN 'courier_assigned'
           ELSE 'out_for_delivery'
       END AS goal
FROM seed_config AS cfg CROSS JOIN LATERAL generate_series(1, cfg.orders) AS g(n)
JOIN seed_customers AS c ON c.n = 1 + (g.n::bigint * 37 + g.n / 13) % cfg.customers
JOIN seed_establishments AS e ON e.n = CASE
    WHEN g.n % 5 = 0 THEN 1 + (g.n / 5) % 4
    ELSE 1 + (g.n::bigint * 17 + g.n / 7) % (cfg.establishments - 2)
END
LEFT JOIN seed_sites AS s ON s.kind = 'secondary' AND s.n = c.n AND g.n % 7 = 0;
ALTER TABLE seed_plan ADD PRIMARY KEY (n), ADD UNIQUE (created_at);
ANALYZE seed_plan;

CREATE TEMP TABLE seed_order_ids (n integer PRIMARY KEY, order_id bigint UNIQUE) ON COMMIT DROP;

DO $$
DECLARE
    price_phase boolean;
BEGIN
    FOREACH price_phase IN ARRAY ARRAY[false, true] LOOP
        IF price_phase THEN
            UPDATE products AS p SET current_price = current_price + 45
            FROM seed_menu AS m WHERE p.id = m.id AND m.slot % 3 = 0;
        END IF;

        WITH added AS (
            INSERT INTO orders (customer_id, delivery_address_id, establishment_id, created_at, paid_at)
            SELECT customer_id, delivery_address_id, establishment_id, created_at,
                   CASE WHEN n % 9 <> 0 AND goal <> 'cancelled' THEN created_at + interval '1 minute' END
            FROM seed_plan WHERE new_prices = price_phase ORDER BY n
            RETURNING id, created_at
        )
        INSERT INTO seed_order_ids (n, order_id)
        SELECT p.n, a.id FROM added AS a JOIN seed_plan AS p USING (created_at);

        INSERT INTO order_items (order_id, product_id, quantity)
        SELECT o.order_id, m.id, 1 + (p.n + item) % 3
        FROM seed_plan AS p JOIN seed_order_ids AS o USING (n)
        CROSS JOIN LATERAL generate_series(0, 1 + p.n % 3) AS item
        JOIN seed_menu AS m ON m.establishment_id = p.establishment_id
            AND m.slot = 1 + (p.n + item) % 12
        WHERE p.new_prices = price_phase
        ORDER BY o.order_id, m.id;
    END LOOP;
END;
$$;

ANALYZE seed_order_ids;

UPDATE orders AS o SET status = 'awaiting_courier',
    ready_at = o.created_at + (8 + p.n % 23) * interval '1 minute'
FROM seed_plan AS p JOIN seed_order_ids AS i USING (n)
WHERE o.id = i.order_id AND p.goal <> 'placed' AND (p.goal <> 'cancelled' OR p.n % 2 = 0);

UPDATE orders AS o SET status = 'cancelled'
FROM seed_plan AS p JOIN seed_order_ids AS i USING (n)
WHERE o.id = i.order_id AND p.goal = 'cancelled';

-- The replay records business event times while audit timestamps keep the load time.
UPDATE order_status_history AS h
SET changed_at = COALESCE(o.ready_at, o.created_at) + interval '5 minutes'
FROM orders AS o
WHERE o.id = h.order_id AND h.new_status = 'cancelled';

CREATE TEMP TABLE seed_delivery_schedule ON COMMIT DROP AS
WITH ranking AS (
    SELECT p.n, p.goal, o.id AS order_id, o.sector_id, o.ready_at,
           row_number() OVER (
               PARTITION BY o.sector_id, p.goal = 'delivered' ORDER BY o.ready_at, o.id
           ) AS sector_position
    FROM seed_plan AS p
    JOIN seed_order_ids AS i USING (n)
    JOIN orders AS o ON o.id = i.order_id
    WHERE p.goal IN ('delivered', 'courier_assigned', 'out_for_delivery')
), booking AS (
    SELECT r.*, c.id AS courier_id,
           row_number() OVER (
               PARTITION BY c.id ORDER BY r.goal <> 'delivered', r.ready_at, r.order_id
           ) AS wave
    FROM ranking AS r CROSS JOIN seed_config AS cfg
    JOIN seed_courier_slots AS s ON s.sector_id = r.sector_id AND s.on_shift
        AND s.slot = CASE WHEN r.goal = 'delivered'
            THEN 1 + (r.sector_position - 1) % (cfg.couriers_per_sector - 1)
            ELSE r.sector_position
        END
    JOIN couriers AS c ON c.phone = '+7997' || lpad(s.n::text, 7, '0')
), timing AS (
    SELECT *,
           max(ready_at - wave * interval '42 minutes') OVER (
               PARTITION BY courier_id ORDER BY wave ROWS UNBOUNDED PRECEDING
           ) + wave * interval '42 minutes' AS assigned_at
    FROM booking
)
SELECT order_id, courier_id, goal, wave, assigned_at,
       assigned_at + (4 + n % 5) * interval '1 minute' AS picked_up_at,
       assigned_at + (12 + n % 5 + n % 20) * interval '1 minute' AS delivered_at
FROM timing;

CREATE INDEX ON seed_delivery_schedule (wave);
ANALYZE seed_delivery_schedule;

DO $$
DECLARE
    booking_wave integer;
BEGIN
    FOR booking_wave IN 1..COALESCE((SELECT max(wave) FROM seed_delivery_schedule), 0) LOOP
        INSERT INTO delivery_assignments (order_id, courier_id, assigned_at)
        SELECT order_id, courier_id, assigned_at
        FROM seed_delivery_schedule WHERE wave = booking_wave ORDER BY order_id;

        UPDATE orders AS o SET status = 'courier_assigned'
        FROM seed_delivery_schedule AS s WHERE s.wave = booking_wave AND o.id = s.order_id;

        UPDATE delivery_assignments AS d SET picked_up_at = s.picked_up_at
        FROM seed_delivery_schedule AS s WHERE s.wave = booking_wave AND d.order_id = s.order_id
            AND s.goal IN ('delivered', 'out_for_delivery');

        UPDATE orders AS o SET status = 'out_for_delivery'
        FROM seed_delivery_schedule AS s WHERE s.wave = booking_wave AND o.id = s.order_id
            AND s.goal IN ('delivered', 'out_for_delivery');

        UPDATE delivery_assignments AS d SET delivered_at = s.delivered_at
        FROM seed_delivery_schedule AS s WHERE s.wave = booking_wave AND d.order_id = s.order_id
            AND s.goal = 'delivered';

        UPDATE orders AS o SET status = 'delivered'
        FROM seed_delivery_schedule AS s WHERE s.wave = booking_wave AND o.id = s.order_id
            AND s.goal = 'delivered';
    END LOOP;
END;
$$;

-- The first customer can demonstrate an address exactly on a sector boundary.
WITH boundary AS (
    INSERT INTO addresses (address_text, x_m, y_m)
    VALUES ('Учебный город, Секторная ул., д. 1', 1500, 0)
    RETURNING id
)
INSERT INTO customer_addresses (customer_id, address_id, label)
SELECT c.id, b.id, 'Граница сектора'
FROM seed_customers AS c CROSS JOIN boundary AS b WHERE c.n = 1;

ANALYZE addresses, customers, customer_addresses, establishments, products,
        couriers, vehicles, orders, order_items, delivery_assignments, order_status_history;
