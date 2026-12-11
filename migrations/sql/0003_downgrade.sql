DROP FUNCTION dispatch_next_order(bigint);
DROP FUNCTION advance_delivery(bigint, bigint, order_status);
DROP FUNCTION cancel_order(bigint, bigint);
DROP FUNCTION mark_order_ready(bigint);
DROP FUNCTION assign_courier(bigint);
DROP FUNCTION create_order(bigint, bigint, bigint, jsonb);

DROP TRIGGER products_audit ON products;
DROP TRIGGER orders_audit ON orders;
DROP TRIGGER delivery_status_matches_assignment ON delivery_assignments;
DROP TRIGGER delivery_assignments_guard ON delivery_assignments;
DROP TRIGGER sectors_preserve_grid ON sectors;
DROP TRIGGER products_preserve_establishment ON products;
DROP TRIGGER addresses_preserve_order_reference ON addresses;
DROP TRIGGER order_items_guard ON order_items;
DROP TRIGGER orders_require_items ON orders;
DROP TRIGGER orders_record_status ON orders;
DROP TRIGGER orders_guard ON orders;

DROP FUNCTION check_delivery_status();
DROP FUNCTION guard_delivery_assignment();
DROP FUNCTION guard_order_reference();
DROP FUNCTION require_order_items();
DROP FUNCTION guard_order_item();
DROP FUNCTION record_order_status();
DROP FUNCTION guard_order();
DROP FUNCTION audit_entity_change();
DROP TABLE audit_log;
