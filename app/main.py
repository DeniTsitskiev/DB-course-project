from decimal import Decimal
from pathlib import Path
import re
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, StringConstraints
import psycopg
from psycopg import errors as pg_errors

from app.db import Database
from app.models.address import Address
from app.models.courier import Courier
from app.models.customer import Customer
from app.models.delivery import DeliveryAssignment
from app.models.establishment import Establishment, Product
from app.models.order import Order
from app.models.sector import Sector

app = FastAPI(title="Delivery API (OOP)", version="1.0.0")
db = Database()


def get_conn():
    with db.connection() as conn:
        yield conn


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Price = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
OrderStatus = Literal["placed", "awaiting_courier", "courier_assigned",
                      "out_for_delivery", "delivered", "cancelled"]


class CustomerIn(BaseModel):
    first_name: Text
    last_name: Text
    phone: Text
    email: Text | None = None


class CustomerPatch(BaseModel, extra="forbid"):
    first_name: Text | None = None
    last_name: Text | None = None
    phone: Text | None = None
    email: Text | None = None


class EstablishmentIn(BaseModel):
    name: Text
    phone: Text
    address_id: int = Field(gt=0)


class PriceIn(BaseModel):
    current_price: Price


class ProductIn(PriceIn):
    name: Text
    description: str | None = None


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
    delivery_comment: str | None = None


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
    """Перенаправляет на страницу Swagger UI."""
    return RedirectResponse(url="/docs")


@app.get("/health", tags=["Система"])
def health():
    """Проверяет подключение API к базе данных."""
    with db.connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


@app.post("/customers", status_code=201, tags=["Клиенты и адреса"])
def create_customer(payload: CustomerIn, conn: psycopg.Connection = Depends(get_conn)):
    """Регистрирует клиента и возвращает его данные."""
    customer = Customer(id=None, **payload.model_dump())
    customer.save(conn)
    conn.commit()
    return customer


@app.get("/customers", tags=["Клиенты и адреса"])
def list_customers(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                   conn: psycopg.Connection = Depends(get_conn)):
    """Возвращает страницу клиентов без архивных записей."""
    return Customer.active_page(conn, limit, offset)


@app.patch("/customers/{customer_id}", tags=["Клиенты и адреса"])
def update_customer(customer_id: int, payload: CustomerPatch, conn=Depends(get_conn)):
    """Обновляет указанные поля клиента. Чтобы убрать почту, передайте email со значением null."""
    changes = payload.model_dump(exclude_unset=True)
    if not changes or any(v is None and k != "email" for k, v in changes.items()):
        raise HTTPException(422, "Укажите данные для изменения. Очистить можно только email")
    customer = Customer.update(conn, customer_id, changes)
    if not customer:
        raise HTTPException(404, "Клиент не найден")
    conn.commit()
    return customer


@app.delete("/customers/{customer_id}", status_code=204, tags=["Клиенты и адреса"])
def archive_customer(customer_id: int, conn=Depends(get_conn)):
    """Архивирует клиента с сохранением заказов."""
    customer = Customer.get_by_id(conn, customer_id)
    if not customer or customer.archived_at:
        raise HTTPException(404, "Клиент не найден")
    customer.archive(conn)
    conn.commit()


@app.post("/customers/{customer_id}/addresses", status_code=201, tags=["Клиенты и адреса"])
def add_customer_address(
    customer_id: int, payload: AddressIn, conn: psycopg.Connection = Depends(get_conn)
):
    """Создаёт адрес и сохраняет его в списке адресов клиента."""
    customer = Customer.get_by_id(conn, customer_id)
    if not customer or customer.archived_at:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    address = Address(
        id=None, address_text=payload.address_text, x_m=payload.x_m, y_m=payload.y_m
    )
    customer.add_address(conn, address, label=payload.label)
    conn.commit()
    return {"id": address.id, "customer_id": customer_id, "label": payload.label}


@app.get("/customers/{customer_id}/addresses", tags=["Клиенты и адреса"])
def list_customer_addresses(customer_id: int, conn: psycopg.Connection = Depends(get_conn)):
    """Возвращает сохранённые адреса клиента."""
    customer = Customer.get_by_id(conn, customer_id)
    if not customer or customer.archived_at:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    return customer.get_saved_addresses(conn)


