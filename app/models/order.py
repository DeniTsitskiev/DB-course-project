from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import json
from typing import ClassVar
import psycopg
from .base import BaseEntity


@dataclass
class OrderItem:
    """Позиция заказа с количеством и ценой товара."""

    order_id: int
    product_id: int
    quantity: int
    unit_price: Decimal


@dataclass
class OrderStatusHistory:
    """Запись об изменении статуса заказа."""

    id: int
    order_id: int
    previous_status: str | None
    new_status: str
    changed_at: datetime


@dataclass
class Order(BaseEntity):
    """Заказ клиента на доставку товаров."""

    table_name: ClassVar[str] = "orders"

    id: int | None
    customer_id: int
    delivery_address_id: int
    establishment_id: int
    pickup_address_id: int | None = None
    sector_id: int | None = None
    status: str = "placed"
    created_at: datetime | None = None
    ready_at: datetime | None = None
    paid_at: datetime | None = None
    delivery_comment: str | None = None

    @classmethod
    def create(
        cls,
        conn: psycopg.Connection,
        customer_id: int,
        delivery_address_id: int,
        establishment_id: int,
        items: list[dict],
        delivery_comment: str | None = None,
    ) -> "Order":
        """Создаёт заказ клиента с выбранным адресом, заведением и позициями."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT create_order(%s, %s, %s, %s::jsonb, %s::text) AS order_id",
                (customer_id, delivery_address_id, establishment_id, json.dumps(items), delivery_comment),
            )
            order_id = cur.fetchone()["order_id"]
        return cls.get_by_id(conn, order_id)

    def mark_ready(self, conn: psycopg.Connection) -> dict:
        """Отмечает заказ готовым к передаче курьеру и возвращает результат операции."""
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM mark_order_ready(%s)", (self.id,))
            return cur.fetchone()

    def pickup(self, conn: psycopg.Connection, courier_id: int) -> dict:
        """Фиксирует получение заказа курьером и начало доставки."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM advance_delivery(%s, %s, 'pickup')",
                (self.id, courier_id),
            )
            return cur.fetchone()

    def deliver(self, conn: psycopg.Connection, courier_id: int) -> dict:
        """Фиксирует доставку заказа указанным курьером."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM advance_delivery(%s, %s, 'deliver')",
                (self.id, courier_id),
            )
            return cur.fetchone()

    def pay(self, conn: psycopg.Connection) -> dict:
        """Отмечает заказ оплаченным и возвращает результат операции."""
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM mark_order_paid(%s)", (self.id,))
            return cur.fetchone()

    def cancel(self, conn: psycopg.Connection, customer_id: int) -> dict:
        """Отменяет заказ по запросу указанного клиента и возвращает результат."""
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM cancel_order(%s, %s)", (self.id, customer_id))
            return cur.fetchone()

    def get_items(self, conn: psycopg.Connection) -> list[OrderItem]:
        """Возвращает позиции заказа с количеством и ценой на момент продажи."""
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM order_items WHERE order_id = %s", (self.id,))
            return [OrderItem(**row) for row in cur.fetchall()]

    def get_history(self, conn: psycopg.Connection) -> list[OrderStatusHistory]:
        """Возвращает историю изменений статуса заказа в хронологическом порядке."""
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM order_status_history WHERE order_id = %s ORDER BY changed_at, id",
                (self.id,),
            )
            return [OrderStatusHistory(**row) for row in cur.fetchall()]

    @staticmethod
    def page(conn, status, customer_id, sort, limit, offset):
        """При равной дате порядок заказов определяет их идентификатор."""
        direction = "ASC" if sort == "asc" else "DESC"
        return conn.execute(
            f"""
            SELECT * FROM v_order_details
            WHERE (%s::order_status IS NULL OR status = %s)
              AND (%s::bigint IS NULL OR customer_id = %s)
            ORDER BY created_at {direction}, order_id {direction}
            LIMIT %s OFFSET %s
            """,
            (status, status, customer_id, customer_id, limit, offset),
        ).fetchall()
