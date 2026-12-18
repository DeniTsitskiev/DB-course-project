from __future__ import annotations
from dataclasses import dataclass
from typing import ClassVar
import psycopg


@dataclass
class BaseEntity:
    """Базовый класс для всех сущностей предметной области."""

    table_name: ClassVar[str]

    @classmethod
    def get_by_id(cls, conn: psycopg.Connection, entity_id: int) -> cls | None:
        """Возвращает сущность по идентификатору или None, если она не найдена."""
        with conn.cursor() as cur:
            cur.execute(f"SELECT * FROM {cls.table_name} WHERE id = %s", (entity_id,))
            row = cur.fetchone()
        return cls(**row) if row else None

    @classmethod
    def list_all(
        cls,
        conn: psycopg.Connection,
        *,
        limit: int = 20,
        offset: int = 0,
        order_by: str = "id",
        order_dir: str = "asc",
    ) -> list[cls]:
        """Возвращает список сущностей с сортировкой и постраничным выводом."""
        direction = "DESC" if order_dir.lower() == "desc" else "ASC"
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT * FROM {cls.table_name} ORDER BY {order_by} {direction} LIMIT %s OFFSET %s",
                (limit, offset),
            )
            return [cls(**row) for row in cur.fetchall()]
