-- Запускать на демоданных под владельцем базы. Изменения откатываются.
BEGIN;
DO $$
DECLARE
    items jsonb := '[{"product_id":1,"quantity":1}]';
    change_sql text;
    oid bigint;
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
    PERFORM cancel_order(oid, 1);
    BEGIN
        PERFORM mark_order_paid(oid);
        RAISE EXCEPTION 'Отменённый заказ оплачен' USING ERRCODE = 'P0004';
    EXCEPTION WHEN raise_exception THEN
        RAISE NOTICE '%', SQLERRM;
    END;
    ASSERT NOT has_table_privilege('delivery_app', 'orders', 'UPDATE');
    ASSERT NOT has_table_privilege('delivery_app', 'sectors', 'UPDATE');
END $$;
ROLLBACK;
