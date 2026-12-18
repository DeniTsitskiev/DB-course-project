from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import json
import os
import allure
import httpx
import pytest
import psycopg
from fastapi.testclient import TestClient

from app.main import app, db
from app.models.address import Address
from app.models.customer import Customer
from app.models.order import Order


def attach_json(name: str, data) -> None:
    """Прикрепляет JSON-снимок ответа API или состояния БД к отчёту Allure."""
    allure.attach(
        json.dumps(data, ensure_ascii=False, indent=2, default=str),
        name=name,
        attachment_type=allure.attachment_type.JSON,
    )


@pytest.fixture(scope="module")
def client():
    """Если задана API_BASE_URL — бьёт в реальный сервер, иначе использует TestClient."""
    base_url = os.getenv("API_BASE_URL")
    if base_url:
        with httpx.Client(base_url=base_url, timeout=10.0) as c:
            yield c
    else:
        with TestClient(app) as c:
            yield c


@allure.feature("Транзакции и ООП-слой")
@allure.story("Атомарность и откат (ROLLBACK)")
@allure.title("Откат создания клиента и адреса при работе напрямую через ООП-классы")
def test_oop_customer_and_address_rollback():
    with allure.step("Создаём клиента и адрес внутри транзакции, затем выполняем rollback"):
        with db.connection() as conn:
            customer = Customer(
                id=None, first_name="Тест", last_name="Откат", phone="+79990001122"
            )
            customer.save(conn)
            addr = Address(id=None, address_text="ул. Вне зоны",
                           x_m=3000, y_m=0)
            customer.add_address(conn, addr, label="Тест")
            attach_json(
                "Состояние ДО rollback (внутри транзакции)",
                {"customer_id": customer.id, "address_id": addr.id},
            )
            conn.rollback()

    with allure.step("Проверяем в новом соединении, что клиент не сохранился в БД"):
        with db.connection() as conn:
            found = Customer.get_by_id(conn, customer.id)
            attach_json(
                "Результат SELECT после rollback",
                {"customer_id": customer.id, "found_in_db": found},
            )
            assert found is None


@allure.feature("Ограничения целостности")
@allure.story("Бизнес-правило зоны доставки")
@allure.title("Запрет оформления заказа на адрес вне сетки [-3000, 3000) -> HTTP 422")
def test_api_out_of_zone_order_422(client):
    with allure.step("1. Сохраняем адрес с координатой x_m=3000 (вне допустимой зоны)"):
        addr_resp = client.post(
            "/customers/1/addresses",
            json={"address_text": "Дальний адрес",
                  "x_m": 3000, "y_m": 0, "label": "Вне зоны"},
        )
        attach_json("Созданный адрес (вне зоны)", addr_resp.json())
        assert addr_resp.status_code == 201
        bad_addr_id = addr_resp.json()["id"]

    with allure.step("2. Пытаемся оформить заказ на этот адрес — ожидаем HTTP 422"):
        order_resp = client.post(
            "/orders",
            json={
                "customer_id": 1,
                "delivery_address_id": bad_addr_id,
                "establishment_id": 1,
                "items": [{"product_id": 1, "quantity": 1}],
            },
        )
        attach_json(
            "Ответ API при нарушении ограничения зоны",
            {"status_code": order_resp.status_code, "body": order_resp.json()},
        )
        assert order_resp.status_code == 422


