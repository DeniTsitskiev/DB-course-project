-- Запуск через psql только на отдельной базе deliverybench (см. docs/optimization.md).
\set ON_ERROR_STOP on
\pset pager off
BEGIN;
SET LOCAL lock_timeout = '5s';

DO $$
BEGIN
    IF (SELECT count(*) FROM orders) < 100000 THEN
        RAISE EXCEPTION 'Подготовьте отдельный набор из 100 000 заказов';
    END IF;
END $$;

-- Только для отдельной исследовательской БД. Возвращаем исходные условия
-- до миграции 003 и для SELECT, и для копий LIKE ... INCLUDING INDEXES.
-- Итоговый ROLLBACK восстановит оба индекса.
DROP INDEX IF EXISTS public.idx_history_order_time, public.idx_orders_active;
ANALYZE;
SELECT version();
SELECT status, count(*) AS orders FROM orders GROUP BY status ORDER BY status;
SELECT indexname, indexdef FROM pg_indexes
WHERE schemaname = 'public' AND tablename IN ('orders', 'order_status_history')
ORDER BY indexname;

-- Один и тот же клиент и его последний доставленный заказ для всех замеров.
SELECT customer_id AS cid, id AS oid FROM orders
WHERE status = 'delivered' ORDER BY created_at DESC, id DESC LIMIT 1
\gset
\echo customer_id = :cid, order_id = :oid

-- Временные представления сохраняют текст запросов, но не кешируют результат.
-- 1. Order.get_history
CREATE TEMP VIEW bench_history AS
SELECT * FROM order_status_history
WHERE order_id = :oid ORDER BY changed_at, id;

-- 2. Order.page без фильтра по статусу, первая страница.
CREATE TEMP VIEW bench_customer AS
SELECT * FROM v_order_details
WHERE customer_id = :cid ORDER BY created_at DESC, order_id DESC LIMIT 20 OFFSET 0;

-- 3. Запрос №1 из analytics.sql.
CREATE TEMP VIEW bench_active AS
SELECT order_id, created_at, customer, establishment, delivery_address, courier, status, total
FROM v_order_details
WHERE status NOT IN ('delivered', 'cancelled')
ORDER BY created_at, order_id;

-- Текстовый план служит прогревом. Медианы считаем по пяти следующим запускам.
-- Счётчики корневого узла уже включают обращения дочерних узлов.
CREATE FUNCTION pg_temp.measure(target regclass)
RETURNS TABLE(planning_ms numeric, execution_ms numeric, hits bigint, reads bigint)
LANGUAGE plpgsql AS $$
DECLARE
    report json;
BEGIN
    FOR i IN 1..5 LOOP
        EXECUTE format('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT * FROM %s', target)
            INTO report;
        planning_ms := (report->0->>'Planning Time')::numeric;
        execution_ms := (report->0->>'Execution Time')::numeric;
        hits := (report->0->'Plan'->>'Shared Hit Blocks')::bigint;
        reads := (report->0->'Plan'->>'Shared Read Blocks')::bigint;
        RETURN NEXT;
    END LOOP;
END $$;

CREATE FUNCTION pg_temp.medians(target regclass)
RETURNS TABLE(planning_ms numeric, execution_ms numeric, hits bigint, reads bigint)
LANGUAGE sql AS $$
    SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY m.planning_ms),
           percentile_disc(0.5) WITHIN GROUP (ORDER BY m.execution_ms),
           percentile_disc(0.5) WITHIN GROUP (ORDER BY m.hits),
           percentile_disc(0.5) WITHIN GROUP (ORDER BY m.reads)
    FROM pg_temp.measure(target) AS m
$$;

-- После каждого сравнения убираем только созданный в нём индекс.
\echo 1. История статусов
SAVEPOINT history_case;
EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM bench_history;
SELECT * FROM pg_temp.medians('bench_history');
CREATE INDEX bench_history_idx ON order_status_history (order_id, changed_at, id);
SELECT pg_size_pretty(pg_relation_size('bench_history_idx')) AS index_size;
EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM bench_history;
SELECT * FROM pg_temp.medians('bench_history');
ROLLBACK TO history_case;

\echo 2. Заказы клиента
SAVEPOINT customer_case;
EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM bench_customer;
SELECT * FROM pg_temp.medians('bench_customer');
CREATE INDEX bench_customer_idx ON orders (customer_id, created_at DESC, id DESC);
SELECT pg_size_pretty(pg_relation_size('bench_customer_idx')) AS index_size;
EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM bench_customer;
SELECT * FROM pg_temp.medians('bench_customer');
ROLLBACK TO customer_case;

