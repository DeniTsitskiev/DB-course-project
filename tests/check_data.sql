-- Проверка отдельной базы сразу после генерации.
SELECT status, count(*) AS orders FROM orders GROUP BY status ORDER BY status;
SELECT count(*) AS items, count(*) FILTER (WHERE i.unit_price <> p.current_price) AS old_prices
FROM order_items i JOIN products p ON p.id = i.product_id;

-- Во всех следующих проверках ожидается ноль ошибок.
WITH transitions AS (
    SELECT *, lag(new_status) OVER (PARTITION BY order_id ORDER BY id) AS prior,
           lag(changed_at) OVER (PARTITION BY order_id ORDER BY id) AS prior_time,
           row_number() OVER (PARTITION BY order_id ORDER BY id DESC) AS last_event
    FROM order_status_history
)
SELECT count(*) AS history_errors FROM transitions h JOIN orders o ON o.id = h.order_id
WHERE h.previous_status IS DISTINCT FROM h.prior OR h.changed_at < h.prior_time
   OR (h.prior IS NULL AND (h.new_status <> 'placed' OR h.changed_at <> o.created_at))
   OR (h.last_event = 1 AND h.new_status <> o.status);

WITH trips AS (
    SELECT *, lag(delivered_at) OVER (PARTITION BY courier_id ORDER BY assigned_at) AS previous_end
    FROM delivery_assignments
)
SELECT count(*) AS delivery_errors FROM trips d
JOIN orders o ON o.id = d.order_id JOIN couriers c ON c.id = d.courier_id
WHERE d.previous_end > d.assigned_at OR o.sector_id <> c.sector_id
   OR d.assigned_at < o.ready_at OR d.picked_up_at < d.assigned_at
   OR d.delivered_at < d.picked_up_at OR o.paid_at < d.delivered_at;

SELECT count(*) AS order_errors FROM orders o
JOIN customers c ON c.id = o.customer_id
JOIN addresses a ON a.id = o.delivery_address_id
JOIN sectors s ON s.id = o.sector_id
LEFT JOIN delivery_assignments d ON d.order_id = o.id
LEFT JOIN (SELECT DISTINCT order_id FROM order_items) i ON i.order_id = o.id
LEFT JOIN (SELECT DISTINCT order_id FROM order_status_history) h ON h.order_id = o.id
WHERE c.registered_at > o.created_at OR o.created_at > o.ready_at
   OR s.grid_column <> floor(a.x_m / 1500.0) OR s.grid_row <> floor(a.y_m / 1500.0)
   OR (o.status = 'delivered') <> (o.paid_at IS NOT NULL)
   OR (o.status = 'delivered') <> (d.delivered_at IS NOT NULL)
   OR (o.status IN ('delivered', 'out_for_delivery')) <> (d.picked_up_at IS NOT NULL)
   OR (o.status IN ('delivered', 'out_for_delivery', 'courier_assigned')) <> (d.order_id IS NOT NULL)
   OR i.order_id IS NULL OR h.order_id IS NULL;
