SELECT p.id AS product_id, p.name AS product_name,
       e.id AS establishment_id, e.name AS establishment_name,
       SUM(i.quantity) AS units_sold, COUNT(*) AS orders_with_product,
       SUM(i.quantity * i.unit_price) AS revenue
FROM orders AS o
JOIN delivery_assignments AS d ON d.order_id = o.id
JOIN order_items AS i ON i.order_id = o.id
JOIN products AS p ON p.id = i.product_id
JOIN establishments AS e ON e.id = o.establishment_id
WHERE o.status = 'delivered' AND o.paid_at IS NOT NULL
  AND d.delivered_at >= (%(from_date)s::timestamp AT TIME ZONE 'Europe/Moscow')
  AND d.delivered_at < (%(to_date)s::timestamp AT TIME ZONE 'Europe/Moscow')
  AND (%(establishment_id)s::bigint IS NULL OR e.id = %(establishment_id)s)
GROUP BY p.id, e.id
HAVING SUM(i.quantity) >= %(min_units)s
ORDER BY units_sold DESC, revenue DESC, product_id
LIMIT %(limit)s;
