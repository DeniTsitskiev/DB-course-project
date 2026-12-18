from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
import psycopg
from psycopg import errors as pg_errors

from app.db import Database
# from app.models.address import Address
# from app.models.courier import Courier
# from app.models.customer import Customer
# from app.models.delivery import DeliveryAssignment
# from app.models.establishment import Establishment
# from app.models.order import Order
# from app.models.sector import Sector

app = FastAPI(title="Delivery API (OOP)", version="1.0.0")
db = Database()


def get_conn():
    with db.connection() as conn:
        yield conn


class CustomerIn(BaseModel):
    first_name: str
    last_name: str
    phone: str
    email: str | None = None


class AddressIn(BaseModel):
    address_text: str = Field(..., min_length=3)
    x_m: int
    y_m: int
    label: str | None = None


class OrderItemIn(BaseModel):
    product_id: int = Field(..., gt=0)
    quantity: int = Field(..., gt=0)


class OrderIn(BaseModel):
    customer_id: int = Field(..., gt=0)
    delivery_address_id: int = Field(..., gt=0)
    establishment_id: int = Field(..., gt=0)
    items: list[OrderItemIn] = Field(..., min_length=1)


class CourierAvailabilityIn(BaseModel):
    on_shift: bool
    location_x_m: int | None = None
    location_y_m: int | None = None


class CourierActionIn(BaseModel):
    courier_id: int = Field(..., gt=0)


class CancelIn(BaseModel):
    customer_id: int = Field(..., gt=0)


@app.exception_handler(pg_errors.UniqueViolation)
@app.exception_handler(pg_errors.SerializationFailure)
@app.exception_handler(pg_errors.DeadlockDetected)
def handle_conflict(_: Request, exc: Exception):
    return JSONResponse(status_code=409, content={"detail": str(exc).splitlines()[0]})


@app.exception_handler(pg_errors.CheckViolation)
@app.exception_handler(pg_errors.ForeignKeyViolation)
@app.exception_handler(pg_errors.RaiseException)
def handle_business_error(_: Request, exc: Exception):
    return JSONResponse(status_code=422, content={"detail": str(exc).splitlines()[0]})


@app.exception_handler(psycopg.OperationalError)
def handle_db_down(_: Request, __: Exception):
    return JSONResponse(status_code=503, content={"detail": "База данных недоступна"})


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/docs")


@app.get("/health")
def health():
    with db.connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


# @app.post("/customers", status_code=201)
# def create_customer(payload: CustomerIn, conn: psycopg.Connection = Depends(get_conn)):
#     customer = Customer(id=None, **payload.model_dump())
#     customer.save(conn)
#     conn.commit()
#     return customer


# @app.post("/customers/{customer_id}/addresses", status_code=201)
# def add_customer_address(
#     customer_id: int, payload: AddressIn, conn: psycopg.Connection = Depends(get_conn)
# ):
#     customer = Customer.get_by_id(conn, customer_id)
#     if not customer:
#         raise HTTPException(status_code=404, detail="Клиент не найден")
#     address = Address(
#         id=None, address_text=payload.address_text, x_m=payload.x_m, y_m=payload.y_m
#     )
#     customer.add_address(conn, address, label=payload.label)
#     conn.commit()
#     return {"id": address.id, "customer_id": customer_id, "label": payload.label}


# @app.get("/customers/{customer_id}/addresses")
# def list_customer_addresses(customer_id: int, conn: psycopg.Connection = Depends(get_conn)):
#     customer = Customer.get_by_id(conn, customer_id)
#     if not customer:
#         raise HTTPException(status_code=404, detail="Клиент не найден")
#     return customer.get_saved_addresses(conn)


# @app.get("/establishments")
# def list_establishments(
#     limit: int = Query(20, ge=1, le=100),
#     offset: int = Query(0, ge=0),
#     conn: psycopg.Connection = Depends(get_conn),
# ):
#     return Establishment.list_all(conn, limit=limit, offset=offset)


