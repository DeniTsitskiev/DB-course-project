WITH available AS (
    SELECT sector_id, COUNT(*) AS available_couriers
    FROM courier_availability
    WHERE is_available
    GROUP BY sector_id
)
SELECT o.order_id, o.sector_id, o.establishment_name, o.delivery_address,
       o.ready_at, o.item_quantity, COALESCE(a.available_couriers, 0) AS available_couriers
FROM order_summary AS o
LEFT JOIN available AS a ON a.sector_id = o.sector_id
WHERE o.status = 'awaiting_courier' AND (%(sector_id)s::bigint IS NULL OR o.sector_id = %(sector_id)s)
ORDER BY o.ready_at, o.order_id
LIMIT %(limit)s OFFSET %(offset)s;
