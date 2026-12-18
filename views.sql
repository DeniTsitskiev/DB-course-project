-- Одна строка на заказ. Сумма считается по ценам на момент покупки.
CREATE OR REPLACE VIEW v_order_details AS
SELECT o.id AS order_id, o.created_at, o.status, o.paid_at, o.sector_id,
       o.customer_id, c.first_name || ' ' || c.last_name AS customer,
       o.establishment_id, e.name AS establishment, a.address_text AS delivery_address,
       d.courier_id, k.first_name || ' ' || k.last_name AS courier,
       o.delivery_comment, t.units, t.total
FROM orders o
JOIN customers c ON c.id = o.customer_id
JOIN establishments e ON e.id = o.establishment_id
JOIN addresses a ON a.id = o.delivery_address_id
LEFT JOIN delivery_assignments d ON d.order_id = o.id
LEFT JOIN couriers k ON k.id = d.courier_id
JOIN (
    SELECT order_id, sum(quantity) AS units, sum(quantity * unit_price) AS total
    FROM order_items
    GROUP BY order_id
) t ON t.order_id = o.id;

-- Курьеры без транспорта или текущего заказа тоже видны диспетчеру.
CREATE OR REPLACE VIEW v_courier_workload AS
SELECT c.id AS courier_id, c.first_name || ' ' || c.last_name AS courier,
       c.sector_id, v.model, v.plate_number, c.on_shift, d.order_id,
       CASE WHEN d.order_id IS NOT NULL THEN 'Выполняет заказ'
            WHEN NOT c.on_shift THEN 'Вне смены'
            WHEN c.location_x_m IS NULL THEN 'Нет координат'
            ELSE 'Свободен' END AS availability
FROM couriers c
LEFT JOIN vehicles v ON v.id = c.vehicle_id
LEFT JOIN delivery_assignments d ON d.courier_id = c.id AND d.delivered_at IS NULL
WHERE c.archived_at IS NULL;

-- Продажи по московской дате оплаты. Обновление выполняет владелец базы.
CREATE MATERIALIZED VIEW IF NOT EXISTS mv_daily_sales AS
SELECT (paid_at AT TIME ZONE 'Europe/Moscow')::date AS sale_date,
       establishment_id, count(*) AS orders_count, sum(total) AS revenue,
       round(avg(total), 2) AS average_check, sum(units) AS units_sold
FROM v_order_details
WHERE status = 'delivered' AND paid_at IS NOT NULL
GROUP BY sale_date, establishment_id
WITH NO DATA;

REFRESH MATERIALIZED VIEW mv_daily_sales;
GRANT SELECT ON v_order_details, v_courier_workload, mv_daily_sales TO delivery_app;
