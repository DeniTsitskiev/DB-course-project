from dataclasses import dataclass
from decimal import Decimal
from typing import ClassVar
import psycopg
from .base import BaseEntity


@dataclass
class Sector(BaseEntity):
    """Сектор территории для распределения заказов."""

    table_name: ClassVar[str] = "sectors"

    id: int | None
    grid_column: int
    grid_row: int
    is_active: bool = True

    def dispatch_next_order(self, conn: psycopg.Connection) -> int | None:
        """Запускает распределение следующего заказа сектора и возвращает его идентификатор."""
        with conn.cursor() as cur:
            cur.execute("SELECT dispatch_next_order(%s) AS order_id", (self.id,))
            row = cur.fetchone()
        return row["order_id"] if row else None


@dataclass
class Vehicle(BaseEntity):
    """Транспортное средство курьера."""

    table_name: ClassVar[str] = "vehicles"

    id: int | None
    plate_number: str
    model: str
    load_capacity_kg: Decimal

    def save(self, conn: psycopg.Connection) -> int:
        """Сохраняет транспортное средство и возвращает его идентификатор."""
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO vehicles (plate_number, model, load_capacity_kg)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (self.plate_number, self.model, self.load_capacity_kg),
            )
            self.id = cur.fetchone()["id"]
        return self.id
