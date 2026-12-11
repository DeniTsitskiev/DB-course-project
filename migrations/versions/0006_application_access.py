"""Allow the API to invoke guarded order operations without table write access."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION mark_order_paid(p_order_id bigint) RETURNS void
        LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE orders SET paid_at = COALESCE(paid_at, clock_timestamp())
            WHERE id = p_order_id AND status <> 'cancelled';
            IF NOT FOUND THEN
                IF EXISTS (SELECT FROM orders WHERE id = p_order_id) THEN
                    RAISE EXCEPTION 'A cancelled order cannot be paid' USING ERRCODE = '23514';
                END IF;
                RAISE EXCEPTION 'Order % does not exist', p_order_id USING ERRCODE = 'P0002';
            END IF;
        END;
        $$
    """)
    op.execute("""
        DO $$
        DECLARE
            signature text;
            app_schema text := current_schema();
        BEGIN
            FOREACH signature IN ARRAY ARRAY[
                'create_order(bigint, bigint, bigint, jsonb)', 'assign_courier(bigint)',
                'mark_order_ready(bigint)', 'cancel_order(bigint, bigint)',
                'advance_delivery(bigint, bigint, order_status)', 'dispatch_next_order(bigint)',
                'mark_order_paid(bigint)', 'audit_entity_change()'
            ] LOOP
                EXECUTE format('ALTER FUNCTION %I.%s SECURITY DEFINER', app_schema, signature);
                EXECUTE format(
                    'ALTER FUNCTION %I.%s SET search_path TO pg_catalog, %I, pg_temp',
                    app_schema, signature, app_schema
                );
                EXECUTE format('REVOKE EXECUTE ON FUNCTION %I.%s FROM PUBLIC', app_schema, signature);
            END LOOP;
        END;
        $$
    """)


def downgrade():
    op.execute("DROP FUNCTION mark_order_paid(bigint)")
    op.execute("""
        DO $$
        DECLARE
            signature text;
            app_schema text := current_schema();
        BEGIN
            FOREACH signature IN ARRAY ARRAY[
                'create_order(bigint, bigint, bigint, jsonb)', 'assign_courier(bigint)',
                'mark_order_ready(bigint)', 'cancel_order(bigint, bigint)',
                'advance_delivery(bigint, bigint, order_status)', 'dispatch_next_order(bigint)',
                'audit_entity_change()'
            ] LOOP
                EXECUTE format('ALTER FUNCTION %I.%s SECURITY INVOKER', app_schema, signature);
                EXECUTE format('ALTER FUNCTION %I.%s RESET search_path', app_schema, signature);
                EXECUTE format('GRANT EXECUTE ON FUNCTION %I.%s TO PUBLIC', app_schema, signature);
            END LOOP;
        END;
        $$
    """)
