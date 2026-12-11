SELECT order_id, sector_id, establishment_name, delivery_address, status,
       assigned_at, picked_up_at, delivered_at,
       ROUND(EXTRACT(EPOCH FROM (delivered_at - picked_up_at)) / 60, 2) AS transit_minutes
FROM order_summary
WHERE courier_id = %(courier_id)s
  AND assigned_at >= (%(from_date)s::timestamp AT TIME ZONE 'Europe/Moscow')
  AND assigned_at < (%(to_date)s::timestamp AT TIME ZONE 'Europe/Moscow')
ORDER BY assigned_at DESC, order_id DESC
LIMIT %(limit)s OFFSET %(offset)s;