# @app.get("/establishments/{establishment_id}/menu")
# def get_menu(establishment_id: int, conn: psycopg.Connection = Depends(get_conn)):
#     est = Establishment.get_by_id(conn, establishment_id)
#     if not est:
#         raise HTTPException(status_code=404, detail="Заведение не найдено")
#     return est.get_menu(conn)


# @app.patch("/couriers/{courier_id}/availability")
# def update_courier(
#     courier_id: int,
#     payload: CourierAvailabilityIn,
#     conn: psycopg.Connection = Depends(get_conn),
# ):
#     courier = Courier.get_by_id(conn, courier_id)
#     if not courier:
#         raise HTTPException(status_code=404, detail="Курьер не найден")
#     courier.update_availability(
#         conn, payload.on_shift, payload.location_x_m, payload.location_y_m
#     )
#     conn.commit()
#     return courier


# @app.post("/sectors/{sector_id}/dispatch")
# def dispatch_sector(sector_id: int, conn: psycopg.Connection = Depends(get_conn)):
#     sector = Sector.get_by_id(conn, sector_id)
#     if not sector:
#         raise HTTPException(status_code=404, detail="Сектор не найден")
#     order_id = sector.dispatch_next_order(conn)
#     conn.commit()
#     return {"sector_id": sector_id, "assigned_order_id": order_id}


# @app.post("/orders", status_code=201)
# def create_order(payload: OrderIn, conn: psycopg.Connection = Depends(get_conn)):
#     order = Order.create(
#         conn,
#         customer_id=payload.customer_id,
#         delivery_address_id=payload.delivery_address_id,
#         establishment_id=payload.establishment_id,
#         items=[i.model_dump() for i in payload.items],
#     )
#     conn.commit()
#     return order


# @app.get("/orders/{order_id}")
# def get_order(order_id: int, conn: psycopg.Connection = Depends(get_conn)):
#     order = Order.get_by_id(conn, order_id)
#     if not order:
#         raise HTTPException(status_code=404, detail="Заказ не найден")
#     assignment = DeliveryAssignment.get_by_order(conn, order_id)
#     return {
#         "order": order,
#         "items": order.get_items(conn),
#         "history": order.get_history(conn),
#         "assignment": assignment,
#     }


# @app.post("/orders/{order_id}/ready")
# def mark_ready(order_id: int, conn: psycopg.Connection = Depends(get_conn)):
#     order = Order.get_by_id(conn, order_id)
#     if not order:
#         raise HTTPException(status_code=404, detail="Заказ не найден")
#     res = order.mark_ready(conn)
#     conn.commit()
#     return res


# @app.post("/orders/{order_id}/pickup")
# def pickup_order(
#     order_id: int, payload: CourierActionIn, conn: psycopg.Connection = Depends(get_conn)
# ):
#     order = Order.get_by_id(conn, order_id)
#     if not order:
#         raise HTTPException(status_code=404, detail="Заказ не найден")
#     res = order.pickup(conn, payload.courier_id)
#     conn.commit()
#     return res


# @app.post("/orders/{order_id}/deliver")
# def deliver_order(
#     order_id: int, payload: CourierActionIn, conn: psycopg.Connection = Depends(get_conn)
# ):
#     order = Order.get_by_id(conn, order_id)
#     if not order:
#         raise HTTPException(status_code=404, detail="Заказ не найден")
#     res = order.deliver(conn, payload.courier_id)
#     conn.commit()
#     return res


# @app.post("/orders/{order_id}/pay")
# def pay_order(order_id: int, conn: psycopg.Connection = Depends(get_conn)):
#     order = Order.get_by_id(conn, order_id)
#     if not order:
#         raise HTTPException(status_code=404, detail="Заказ не найден")
#     res = order.pay(conn)
#     conn.commit()
#     return res


# @app.post("/orders/{order_id}/cancel")
# def cancel_order(
#     order_id: int, payload: CancelIn, conn: psycopg.Connection = Depends(get_conn)
# ):
#     order = Order.get_by_id(conn, order_id)
#     if not order:
#         raise HTTPException(status_code=404, detail="Заказ не найден")
#     res = order.cancel(conn, payload.customer_id)
#     conn.commit()
#     return res