@app.post("/establishments", status_code=201, tags=["Заведения и меню"])
def create_establishment(payload: EstablishmentIn, conn=Depends(get_conn)):
    """Создаёт заведение по идентификатору существующего адреса."""
    shop = Establishment(id=None, **payload.model_dump())
    shop.save(conn)
    conn.commit()
    return shop


@app.get("/establishments", tags=["Заведения и меню"])
def list_establishments(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    conn: psycopg.Connection = Depends(get_conn),
):
    """Возвращает страницу списка заведений с учётом limit и offset."""
    return Establishment.list_all(conn, limit=limit, offset=offset)


@app.get("/establishments/{establishment_id}/menu", tags=["Заведения и меню"])
def get_menu(establishment_id: int, conn: psycopg.Connection = Depends(get_conn)):
    """Показывает меню выбранного заведения."""
    est = Establishment.get_by_id(conn, establishment_id)
    if not est or est.archived_at:
        raise HTTPException(status_code=404, detail="Заведение не найдено")
    return est.get_menu(conn)


@app.post("/establishments/{establishment_id}/menu", status_code=201, tags=["Заведения и меню"])
def add_product(establishment_id: int, payload: ProductIn, conn=Depends(get_conn)):
    """Добавляет товар в меню действующего заведения."""
    shop = Establishment.get_by_id(conn, establishment_id)
    if not shop or shop.archived_at:
        raise HTTPException(404, "Заведение не найдено")
    product = Product(id=None, establishment_id=establishment_id, **payload.model_dump())
    product.save(conn)
    conn.commit()
    return product


@app.patch("/products/{product_id}", tags=["Заведения и меню"])
def update_price(product_id: int, payload: PriceIn, conn=Depends(get_conn)):
    """Меняет цену в меню. В оформленных заказах цена сохраняется."""
    product = Product.get_by_id(conn, product_id)
    if not product or not product.update_price(conn, payload.current_price):
        raise HTTPException(404, "Товар не найден")
    conn.commit()
    return product


@app.delete("/products/{product_id}", status_code=204, tags=["Заведения и меню"])
def archive_product(product_id: int, conn=Depends(get_conn)):
    """Убирает товар из меню."""
    product = Product.get_by_id(conn, product_id)
    if not product or product.archived_at:
        raise HTTPException(404, "Товар не найден")
    product.archive(conn)
    conn.commit()


@app.get("/couriers", tags=["Курьеры и секторы"])
def list_couriers(conn=Depends(get_conn)):
    """Показывает смену, транспорт и текущую занятость курьеров."""
    return Courier.workload(conn)


@app.patch("/couriers/{courier_id}/availability", tags=["Курьеры и секторы"])
def update_courier(
    courier_id: int,
    payload: CourierAvailabilityIn,
    conn: psycopg.Connection = Depends(get_conn),
):
    """Обновляет статус смены курьера и его координаты, если они переданы."""
    courier = Courier.get_by_id(conn, courier_id)
    if not courier:
        raise HTTPException(status_code=404, detail="Курьер не найден")
    courier.update_availability(
        conn, payload.on_shift, payload.location_x_m, payload.location_y_m
    )
    conn.commit()
    return courier


@app.post("/sectors/{sector_id}/dispatch", tags=["Курьеры и секторы"])
def dispatch_sector(sector_id: int, conn: psycopg.Connection = Depends(get_conn)):
    """Пытается назначить курьера следующему заказу из очереди сектора."""
    sector = Sector.get_by_id(conn, sector_id)
    if not sector:
        raise HTTPException(status_code=404, detail="Сектор не найден")
    order_id = sector.dispatch_next_order(conn)
    conn.commit()
    return {"sector_id": sector_id, "assigned_order_id": order_id}


