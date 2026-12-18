-- 1. Активные заказы, включая ожидающие назначения курьера.
SELECT order_id, created_at, customer, establishment, delivery_address, courier, status, total
FROM v_order_details
WHERE status NOT IN ('delivered', 'cancelled')
ORDER BY created_at, order_id;

-- 2. Оплаченные доставки заведений за период. Верхняя граница не включается.
SELECT establishment_id, establishment, count(*) AS orders_count, sum(total) AS revenue
FROM v_order_details
WHERE status = 'delivered'
  AND paid_at >= TIMESTAMPTZ '2026-01-01 00:00+03'
  AND paid_at < TIMESTAMPTZ '2027-01-01 00:00+03'
GROUP BY establishment_id, establishment
ORDER BY revenue DESC, establishment_id;

-- 3. Постоянные клиенты с более чем пятью оплаченными покупками.
SELECT customer_id, customer, count(*) AS purchases, sum(total) AS spent
FROM v_order_details
WHERE status = 'delivered' AND paid_at IS NOT NULL
GROUP BY customer_id, customer
HAVING count(*) > 5
ORDER BY purchases DESC, customer_id;

-- 4. Позиции действующих меню, которые ни разу не заказывали.
SELECT e.name AS establishment, p.id AS product_id, p.name AS product
FROM products p JOIN establishments e ON e.id = p.establishment_id
WHERE p.archived_at IS NULL AND e.archived_at IS NULL
  AND NOT EXISTS (SELECT FROM order_items i WHERE i.product_id = p.id)
ORDER BY e.id, p.id;

-- 5. Три первых места в каждом заведении по числу проданных единиц.
WITH sales AS (
    SELECT o.establishment_id, i.product_id, sum(i.quantity) AS units
    FROM orders o JOIN order_items i ON i.order_id = o.id
    WHERE o.status = 'delivered' AND o.paid_at IS NOT NULL
    GROUP BY o.establishment_id, i.product_id
), ranked AS (
    SELECT *, rank() OVER (PARTITION BY establishment_id ORDER BY units DESC) AS place
    FROM sales
)
SELECT r.establishment_id, e.name AS establishment, r.product_id, p.name AS product,
       r.units, r.place
FROM ranked r
JOIN products p ON p.id = r.product_id
JOIN establishments e ON e.id = r.establishment_id
WHERE r.place <= 3
ORDER BY r.establishment_id, r.place, r.product_id;

-- 6. Среднее время в пути от забора до вручения по секторам.
SELECT o.sector_id, count(*) AS deliveries,
       round(avg(extract(epoch FROM d.delivered_at - d.picked_up_at)) / 60, 2) AS avg_minutes
FROM delivery_assignments d JOIN orders o ON o.id = d.order_id
WHERE d.delivered_at IS NOT NULL
GROUP BY o.sector_id
ORDER BY avg_minutes DESC, o.sector_id;

-- 7. Клиенты без покупок или без оплаченных доставок последние 30 дней.
SELECT c.id AS customer_id, c.first_name, c.last_name, max(o.paid_at) AS last_purchase
FROM customers c
LEFT JOIN orders o ON o.customer_id = c.id AND o.status = 'delivered'
WHERE c.archived_at IS NULL
GROUP BY c.id
HAVING max(o.paid_at) IS NULL OR max(o.paid_at) < now() - interval '30 days'
ORDER BY last_purchase NULLS FIRST, c.id;

-- 8. Выручка за день, изменение к предыдущему календарному дню и накопленный итог.
WITH daily AS (
    SELECT sale_date, sum(revenue) AS revenue FROM mv_daily_sales GROUP BY sale_date
), calendar AS (
    SELECT generate_series(min(sale_date)::timestamp, max(sale_date)::timestamp,
                           interval '1 day')::date AS sale_date FROM daily
), totals AS (
    SELECT sale_date, coalesce(revenue, 0) AS revenue FROM calendar LEFT JOIN daily USING (sale_date)
)
SELECT sale_date, revenue, revenue - lag(revenue) OVER w AS daily_change,
       sum(revenue) OVER w AS running_total
FROM totals
WINDOW w AS (ORDER BY sale_date)
ORDER BY sale_date;

-- 9. Эффективность курьеров в секторе доставки. Рейтинг по доле доставок за 30 минут.
WITH trips AS (
    SELECT o.sector_id, d.courier_id, d.picked_up_at - d.assigned_at AS to_pickup,
           d.delivered_at - d.picked_up_at AS in_transit,
           d.delivered_at - d.assigned_at AS duration
    FROM delivery_assignments d JOIN orders o ON o.id = d.order_id
    WHERE d.delivered_at IS NOT NULL
), stats AS (
    SELECT sector_id, courier_id, count(*) AS deliveries,
           avg(to_pickup) AS avg_pickup, avg(in_transit) AS avg_transit,
           avg(duration) AS avg_total,
           100.0 * count(*) FILTER (WHERE duration <= interval '30 minutes') / count(*) AS on_time
    FROM trips
    GROUP BY sector_id, courier_id
)
SELECT s.sector_id, s.courier_id, c.first_name, c.last_name, s.deliveries,
       s.avg_pickup, s.avg_transit, s.avg_total, round(s.on_time, 2) AS on_time_pct,
       rank() OVER (PARTITION BY s.sector_id ORDER BY s.on_time DESC, s.avg_total) AS place
FROM stats s JOIN couriers c ON c.id = s.courier_id
ORDER BY s.sector_id, place, s.courier_id;

-- 10. Нагрузка секторов. Учитываем курьеров, получивших хотя бы одно назначение.
WITH stats AS (
    SELECT s.id AS sector_id, count(o.id) AS orders_count,
           count(*) FILTER (WHERE o.status = 'delivered') AS delivered,
           count(*) FILTER (WHERE o.status = 'cancelled') AS cancelled,
           avg(d.assigned_at - o.ready_at) AS avg_wait,
           count(DISTINCT d.courier_id) AS couriers
    FROM sectors s
    LEFT JOIN orders o ON o.sector_id = s.id
    LEFT JOIN delivery_assignments d ON d.order_id = o.id
    GROUP BY s.id
), workload AS (
    SELECT *, orders_count::numeric / nullif(couriers, 0) AS orders_per_courier
    FROM stats
)
SELECT sector_id, orders_count, delivered, cancelled, avg_wait, couriers,
       round(orders_per_courier, 2) AS orders_per_courier,
       CASE WHEN couriers > 0 THEN rank() OVER (ORDER BY orders_per_courier DESC NULLS LAST)
       END AS place
FROM workload
ORDER BY place NULLS LAST, sector_id;
