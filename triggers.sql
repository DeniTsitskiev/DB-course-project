-- История содержит начальный статус и только реальные переходы.
CREATE OR REPLACE FUNCTION record_order_status() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR OLD.status IS DISTINCT FROM NEW.status THEN
        INSERT INTO order_status_history (order_id, previous_status, new_status)
        VALUES (NEW.id, OLD.status, NEW.status);
    END IF;
    RETURN NEW;
END $$;

-- Запускает запись истории при создании заказа и обновлении поля status.
CREATE OR REPLACE TRIGGER order_status_changed
AFTER INSERT OR UPDATE OF status ON orders
FOR EACH ROW EXECUTE FUNCTION record_order_status();

-- Отклоняет позицию, если товар относится к другому заведению.
CREATE OR REPLACE FUNCTION check_order_product() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM orders o JOIN products p ON p.establishment_id = o.establishment_id
        WHERE o.id = NEW.order_id AND p.id = NEW.product_id
    ) THEN
        RAISE EXCEPTION 'Товар не входит в меню заведения заказа';
    END IF;
    RETURN NEW;
END $$;

-- Проверяет товар перед добавлением позиции или изменением ссылки на заказ либо товар.
CREATE OR REPLACE TRIGGER order_product_check
BEFORE INSERT OR UPDATE OF order_id, product_id ON order_items
FOR EACH ROW EXECUTE FUNCTION check_order_product();

-- Хранит автора, время операции и состояние записи до и после изменения.
CREATE TABLE IF NOT EXISTS audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    table_name text NOT NULL,
    record_id bigint NOT NULL,
    operation text NOT NULL,
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    changed_by text NOT NULL DEFAULT session_user,
    old_data jsonb,
    new_data jsonb
);

-- Приложение может менять товары и курьеров, но не сам журнал.
-- Записывает изменения обеих таблиц в общий журнал от имени владельца функции.
CREATE OR REPLACE FUNCTION audit_change() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    INSERT INTO audit_log (table_name, record_id, operation, old_data, new_data)
    VALUES (TG_TABLE_NAME, COALESCE(NEW.id, OLD.id), TG_OP, to_jsonb(OLD), to_jsonb(NEW));
    RETURN NULL;
END $$;

-- Фиксирует добавление, изменение и удаление товаров.
CREATE OR REPLACE TRIGGER products_audit AFTER INSERT OR UPDATE OR DELETE ON products
FOR EACH ROW EXECUTE FUNCTION audit_change();

-- Фиксирует добавление, изменение и удаление записей о курьерах.
CREATE OR REPLACE TRIGGER couriers_audit AFTER INSERT OR UPDATE OR DELETE ON couriers
FOR EACH ROW EXECUTE FUNCTION audit_change();
