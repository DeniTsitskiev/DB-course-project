from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar
import psycopg
from .base import BaseEntity


@dataclass
class Courier(BaseEntity):
    """Курьер, выполняющий доставку заказов."""

    table_name: ClassVar[str] = "couriers"

    id: int | None
    sector_id: int
    first_name: str
    last_name: str
    phone: str
    vehicle_id: int | None = None
    on_shift: bool = False
    archived_at: datetime | None = None
    location_x_m: int | None = None
    location_y_m: int | None = None
    location_recorded_at: datetime | None = None

    def update_availability(
        self,
        conn: psycopg.Connection,
        on_shift: bool,
        x_m: int | None = None,
        y_m: int | None = None,
    ) -> None:
        """Обновляет статус смены и, если переданы обе координаты, местоположение курьера."""
        with conn.cursor() as cur:
            if x_m is not None and y_m is not None:
                cur.execute(
                    """
                    UPDATE couriers
                    SET on_shift = %s,
                        location_x_m = %s,
                        location_y_m = %s,
                        location_recorded_at = now()
                    WHERE id = %s
                    RETURNING location_recorded_at
                    """,
                    (on_shift, x_m, y_m, self.id),
                )
                self.location_x_m = x_m
                self.location_y_m = y_m
                self.location_recorded_at = cur.fetchone()["location_recorded_at"]
            else:
                cur.execute(
                    "UPDATE couriers SET on_shift = %s WHERE id = %s",
                    (on_shift, self.id),
                )
        self.on_shift = on_shift

    def assign_vehicle(self, conn: psycopg.Connection, vehicle_id: int | None) -> None:
        """Назначает курьеру транспорт или снимает текущее назначение."""
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE couriers SET vehicle_id = %s WHERE id = %s",
                (vehicle_id, self.id),
            )
        self.vehicle_id = vehicle_id

    @staticmethod
    def workload(conn):
        return conn.execute("SELECT * FROM v_courier_workload ORDER BY courier_id").fetchall()
