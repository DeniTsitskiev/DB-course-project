SELECT order_id, establishment_id, establishment_name, delivery_address, status,
       created_at, paid_at, courier_id, delivered_at, item_quantity, order_total
FROM order_summary
WHERE customer_id = %(customer_id)s
  AND (%(status)s::order_status IS NULL OR status = %(status)s::order_status)
ORDER BY created_at DESC, order_id DESC
LIMIT %(limit)s OFFSET %(offset)s;
