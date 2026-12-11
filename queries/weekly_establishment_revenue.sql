WITH calendar AS (
    -- Include the prior full week so the first displayed change has a baseline.
    SELECT day::date AS week_start
    FROM generate_series(
        (%(from_date)s::date - 7)::timestamp,
        (%(to_date)s::date - 7)::timestamp,
        interval '1 week'
    ) AS day
), weekly_sales AS (
    SELECT establishment_id, date_trunc('week', delivered_on::timestamp)::date AS week_start,
           SUM(paid_orders)::bigint AS paid_orders, SUM(revenue) AS revenue
    FROM daily_establishment_sales
    WHERE delivered_on >= %(from_date)s::date - 7 AND delivered_on < %(to_date)s::date
    GROUP BY establishment_id, date_trunc('week', delivered_on::timestamp)::date
), weekly_rows AS (
    SELECT e.id AS establishment_id, e.name AS establishment_name, c.week_start,
           COALESCE(s.paid_orders, 0) AS paid_orders, COALESCE(s.revenue, 0) AS revenue
    FROM establishments AS e
    CROSS JOIN calendar AS c
    LEFT JOIN weekly_sales AS s ON s.establishment_id = e.id AND s.week_start = c.week_start
    WHERE e.archived_at IS NULL OR EXISTS (
        SELECT FROM weekly_sales AS activity WHERE activity.establishment_id = e.id
    )
), compared AS (
    SELECT *, LAG(revenue) OVER (PARTITION BY establishment_id ORDER BY week_start) AS previous_revenue,
           DENSE_RANK() OVER (PARTITION BY week_start ORDER BY revenue DESC) AS revenue_rank
    FROM weekly_rows
)
SELECT establishment_id, establishment_name, week_start, paid_orders, revenue, previous_revenue,
       revenue - previous_revenue AS revenue_change,
       ROUND(100.0 * (revenue - previous_revenue) / NULLIF(previous_revenue, 0), 2) AS revenue_change_pct,
       revenue_rank
FROM compared
WHERE week_start >= %(from_date)s::date
  AND (%(establishment_id)s::bigint IS NULL OR establishment_id = %(establishment_id)s)
ORDER BY week_start, revenue_rank, establishment_id;
