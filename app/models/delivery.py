from dataclasses import dataclass
from datetime import datetime
import psycopg


@dataclass
class DeliveryAssignment:
    order_id: int
    courier_id: int
    assigned_at: datetime
    picked_up_at: datetime | None = None
    delivered_at: datetime | None = None

    @classmethod
    def get_by_order(cls, conn: psycopg.Connection, order_id: int) -> "DeliveryAssignment | None":
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM delivery_assignments WHERE order_id = %s", (order_id,))
            row = cur.fetchone()
        return cls(**row) if row else None
