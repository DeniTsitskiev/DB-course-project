import os
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import errors, sql
from sqlalchemy.engine import make_url

from app.main import app
from scripts.bootstrap import provision_role
from test_migrations import PostgresTestCase


class ApiTests(PostgresTestCase):
    def setUp(self):
        super().setUp()
        self.upgrade("head")
        self.role = f"delivery_api_{uuid4().hex}"
        password = f"{uuid4().hex}#@!"
        provision_role(self.connection, self.role, password)
        self.addCleanup(self.drop_application_role)
        self.app_dsn = make_url(self.dsn).set(username=self.role, password=password).render_as_string(hide_password=False)

        environment = patch.dict(os.environ, DELIVERY_APP_DATABASE_URL=self.app_dsn)
        environment.start()
        self.addCleanup(environment.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def drop_application_role(self):
        with self.connection.transaction():
            role = sql.Identifier(self.role)
            self.connection.execute(sql.SQL("DROP OWNED BY {}").format(role))
            self.connection.execute(sql.SQL("DROP ROLE {}").format(role))

    def request(self, method, path, expected=200, **kwargs):
        response = self.client.request(method, path, **kwargs)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json() if expected != 204 else None

    def test_customer_order_and_delivery_workflow(self):
        self.assertEqual(self.request("GET", "/health"), {"status": "ok"})
        customer = self.request("POST", "/customers", 201, json={
            "first_name": "Анна", "last_name": "Тестова", "phone": "+7 (000) 000-00-01",
        })
        self.assertEqual(customer["phone"], "+70000000001")
        customer_id = customer["id"]
        self.request("POST", "/customers", 409, json={
            "first_name": "Другая", "last_name": "Тестова", "phone": "+70000000001",
        })

        address_path = f"/customers/{customer_id}/addresses"
        address = self.request("POST", address_path, 201, json={
            "address_text": "Граница сектора", "x_m": 1500, "y_m": 0, "label": "Дом",
        })
        address_id = address["id"]
        updated = self.request("PATCH", f"{address_path}/{address_id}", json={"label": "Квартира"})
        self.assertEqual(updated["label"], "Квартира")
        self.assertEqual(self.request("GET", address_path, params={"q": "квартира"})["items"][0]["id"], address_id)

        establishment = self.request("POST", "/establishments", 201, json={
            "name": "Кухня", "phone": "+70000000002",
            "address": {"address_text": "Точка забора", "x_m": 900, "y_m": 0},
        })
        product = self.request("POST", "/products", 201, json={
            "establishment_id": establishment["id"], "name": "Суп", "current_price": "199.50",
        })
        sectors = self.request("GET", "/sectors")["items"]
        sector_id = next(s["id"] for s in sectors if (s["grid_column"], s["grid_row"]) == (1, 0))
        courier = self.request("POST", "/couriers", 201, json={
            "sector_id": sector_id, "first_name": "Иван", "last_name": "Курьеров", "phone": "+70000000003",
        })
        courier_id = courier["id"]

        payload = {
            "customer_id": customer_id, "delivery_address_id": address_id, "establishment_id": establishment["id"],
            "items": [{"product_id": product["id"], "quantity": 2}],
        }
        self.request("POST", "/orders", 422, json={**payload, "items": []})
        first = self.request("POST", "/orders", 201, json=payload)
        first_id = first["order_id"]
        self.assertEqual(first["sector_id"], sector_id)
        self.assertEqual(Decimal(str(first["order_total"])), Decimal("399.00"))
        self.assertEqual(self.request("POST", f"/orders/{first_id}/ready")["status"], "awaiting_courier")
        self.assertEqual(self.request("GET", "/reports/dispatch_queue")[0]["order_id"], first_id)

        available = self.request("PATCH", f"/couriers/{courier_id}/availability", json={
            "on_shift": True, "x_m": 950, "y_m": 0,
        })
        self.assertEqual(available["dispatch"], {"order_id": first_id, "retry_needed": False})
        self.assertEqual(self.request("GET", f"/orders/{first_id}")["courier_id"], courier_id)

        second_id = self.request("POST", "/orders", 201, json=payload)["order_id"]
        self.assertEqual(self.request("POST", f"/orders/{second_id}/ready")["status"], "awaiting_courier")
        self.assertIsNotNone(self.request("POST", f"/orders/{first_id}/pay")["paid_at"])
        self.request("POST", f"/orders/{first_id}/pickup", 404, json={"courier_id": courier_id + 1})
        self.request("POST", f"/orders/{first_id}/pickup", json={"courier_id": courier_id})
        finished = self.request("POST", f"/orders/{first_id}/deliver", json={"courier_id": courier_id})
        self.assertEqual(finished["status"], "delivered")
        self.assertEqual(finished["dispatch"]["order_id"], second_id)
        self.assertEqual([event["new_status"] for event in finished["history"]],
                         ["placed", "awaiting_courier", "courier_assigned", "out_for_delivery", "delivered"])

        page = self.request("GET", "/orders", params={"customer_id": customer_id, "limit": 1})
        self.assertTrue(page["has_more"])
        self.assertEqual(page["items"][0]["order_id"], second_id)
        self.assertEqual(self.request("GET", "/reports/customer_orders", params={
            "customer_id": customer_id, "status": "delivered",
        })[0]["order_id"], first_id)
        self.request("DELETE", f"{address_path}/{address_id}", 204)
        self.assertEqual(self.request("GET", address_path)["items"], [])
        self.assertEqual(self.request("GET", f"/orders/{first_id}")["delivery_address_id"], address_id)

    def test_catalog_reports_and_restricted_role(self):
        spec = self.request("GET", "/openapi.json")
        self.assertIn("/reports/weekly_establishment_revenue", spec["paths"])
        self.assertEqual(self.client.get("/docs").status_code, 200)
        establishment = self.request("POST", "/establishments", 201, json={
            "name": "Кухня", "phone": "+70000000002",
            "address": {"address_text": "Заведение", "x_m": 900, "y_m": 100},
        })
        product = self.request("POST", "/products", 201, json={
            "establishment_id": establishment["id"], "name": "Чай", "current_price": "75.50",
        })
        self.request("PATCH", f'/products/{product["id"]}', json={"current_price": "80.00"})
        self.assertEqual(self.connection.execute("""
            SELECT old_data->>'current_price', new_data->>'current_price'
            FROM audit_log WHERE entity_name = 'products' AND operation = 'UPDATE'
        """).fetchone(), ("75.50", "80.00"))

        self.request("GET", "/products", 422, params={"sort": "bad_column"})
        report = self.request("GET", "/reports/weekly_establishment_revenue", params={
            "from_date": "2026-11-09", "to_date": "2026-11-16",
        })
        self.assertEqual(Decimal(str(report[0]["revenue"])), 0)
        self.request("GET", "/reports/weekly_establishment_revenue", 422, params={
            "from_date": "2026-11-10", "to_date": "2026-11-16",
        })

        self.request("DELETE", f'/products/{product["id"]}', 204)
        self.assertEqual(self.request("GET", "/products")["items"], [])
        self.assertEqual(self.request("GET", "/products", params={"archived": True})["items"][0]["id"], product["id"])
        vehicle = self.request("POST", "/vehicles", 201, json={
            "plate_number": "TEST-1", "model": "Учебный фургон", "load_capacity_kg": "150.00",
        })
        self.request("DELETE", f'/vehicles/{vehicle["id"]}', 204)

        with psycopg.connect(self.app_dsn, autocommit=True) as application:
            self.assertEqual(application.execute("SELECT current_user").fetchone()[0], self.role)
            with self.assertRaises(errors.InsufficientPrivilege):
                application.execute("UPDATE orders SET status = 'delivered'")
            with self.assertRaises(errors.InsufficientPrivilege):
                application.execute("SELECT * FROM audit_log")
            with self.assertRaises(errors.InsufficientPrivilege):
                application.execute("SELECT assign_courier(1)")
