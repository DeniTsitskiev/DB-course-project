WITH period AS (
    SELECT %(from_date)s::timestamp AT TIME ZONE 'Europe/Moscow' AS starts_at,
           %(to_date)s::timestamp AT TIME ZONE 'Europe/Moscow' AS ends_at
), overlapping AS (
    SELECT d.courier_id, o.sector_id, d.assigned_at >= p.starts_at AS assigned_in_period,
           d.delivered_at >= p.starts_at AND d.delivered_at < p.ends_at AS delivered_in_period,
           d.delivered_at IS NULL OR d.delivered_at >= p.ends_at AS open_before_end,
           EXTRACT(EPOCH FROM (
               LEAST(COALESCE(d.delivered_at, p.ends_at), p.ends_at)
               - GREATEST(d.assigned_at, p.starts_at)
           )) AS busy_seconds,
           EXTRACT(EPOCH FROM (d.assigned_at - o.ready_at)) AS queue_seconds,
           EXTRACT(EPOCH FROM (d.delivered_at - d.picked_up_at)) AS transit_seconds,
           EXTRACT(EPOCH FROM (d.delivered_at - o.created_at)) AS total_seconds
    FROM delivery_assignments AS d
    JOIN orders AS o ON o.id = d.order_id
    CROSS JOIN period AS p
    WHERE d.assigned_at < p.ends_at AND (d.delivered_at IS NULL OR d.delivered_at >= p.starts_at)
      AND (%(sector_id)s::bigint IS NULL OR o.sector_id = %(sector_id)s)
), metrics AS (
    SELECT courier_id, sector_id,
           COUNT(*) FILTER (WHERE assigned_in_period) AS assignments_started,
           COUNT(*) FILTER (WHERE delivered_in_period) AS deliveries_completed,
           COUNT(*) FILTER (WHERE open_before_end) AS active_before_end,
           ROUND(SUM(busy_seconds) / 60, 2) AS busy_minutes,
           ROUND(AVG(queue_seconds) FILTER (WHERE delivered_in_period) / 60, 2) AS avg_queue_minutes,
           ROUND(AVG(transit_seconds) FILTER (WHERE delivered_in_period) / 60, 2) AS avg_transit_minutes,
           ROUND(AVG(total_seconds) FILTER (WHERE delivered_in_period) / 60, 2) AS avg_total_minutes
    FROM overlapping
    GROUP BY courier_id, sector_id
), courier_sectors AS (
    SELECT courier_id, sector_id FROM metrics
    UNION
    SELECT id, sector_id FROM couriers
    WHERE archived_at IS NULL AND (%(sector_id)s::bigint IS NULL OR sector_id = %(sector_id)s)
), rows_with_zeros AS (
    SELECT cs.courier_id, cs.sector_id,
           COALESCE(m.assignments_started, 0) AS assignments_started,
           COALESCE(m.deliveries_completed, 0) AS deliveries_completed,
           COALESCE(m.active_before_end, 0) AS active_before_end,
           COALESCE(m.busy_minutes, 0) AS busy_minutes,
           m.avg_queue_minutes, m.avg_transit_minutes, m.avg_total_minutes
    FROM courier_sectors AS cs
    LEFT JOIN metrics AS m USING (courier_id, sector_id)
)
SELECT r.*, c.first_name, c.last_name,
       SUM(deliveries_completed) OVER (PARTITION BY r.sector_id) AS sector_deliveries,
       DENSE_RANK() OVER (PARTITION BY r.sector_id ORDER BY deliveries_completed DESC) AS sector_rank
FROM rows_with_zeros AS r
JOIN couriers AS c ON c.id = r.courier_id
ORDER BY r.sector_id, sector_rank, r.courier_id;
