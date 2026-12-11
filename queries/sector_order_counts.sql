SELECT s.id AS sector_id, s.grid_column, s.grid_row,
       COUNT(o.id) AS orders_placed,
       COUNT(*) FILTER (WHERE o.status = 'delivered') AS orders_delivered,
       COUNT(*) FILTER (WHERE o.status = 'cancelled') AS orders_cancelled,
       ROUND(100.0 * COUNT(*) FILTER (WHERE o.status = 'cancelled')
             / NULLIF(COUNT(o.id), 0), 2) AS cancellation_pct
FROM sectors AS s
LEFT JOIN orders AS o ON o.sector_id = s.id
    AND o.created_at >= (%(from_date)s::timestamp AT TIME ZONE 'Europe/Moscow')
    AND o.created_at < (%(to_date)s::timestamp AT TIME ZONE 'Europe/Moscow')
WHERE (%(sector_id)s::bigint IS NULL OR s.id = %(sector_id)s)
GROUP BY s.id
ORDER BY orders_placed DESC, s.id;
