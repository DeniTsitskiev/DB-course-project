from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar
import psycopg
from .base import BaseEntity
from .address import Address


@dataclass
class Customer(BaseEntity):
    """Клиент, оформляющий заказы."""

    table_name: ClassVar[str] = "customers"

    id: int | None
    first_name: str
    last_name: str
    phone: str
    email: str | None = None
    registered_at: datetime | None = None
    archived_at: datetime | None = None

    def save(self, conn: psycopg.Connection) -> int:
        """Сохраняет нового клиента и возвращает его идентификатор."""
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO customers (first_name, last_name, phone, email)
                VALUES (%s, %s, %s, %s)
                RETURNING id, registered_at
                """,
                (self.first_name, self.last_name, self.phone, self.email),
            )
            row = cur.fetchone()
            self.id = row["id"]
            self.registered_at = row["registered_at"]
        return self.id

    def add_address(
        self, conn: psycopg.Connection, address: Address, label: str | None = None
    ) -> "CustomerAddress":
        """Сохраняет новый адрес при необходимости и связывает его с клиентом."""
        if address.id is None:
            address.save(conn)
        link = CustomerAddress(customer_id=self.id, address_id=address.id, label=label)
        link.save(conn)
        return link

    def get_saved_addresses(self, conn: psycopg.Connection) -> list[dict]:
        """Возвращает сохранённые неархивные адреса клиента с их метками."""
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT a.id, a.address_text, a.x_m, a.y_m, ca.label, ca.archived_at
                FROM customer_addresses ca
                JOIN addresses a ON a.id = ca.address_id
                WHERE ca.customer_id = %s AND ca.archived_at IS NULL
                ORDER BY a.id
                """,
                (self.id,),
            )
            return cur.fetchall()

    @staticmethod
    def active_page(conn, limit, offset):
        return conn.execute(
            "SELECT * FROM customers WHERE archived_at IS NULL ORDER BY id LIMIT %s OFFSET %s",
            (limit, offset),
        ).fetchall()

    @staticmethod
    def update(conn, customer_id, changes):
        """Меняет только переданные поля клиента."""
        fields = psycopg.sql.SQL(", ").join(
            psycopg.sql.SQL("{} = %s").format(psycopg.sql.Identifier(key)) for key in changes
        )
        query = psycopg.sql.SQL(
            "UPDATE customers SET {} WHERE id = %s AND archived_at IS NULL RETURNING *"
        ).format(fields)
        return conn.execute(query, (*changes.values(), customer_id)).fetchone()

    def archive(self, conn: psycopg.Connection) -> None:
        """Помечает клиента как архивного, сохраняя его данные в базе."""
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE customers SET archived_at = now() WHERE id = %s RETURNING archived_at",
                (self.id,),
            )
            self.archived_at = cur.fetchone()["archived_at"]


@dataclass
class CustomerAddress:
    """Связующая сущность M:N между клиентом и адресом."""

    customer_id: int
    address_id: int
    label: str | None = None
    archived_at: datetime | None = None

    def save(self, conn: psycopg.Connection) -> None:
        """Сохраняет связь клиента с адресом или обновляет её метку."""
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO customer_addresses (customer_id, address_id, label)
                VALUES (%s, %s, %s)
                ON CONFLICT (customer_id, address_id) DO UPDATE SET label = EXCLUDED.label
                """,
                (self.customer_id, self.address_id, self.label),
            )