@app.post("/orders", status_code=201, tags=["Заказы"])
def create_order(payload: OrderIn, conn: psycopg.Connection = Depends(get_conn)):
    """Оформляет заказ и фиксирует цены товаров на момент покупки."""
    order = Order.create(
        conn,
        customer_id=payload.customer_id,
        delivery_address_id=payload.delivery_address_id,
        establishment_id=payload.establishment_id,
        items=[i.model_dump() for i in payload.items],
        delivery_comment=payload.delivery_comment,
    )
    conn.commit()
    return order


@app.get("/orders", tags=["Заказы"])
def list_orders(
    status: OrderStatus | None = None,
    customer_id: int | None = Query(None, gt=0),
    sort: Literal["asc", "desc"] = "desc",
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    conn=Depends(get_conn),
):
    """Фильтрует заказы по статусу и клиенту, сортирует по дате оформления."""
    return Order.page(conn, status, customer_id, sort, limit, offset)


@app.get("/orders/{order_id}", tags=["Заказы"])
def get_order(order_id: int, conn: psycopg.Connection = Depends(get_conn)):
    """Возвращает заказ, его позиции, историю статусов и назначение курьера."""
    order = Order.get_by_id(conn, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    assignment = DeliveryAssignment.get_by_order(conn, order_id)
    return {
        "order": order,
        "items": order.get_items(conn),
        "history": order.get_history(conn),
        "assignment": assignment,
    }


@app.post("/orders/{order_id}/ready", tags=["Заказы"])
def mark_ready(order_id: int, conn: psycopg.Connection = Depends(get_conn)):
    """Отмечает готовность заказа и ищет курьера. Если свободных нет, заказ ждёт в очереди."""
    order = Order.get_by_id(conn, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    res = order.mark_ready(conn)
    conn.commit()
    return res


@app.post("/orders/{order_id}/pickup", tags=["Заказы"])
def pickup_order(
    order_id: int, payload: CourierActionIn, conn: psycopg.Connection = Depends(get_conn)
):
    """Подтверждает, что назначенный курьер забрал заказ из заведения."""
    order = Order.get_by_id(conn, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    res = order.pickup(conn, payload.courier_id)
    conn.commit()
    return res


@app.post("/orders/{order_id}/deliver", tags=["Заказы"])
def deliver_order(
    order_id: int, payload: CourierActionIn, conn: psycopg.Connection = Depends(get_conn)
):
    """Подтверждает вручение заказа клиенту."""
    order = Order.get_by_id(conn, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    res = order.deliver(conn, payload.courier_id)
    conn.commit()
    return res


@app.post("/orders/{order_id}/pay", tags=["Заказы"])
def pay_order(order_id: int, conn: psycopg.Connection = Depends(get_conn)):
    """Отмечает оплату после вручения заказа. Повторный вызов сохраняет время первой оплаты."""
    order = Order.get_by_id(conn, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    res = order.pay(conn)
    conn.commit()
    return res


@app.post("/orders/{order_id}/cancel", tags=["Заказы"])
def cancel_order(
    order_id: int, payload: CancelIn, conn: psycopg.Connection = Depends(get_conn)
):
    """Отменяет заказ по запросу его владельца до назначения курьера."""
    order = Order.get_by_id(conn, order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    res = order.cancel(conn, payload.customer_id)
    conn.commit()
    return res


# Номера запросов совпадают с заголовками в analytics.sql.
analytics = (Path(__file__).resolve().parents[1] / "analytics.sql").read_text(encoding="utf-8")
reports = re.split(r"^-- \d+\. .*\n", analytics, flags=re.MULTILINE)


@app.get("/reports/daily-sales", tags=["Отчёты"])
def daily_sales(conn=Depends(get_conn)):
    """Показывает динамику выручки на момент обновления mv_daily_sales."""
    return conn.execute(reports[8]).fetchall()


@app.get("/reports/courier-efficiency", tags=["Отчёты"])
def courier_efficiency(conn=Depends(get_conn)):
    """Сравнивает скорость работы курьеров внутри каждого сектора."""
    return conn.execute(reports[9]).fetchall()


@app.get("/reports/sector-workload", tags=["Отчёты"])
def sector_workload(conn=Depends(get_conn)):
    """Показывает нагрузку, отмены и среднее ожидание курьера по секторам."""
    return conn.execute(reports[10]).fetchall()