@allure.feature("Жизненный цикл заказа")
@allure.story("Сквозной бизнес-сценарий")
@allure.title("Полный цикл заказа: placed -> ready -> pickup -> deliver -> pay")
def test_api_full_order_lifecycle(client):
    with allure.step("1. Создание заказа (статус placed)"):
        create_resp = client.post(
            "/orders",
            json={
                "customer_id": 1,
                "delivery_address_id": 1,
                "establishment_id": 1,
                "items": [{"product_id": 1, "quantity": 2}],
            },
        )
        assert create_resp.status_code == 201
        order_id = create_resp.json()["id"]
        attach_json("Состояние БД: после create_order",
                    client.get(f"/orders/{order_id}").json())

    with allure.step("2. Заведение помечает заказ готовым (mark_order_ready)"):
        assert client.post(f"/orders/{order_id}/pay").status_code == 422
        ready_resp = client.post(f"/orders/{order_id}/ready")
        assert ready_resp.status_code == 200
        detail = client.get(f"/orders/{order_id}").json()
        attach_json("Состояние БД: после mark_order_ready", detail)
        assert len(detail["items"]) == 1
        assert len(detail["history"]) == 2

    assignment = detail["assignment"]
    assert assignment is not None
    cid = assignment["courier_id"]
    with allure.step(f"3. Курьер #{cid} забирает заказ (pickup -> out_for_delivery)"):
        pickup_resp = client.post(
            f"/orders/{order_id}/pickup", json={"courier_id": cid})
        assert pickup_resp.status_code == 200
        attach_json("Состояние БД: после pickup",
                    client.get(f"/orders/{order_id}").json())

    with allure.step(f"4. Курьер #{cid} вручает заказ (deliver -> delivered)"):
        deliver_resp = client.post(
            f"/orders/{order_id}/deliver", json={"courier_id": cid})
        assert deliver_resp.status_code == 200
        after_deliver = client.get(f"/orders/{order_id}").json()
        attach_json("Состояние БД: после deliver", after_deliver)
        assert after_deliver["order"]["status"] == "delivered"

    with allure.step("5. Учебная отметка об оплате (mark_order_paid)"):
        pay_resp = client.post(f"/orders/{order_id}/pay")
        assert pay_resp.status_code == 200
        final_state = client.get(f"/orders/{order_id}").json()
        attach_json("Состояние БД: финальное (после pay)", final_state)
        assert final_state["order"]["paid_at"] is not None
        assert len(final_state["history"]) == 4


@allure.feature("Конкурентный доступ")
@allure.story("Защита от двойного назначения курьера")
@allure.title("Два заказа одновременно переходят в ready — курьер не получает оба")
def test_api_concurrent_ready_no_double_assign(client):
    def make_order() -> int:
        r = client.post(
            "/orders",
            json={
                "customer_id": 1,
                "delivery_address_id": 1,
                "establishment_id": 1,
                "items": [{"product_id": 1, "quantity": 1}],
            },
        )
        assert r.status_code == 201
        return r.json()["id"]

    with allure.step("1. Создаём два заказа в одном секторе"):
        id1, id2 = make_order(), make_order()
        attach_json("Созданные заказы", {"order_1": id1, "order_2": id2})

    with allure.step("2. Одновременно вызываем /ready из двух потоков"):
        def call_ready(oid: int):
            base_url = os.getenv("API_BASE_URL")
            if base_url:
                with httpx.Client(base_url=base_url, timeout=10.0) as c:
                    return c.post(f"/orders/{oid}/ready")
            with TestClient(app) as c:
                return c.post(f"/orders/{oid}/ready")

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1, r2 = list(pool.map(call_ready, [id1, id2]))

        assert r1.status_code == 200 and r2.status_code == 200

    with allure.step("3. Проверяем, что один курьер не назначен сразу на два заказа"):
        a1 = client.get(f"/orders/{id1}").json()["assignment"]
        a2 = client.get(f"/orders/{id2}").json()["assignment"]
        attach_json(
            "Итоговые назначения в delivery_assignments",
            {"order_1_assignment": a1, "order_2_assignment": a2},
        )
        assert sum(a is not None for a in (a1, a2)) == 1
        states = [client.get(f"/orders/{oid}").json()["order"]["status"] for oid in (id1, id2)]
        assert sorted(states) == ["awaiting_courier", "courier_assigned"]

    for oid, assignment in ((id1, a1), (id2, a2)):
        if assignment:
            for action in ("pickup", "deliver"):
                response = client.post(
                    f"/orders/{oid}/{action}", json={"courier_id": assignment["courier_id"]}
                )
                assert response.status_code == 200
        else:
            assert client.post(f"/orders/{oid}/cancel", json={"customer_id": 1}).status_code == 200


@allure.feature("Доставка")
@allure.title("После вручения курьер получает ожидающий заказ через dispatch")
def test_dispatch_waiting_order(client):
    # На исходной базе два заказа делят одного курьера в одном секторе.
    payload = {"customer_id": 1, "delivery_address_id": 1, "establishment_id": 1,
               "items": [{"product_id": 1, "quantity": 1}]}
    first = client.post("/orders", json=payload).json()
    second = client.post("/orders", json=payload).json()
    dispatch = f"/sectors/{first['sector_id']}/dispatch"
    courier = client.post(f"/orders/{first['id']}/ready").json()["courier_id"]
    assert client.post(f"/orders/{second['id']}/ready").json()["status"] == "awaiting_courier"
    assert client.post(dispatch).json()["assigned_order_id"] is None

    for order in (first, second):
        path = f"/orders/{order['id']}"
        if order is second:
            assert client.post(dispatch).json()["assigned_order_id"] == second["id"]
            assert client.get(path).json()["assignment"]["courier_id"] == courier
        for action in ("pickup", "deliver"):
            assert client.post(f"{path}/{action}", json={"courier_id": courier}).status_code == 200


