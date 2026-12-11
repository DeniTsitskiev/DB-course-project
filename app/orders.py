import logging
from typing import Annotated

import psycopg
from fastapi import APIRouter, Query
from psycopg import sql
from psycopg.types.json import Jsonb

from .database import Database, PathId
from .repository import paginate, required
from .schemas import Availability, CancelOrder, DeliveryEvent, OrderCreate, OrderQuery


logger = logging.getLogger(__name__)
router = APIRouter(tags=["Заказы и доставка"])


def load_order(connection, order_id):
    order = required(connection.execute(
        "SELECT * FROM order_summary WHERE order_id = %s", (order_id,),
    ).fetchone(), "Order")
    order["items"] = connection.execute("""
        SELECT i.product_id, p.name AS product_name, i.quantity, i.unit_price
        FROM order_items AS i JOIN products AS p ON p.id = i.product_id
        WHERE i.order_id = %s ORDER BY i.product_id
    """, (order_id,)).fetchall()
    order["history"] = connection.execute("""
        SELECT previous_status, new_status, changed_at
        FROM order_status_history WHERE order_id = %s ORDER BY id
    """, (order_id,)).fetchall()
    return order


def dispatch_after_commit(connection, sector_id):
    try:
        row = connection.execute("SELECT dispatch_next_order(%s) AS order_id", (sector_id,)).fetchone()
    except psycopg.Error as error:
        logger.warning("Order dispatch after commit failed for sector %s (SQLSTATE %s)", sector_id, error.sqlstate)
        return {"order_id": None, "retry_needed": True}
    return {"order_id": row["order_id"], "retry_needed": False}


@router.get("/orders")
def orders(connection: Database, query: Annotated[OrderQuery, Query()]) -> dict:
    conditions = []
    for key in ("customer_id", "establishment_id", "courier_id", "sector_id"):
        value = getattr(query, key)
        if value is not None:
            conditions.append((sql.SQL("{} = %s").format(sql.Identifier(key)), (value,)))
    if query.status is not None:
        conditions.append((sql.SQL("status = %s::order_status"), (query.status,)))
    if query.paid is not None:
        conditions.append((sql.SQL("(paid_at IS NOT NULL) = %s"), (query.paid,)))
    return paginate(
        connection, "order_summary", query, default_sort="created_at", id_column="order_id",
        sort_fields=("order_id", "created_at", "ready_at", "order_total", "delivered_at"), conditions=conditions,
    )


@router.get("/orders/{order_id}")
def order(order_id: PathId, connection: Database) -> dict:
    with connection.transaction():
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        return load_order(connection, order_id)


@router.post("/orders", status_code=201)
def place_order(payload: OrderCreate, connection: Database) -> dict:
    with connection.transaction():
        order_id = connection.execute("SELECT create_order(%s, %s, %s, %s) AS order_id", (
            payload.customer_id, payload.delivery_address_id, payload.establishment_id,
            Jsonb([item.model_dump() for item in payload.items]),
        )).fetchone()["order_id"]
        return load_order(connection, order_id)


@router.post("/orders/{order_id}/ready")
def mark_ready(order_id: PathId, connection: Database) -> dict:
    with connection.transaction():
        connection.execute("SELECT mark_order_ready(%s)", (order_id,))
        return load_order(connection, order_id)


@router.post("/orders/{order_id}/cancel")
def cancel(order_id: PathId, payload: CancelOrder, connection: Database) -> dict:
    with connection.transaction():
        connection.execute("SELECT cancel_order(%s, %s)", (order_id, payload.customer_id))
        return load_order(connection, order_id)


@router.post("/orders/{order_id}/pay")
def pay(order_id: PathId, connection: Database) -> dict:
    with connection.transaction():
        connection.execute("SELECT mark_order_paid(%s)", (order_id,))
        return load_order(connection, order_id)


@router.post("/orders/{order_id}/pickup")
def pickup(order_id: PathId, payload: DeliveryEvent, connection: Database) -> dict:
    with connection.transaction():
        connection.execute("SELECT advance_delivery(%s, %s, 'out_for_delivery')", (order_id, payload.courier_id))
        return load_order(connection, order_id)


@router.post("/orders/{order_id}/deliver")
def deliver(order_id: PathId, payload: DeliveryEvent, connection: Database) -> dict:
    with connection.transaction():
        sector_id = connection.execute(
            "SELECT advance_delivery(%s, %s, 'delivered') AS sector_id", (order_id, payload.courier_id),
        ).fetchone()["sector_id"]
        completed = load_order(connection, order_id)
    return {**completed, "dispatch": dispatch_after_commit(connection, sector_id)}


@router.patch("/couriers/{courier_id}/availability")
def change_availability(courier_id: PathId, payload: Availability, connection: Database) -> dict:
    with connection.transaction():
        courier = required(connection.execute("""
            UPDATE couriers
            SET on_shift = %s,
                location_x_m = COALESCE(%s, location_x_m),
                location_y_m = COALESCE(%s, location_y_m),
                location_recorded_at = CASE WHEN %s::integer IS NOT NULL THEN clock_timestamp()
                    ELSE location_recorded_at END
            WHERE id = %s AND archived_at IS NULL
            RETURNING *
        """, (payload.on_shift, payload.x_m, payload.y_m, payload.x_m, courier_id)).fetchone(), "Active courier")
    if courier["on_shift"] and courier["location_recorded_at"] is not None:
        courier["dispatch"] = dispatch_after_commit(connection, courier["sector_id"])
    return courier


@router.post("/sectors/{sector_id}/dispatch")
def dispatch(sector_id: PathId, connection: Database) -> dict:
    required(connection.execute("SELECT id FROM sectors WHERE id = %s", (sector_id,)).fetchone(), "Sector")
    return connection.execute("SELECT dispatch_next_order(%s) AS order_id", (sector_id,)).fetchone()
