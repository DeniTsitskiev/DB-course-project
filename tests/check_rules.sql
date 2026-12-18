-- Запускать на демоданных под владельцем базы. Изменения откатываются.
BEGIN;
DO $$
DECLARE
    items jsonb := '[{"product_id":1,"quantity":1}]';
    change_sql text;
    oid bigint;
    shop bigint;
    product bigint;
BEGIN
    FOREACH change_sql IN ARRAY ARRAY[
        'UPDATE customers SET archived_at = now() WHERE id = 1',
        'UPDATE customer_addresses SET archived_at = now() WHERE customer_id = 1',
        'UPDATE establishments SET archived_at = now() WHERE id = 1',
        'UPDATE products SET archived_at = now() WHERE id = 1',
        'UPDATE sectors SET is_active = false WHERE grid_column = 0 AND grid_row = 0'
    ] LOOP
        BEGIN
            EXECUTE change_sql;
            PERFORM create_order(1, 1, 1, items, 'test');
            RAISE EXCEPTION 'Проверка не сработала: %', change_sql USING ERRCODE = 'P0004';
        EXCEPTION WHEN raise_exception THEN
            RAISE NOTICE '%', SQLERRM;
        END;
    END LOOP;

    oid := create_order(1, 1, 1, items, 'test');
    ASSERT (SELECT delivery_comment FROM orders WHERE id = oid) = 'test';
    INSERT INTO establishments (address_id, name, phone)
    VALUES (1, 'Другое заведение', 'test-shop') RETURNING id INTO shop;
    INSERT INTO products (establishment_id, name, current_price)
    VALUES (shop, 'Сок', 100) RETURNING id INTO product;
    BEGIN
        INSERT INTO order_items VALUES (oid, product, 1, 100);
        RAISE EXCEPTION 'Принят чужой товар' USING ERRCODE = 'P0004';
    EXCEPTION WHEN raise_exception THEN
        RAISE NOTICE '%', SQLERRM;
    END;

    UPDATE products SET current_price = 120 WHERE id = product;
    DELETE FROM products WHERE id = product;
    ASSERT (SELECT array_agg(operation ORDER BY id) FROM audit_log
            WHERE table_name = 'products' AND record_id = product)
           = ARRAY['INSERT', 'UPDATE', 'DELETE'];
    ASSERT EXISTS (SELECT FROM audit_log WHERE record_id = product AND table_name = 'products'
                   AND old_data->>'current_price' = '100.00' AND new_data->>'current_price' = '120.00');
    UPDATE couriers SET on_shift = NOT on_shift WHERE id = 1;
    ASSERT EXISTS (SELECT FROM audit_log WHERE table_name = 'couriers' AND record_id = 1
                   AND changed_at >= now() AND old_data->'on_shift' <> new_data->'on_shift');

    UPDATE orders SET status = status WHERE id = oid;
    PERFORM cancel_order(oid, 1);
    ASSERT (SELECT array_agg(new_status::text ORDER BY id) FROM order_status_history
            WHERE order_id = oid) = ARRAY['placed', 'cancelled'];
    BEGIN
        PERFORM mark_order_paid(oid);
        RAISE EXCEPTION 'Отменённый заказ оплачен' USING ERRCODE = 'P0004';
    EXCEPTION WHEN raise_exception THEN
        RAISE NOTICE '%', SQLERRM;
    END;
    ASSERT NOT has_table_privilege('delivery_app', 'orders', 'UPDATE');
    ASSERT NOT has_table_privilege('delivery_app', 'sectors', 'UPDATE');
    ASSERT NOT has_table_privilege('delivery_app', 'couriers', 'INSERT');
    ASSERT NOT has_table_privilege('delivery_app', 'audit_log', 'INSERT');
END $$;
ROLLBACK;