def create_test_order(conn):
    return Order.create(conn, 1, 1, 1, [{"product_id": 1, "quantity": 1}])


def order_state(conn, order):
    row = conn.execute(
        """SELECT o.status, o.ready_at, d.courier_id
           FROM orders o LEFT JOIN delivery_assignments d ON d.order_id = o.id
           WHERE o.id = %s""", (order.id,),
    ).fetchone()
    row["history"] = [entry.new_status for entry in order.get_history(conn)]
    attach_json(f"Состояние заказа {order.id}", row)
    return row


@allure.feature("Транзакции и ООП-слой")
@allure.title("Ошибка оплаты до вручения откатывает назначение курьера")
def test_ready_order_rollback():
    with db.connection() as conn:
        order = create_test_order(conn)
        conn.commit()
        # Сохраняем заказ отдельно, чтобы откат затронул только готовность и оплату.
        before = order_state(conn, order)
        result = order.mark_ready(conn)
        assigned = order_state(conn, order)
        assert assigned["courier_id"] == result["courier_id"] is not None
        assert assigned["ready_at"] is not None
        assert assigned["history"] == ["placed", "courier_assigned"]
        with pytest.raises(psycopg.errors.RaiseException, match="Оплатить можно только"):
            order.pay(conn)
        conn.rollback()

    with db.connection() as observer:
        assert order_state(observer, order) == before
        order.cancel(observer, order.customer_id)


@allure.feature("Конкурентный доступ")
@allure.title("Два заказа претендуют на одного курьера, SKIP LOCKED отправляет второй в очередь")
def test_concurrent_assignment_anomaly():
    with db.connection() as a, db.connection() as b:
        first, second = create_test_order(a), create_test_order(a)
        a.commit()
        assert a.info.backend_pid != b.info.backend_pid
        b.execute("SET LOCAL lock_timeout = '2s'")

        # Моделируем назначения без блокировки в памяти, сохраняя индекс в БД.
        query = """SELECT courier_id FROM v_courier_workload
                   WHERE sector_id = %s AND availability = 'Свободен'"""
        candidates = a.execute(query, (first.sector_id,)).fetchall()
        assert len(candidates) == 1
        courier = candidates[0]["courier_id"]
        assert first.mark_ready(a)["courier_id"] == courier
        # Пока A удерживает строку, обычный SELECT в B всё ещё видит курьера свободным.
        other = b.execute(query, (second.sector_id,)).fetchone()
        assert other["courier_id"] == courier
        attach_json("Выбор без блокировки", {first.id: courier, second.id: other["courier_id"]})
        assert second.mark_ready(b)["status"] == "awaiting_courier"
        b.commit()
        a.commit()

        assigned = order_state(b, first)
        waiting = order_state(b, second)
        assert assigned["status"] == "courier_assigned"
        assert waiting["status"] == "awaiting_courier"
        assert assigned["courier_id"] == courier
        assert assigned["history"] == ["placed", "courier_assigned"]
        assert waiting["courier_id"] is None
        assert waiting["history"] == ["placed", "awaiting_courier"]
        first.pickup(b, courier)
        first.deliver(b, courier)
        second.cancel(b, second.customer_id)


@allure.feature("Конкурентный доступ")
@allure.title("Уникальный индекс отклоняет повторное назначение по устаревшему снимку")
def test_transaction_conflict():
    with db.connection() as a, db.connection() as b:
        first, second = create_test_order(a), create_test_order(a)
        a.commit()
        # B запоминает состояние до назначения. После COMMIT в A блокировка уже снята,
        # но B в REPEATABLE READ ещё не видит запись о занятости курьера.
        b.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        before = order_state(b, second)
        courier = first.mark_ready(a)["courier_id"]
        assert courier is not None
        a.commit()

        with pytest.raises(psycopg.errors.UniqueViolation) as error:
            second.mark_ready(b)
        b.rollback()
        assert error.value.sqlstate == "23505"
        assert error.value.diag.constraint_name == "uq_active_courier_delivery"
        attach_json("Конфликт назначения", {"SQLSTATE": error.value.sqlstate,
                                           "index": error.value.diag.constraint_name})
        assert order_state(b, second) == before
        assert order_state(b, first)["courier_id"] == courier
        first.pickup(b, courier)
        first.deliver(b, courier)
        second.cancel(b, second.customer_id)