\echo 3. Активные заказы
SAVEPOINT active_case;
EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM bench_active;
SELECT * FROM pg_temp.medians('bench_active');
CREATE INDEX bench_active_idx ON orders (created_at, id)
WHERE status NOT IN ('delivered', 'cancelled');
SELECT pg_size_pretty(pg_relation_size('bench_active_idx')) AS index_size;
EXPLAIN (ANALYZE, BUFFERS) SELECT * FROM bench_active;
SELECT * FROM pg_temp.medians('bench_active');
ROLLBACK TO active_case;

\echo 4. Стоимость записи на копиях таблиц
-- Обычные таблицы пишут WAL. Отдельная схема исчезнет при общем ROLLBACK.
CREATE SCHEMA bench_write;
CREATE TEMP TABLE history_batch AS
SELECT * FROM order_status_history ORDER BY id DESC LIMIT 10000;
CREATE TEMP TABLE order_batch AS
SELECT * FROM orders ORDER BY id DESC LIMIT 10000;
-- Одна и та же партия моделирует сначала оформление, затем вручение.
UPDATE order_batch SET status = 'placed', ready_at = NULL, paid_at = NULL;

CREATE TEMP TABLE write_results (
    test text, run int, indexed boolean, execution_ms numeric,
    wal_bytes bigint, wal_records bigint, dirtied bigint
);

-- Каждый прогон начинает с новой копии и первичного ключа.
-- LIKE не переносит триггеры и внешние ключи. Измеряем только запись в одну таблицу.
CREATE FUNCTION pg_temp.test_write(test_name text, source_table regclass,
                                  batch regclass, index_spec text, operation text)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    report json;
    plan json;
    with_index boolean;
BEGIN
    FOR trial IN 0..5 LOOP
        FOR variant IN 0..1 LOOP
            -- Чередуем порядок вариантов. Нулевой прогон служит прогревом.
            with_index := (trial + variant) % 2 = 1;
            EXECUTE format('CREATE TABLE bench_write.sample (LIKE %s INCLUDING INDEXES)', source_table);
            EXECUTE format('INSERT INTO bench_write.sample SELECT * FROM %s
                            WHERE id < (SELECT min(id) FROM %s) ORDER BY id', source_table, batch);
            IF test_name = 'active_update' THEN
                INSERT INTO bench_write.sample SELECT * FROM order_batch ORDER BY id;
            END IF;
            IF with_index THEN
                EXECUTE 'CREATE INDEX ON bench_write.sample ' || index_spec;
            END IF;
            ANALYZE bench_write.sample;
            EXECUTE 'EXPLAIN (ANALYZE, BUFFERS, WAL, FORMAT JSON) ' || operation ||
                    ' RETURNING 1' INTO report;
            plan := report->0->'Plan';
            IF (plan->>'Actual Rows')::int IS DISTINCT FROM 10000 THEN
                RAISE EXCEPTION 'Ожидалось 10000 строк в тесте %', test_name;
            END IF;
            INSERT INTO write_results VALUES (
                test_name, trial, with_index, (report->0->>'Execution Time')::numeric,
                (plan->>'WAL Bytes')::bigint, (plan->>'WAL Records')::bigint,
                (plan->>'Shared Dirtied Blocks')::bigint
            );
            DROP TABLE bench_write.sample;
        END LOOP;
    END LOOP;
END $$;

SELECT pg_temp.test_write('history', 'order_status_history', 'history_batch',
    '(order_id, changed_at, id)',
    'INSERT INTO bench_write.sample SELECT * FROM history_batch ORDER BY id');
SELECT pg_temp.test_write('customer', 'orders', 'order_batch',
    '(customer_id, created_at DESC, id DESC)',
    'INSERT INTO bench_write.sample SELECT * FROM order_batch ORDER BY id');
-- Та же партия placed попадает в частичный индекс целиком.
SELECT pg_temp.test_write('active_insert', 'orders', 'order_batch',
    $$ (created_at, id) WHERE status NOT IN ('delivered', 'cancelled') $$,
    'INSERT INTO bench_write.sample SELECT * FROM order_batch ORDER BY id');

-- Увеличиваем партию до 10 000 активных строк, чтобы измерить массовое вручение.
UPDATE order_batch SET status = 'out_for_delivery', ready_at = created_at + interval '10 minutes';
SELECT pg_temp.test_write('active_update', 'orders', 'order_batch',
    $$ (created_at, id) WHERE status NOT IN ('delivered', 'cancelled') $$,
    $$ UPDATE bench_write.sample SET status = 'delivered'
       WHERE status = 'out_for_delivery' AND id >= (SELECT min(id) FROM order_batch) $$);

SELECT test, indexed,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY execution_ms) AS execution_ms,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY wal_bytes) AS wal_bytes,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY wal_records) AS wal_records,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY dirtied) AS dirtied
FROM write_results WHERE run > 0 GROUP BY test, indexed ORDER BY test, indexed;
ROLLBACK;
