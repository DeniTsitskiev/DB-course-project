from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import ClassVar
import psycopg
from .base import BaseEntity


@dataclass
class Establishment(BaseEntity):
    """Заведение, предлагающее товары для заказа."""

    table_name: ClassVar[str] = "establishments"

    id: int | None
    address_id: int
    name: str
    phone: str
    archived_at: datetime | None = None

    def save(self, conn: psycopg.Connection) -> int:
        """Сохраняет новое заведение и возвращает его идентификатор."""
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO establishments (address_id, name, phone)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (self.address_id, self.name, self.phone),
            )
            self.id = cur.fetchone()["id"]
        return self.id

    def get_menu(self, conn: psycopg.Connection, only_active: bool = True) -> list["Product"]:
        """Возвращает меню заведения, по умолчанию исключая архивные товары."""
        sql = "SELECT * FROM products WHERE establishment_id = %s"
        if only_active:
            sql += " AND archived_at IS NULL"
        sql += " ORDER BY id"
        with conn.cursor() as cur:
            cur.execute(sql, (self.id,))
            return [Product(**row) for row in cur.fetchall()]


@dataclass
class Product(BaseEntity):
    """Товар из меню заведения."""

    table_name: ClassVar[str] = "products"

    id: int | None
    establishment_id: int
    name: str
    current_price: Decimal
    description: str | None = None
    archived_at: datetime | None = None

    def save(self, conn: psycopg.Connection) -> int:
        """Добавляет товар в меню заведения и возвращает его идентификатор."""
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO products (establishment_id, name, description, current_price)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (self.establishment_id, self.name, self.description, self.current_price),
            )
            self.id = cur.fetchone()["id"]
        return self.id

    def update_price(self, conn: psycopg.Connection, new_price: Decimal) -> bool:
        """Меняет цену, если товар ещё в меню."""
        result = conn.execute(
            "UPDATE products SET current_price = %s WHERE id = %s AND archived_at IS NULL",
            (new_price, self.id),
        )
        if result.rowcount:
            self.current_price = new_price
            return True
        return False

    def archive(self, conn: psycopg.Connection):
        """Убирает товар из меню, сохраняя позиции прошлых заказов."""
        conn.execute("UPDATE products SET archived_at = now() WHERE id = %s", (self.id,))
