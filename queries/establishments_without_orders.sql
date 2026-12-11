SELECT e.id AS establishment_id, e.name AS establishment_name
FROM establishments AS e
WHERE e.archived_at IS NULL
  AND EXISTS (
      SELECT FROM products AS p WHERE p.establishment_id = e.id AND p.archived_at IS NULL
  )
  AND NOT EXISTS (
      SELECT FROM orders AS o
      WHERE o.establishment_id = e.id AND o.status <> 'cancelled'
        AND o.created_at >= (%(from_date)s::timestamp AT TIME ZONE 'Europe/Moscow')
        AND o.created_at < (%(to_date)s::timestamp AT TIME ZONE 'Europe/Moscow')
  )
ORDER BY e.name, e.id;
