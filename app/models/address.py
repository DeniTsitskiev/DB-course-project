from dataclasses import dataclass
from typing import ClassVar
import psycopg
from .base import BaseEntity


@dataclass
class Address(BaseEntity):
    """Адрес с координатами на карте."""

    table_name: ClassVar[str] = "addresses"

    id: int | None
    address_text: str
    x_m: int
    y_m: int
    def save(self, conn: psycopg.Connection) -> int:
        """Сохраняет новый адрес с координатами и возвращает его идентификатор."""
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO addresses (address_text, x_m, y_m)
                VALUES (%s, %s, %s)
                RETURNING id
                """,
                (self.address_text, self.x_m, self.y_m),
            )
            self.id = cur.fetchone()["id"]
        return self.id