@pytest.mark.parametrize("items", [
    [],
    [{"product_id": 1, "quantity": 1}, {"product_id": -1, "quantity": 1}],
])
def test_invalid_order_is_atomic(items):
    counts = """
        SELECT (SELECT count(*) FROM orders) AS orders,
               (SELECT count(*) FROM order_items) AS items,
               (SELECT count(*) FROM order_status_history) AS history
    """
    with db.connection() as conn:
        before = conn.execute(counts).fetchone()
        with pytest.raises(psycopg.errors.RaiseException):
            with conn.transaction():
                conn.execute("SELECT create_order(1, 1, 1, %s::jsonb)", (json.dumps(items),))
        assert conn.execute(counts).fetchone() == before


@allure.feature("Клиенты")
def test_customer_crud(client):
    data = {"first_name": "Анна", "last_name": "Орлова", "phone": str(uuid4())}
    response = client.post("/customers", json=data)
    assert response.status_code == 201
    cid = response.json()["id"]
    # Повторный телефон нарушает UNIQUE. API должен вернуть конфликт.
    assert client.post("/customers", json=data).status_code == 409
    path = f"/customers/{cid}"
    assert client.patch(path, json={"phone": None}).status_code == 422
    updated = client.patch(path, json={"first_name": "Елена"}).json()
    assert updated["first_name"] == "Елена" and updated["phone"] == data["phone"]
    assert any(c["id"] == cid for c in client.get("/customers").json())
    assert client.delete(path).status_code == 204
    assert all(c["id"] != cid for c in client.get("/customers").json())
    assert client.patch(path, json={"first_name": "Анна"}).status_code == 404


@allure.feature("Меню и заказы")
def test_menu_and_order_history(client):
    shop = client.post("/establishments", json={
        "address_id": 1, "name": "Тестовое кафе", "phone": str(uuid4())
    })
    assert shop.status_code == 201
    sid = shop.json()["id"]
    menu = f"/establishments/{sid}/menu"
    assert client.post(menu, json={"name": "Чай", "current_price": -1}).status_code == 422
    product = client.post(menu, json={"name": "Чай", "current_price": 100})
    assert product.status_code == 201
    pid = product.json()["id"]
    path = f"/products/{pid}"
    order = {"customer_id": 1, "establishment_id": sid, "delivery_address_id": 1,
             "items": [{"product_id": pid, "quantity": 2}]}
    oid = client.post("/orders", json=order).json()["id"]
    assert client.patch(path, json={"current_price": 150}).status_code == 200
    assert float(client.get(menu).json()[0]["current_price"]) == 150
    assert client.delete(path).status_code == 204
    assert client.get(menu).json() == []
    assert client.patch(path, json={"current_price": 50}).status_code == 404
    assert client.post("/orders", json=order).status_code == 422
    assert float(client.get(f"/orders/{oid}").json()["items"][0]["unit_price"]) == 100
    assert client.post(f"/orders/{oid}/cancel", json={"customer_id": 1}).status_code == 200


@allure.feature("Фильтры и отчёты")
def test_order_filters(client):
    order = {"customer_id": 1, "establishment_id": 1, "delivery_address_id": 1,
             "items": [{"product_id": 1, "quantity": 1}]}
    ids = [client.post("/orders", json=order).json()["id"] for _ in range(2)]
    for oid in ids:
        assert client.post(f"/orders/{oid}/cancel", json={"customer_id": 1}).status_code == 200
    url = "/orders?status=cancelled&customer_id=1&limit=1&sort=desc"
    for offset, oid in enumerate(reversed(ids)):
        page = client.get(f"{url}&offset={offset}").json()
        assert [r["order_id"] for r in page] == [oid]
    assert client.get("/orders?sort=asc").status_code == 200
    assert client.get("/orders?customer_id=999999").json() == []
    assert client.get("/orders?sort=invalid").status_code == 422
    assert client.get("/orders?status=invalid").status_code == 422


@pytest.mark.parametrize("path,key", [
    ("/couriers", "availability"),
    ("/reports/daily-sales", "revenue"),
    ("/reports/courier-efficiency", "on_time_pct"),
    ("/reports/sector-workload", "orders_per_courier"),
])
def test_lists_and_reports(client, path, key):
    response = client.get(path)
    assert response.status_code == 200
    assert isinstance(response.json(), list)
    assert all(key in row for row in response.json())
