# Курсовой проект «Доставка» (OOP FastAPI + PostgreSQL)

Информационная система для управления доставкой заказов из заведений. Основная бизнес-логика, ограничения целостности, транзакции и защита от конкурентного доступа реализованы на стороне **PostgreSQL 17**, а **FastAPI** предоставляет REST API поверх ООП-моделей сущностей.

---

## 1. Архитектура и структура проекта

```text
├── app/
│   ├── db.py                  # Класс Database (подключение под ролью delivery_app)
│   ├── main.py                # FastAPI-приложение, эндпоинты и маппинг ошибок БД -> HTTP
│   └── models/
│       ├── base.py            # Базовый класс BaseEntity (общие методы CRUD)
│       ├── address.py         # Address
│       ├── customer.py        # Customer, CustomerAddress (M:N)
│       ├── establishment.py   # Establishment, Product
│       ├── sector.py          # Sector, Vehicle
│       ├── courier.py         # Courier
│       ├── order.py           # Order, OrderItem, OrderStatusHistory
│       └── delivery.py        # DeliveryAssignment
├── tests/
│   └── test_oop_api.py        # pytest-тесты бизнес-логики с отчётами Allure
├── schema.sql                 # SQL-схема (таблицы, сетка 4x4, функции, роль, демо-данные)
└── README.md
```

---

## 2. Требования к окружению

* **Python 3.10+** (проверено на 3.12 / 3.13)
* **Docker Desktop / Docker Engine** (для контейнера с PostgreSQL 17)
* **Allure CLI** (опционально, для просмотра HTML-отчёта тестов):
  * Через Scoop (Windows): `scoop install allure`
  * Через Winget (Windows): `winget install Qameta.Allure`

---

## 3. Переменные окружения

Секреты и строки подключения **не хранятся в исходном коде** (требование ТЗ) и передаются через переменные окружения.

| Переменная | Обязательна | Назначение | Пример значения |
| --- | :---: | --- | --- |
| `DELIVERY_APP_DATABASE_URL` | **Да** (для API и тестов) | Строка подключения `psycopg` под ограниченной прикладной ролью `delivery_app` | `postgresql://delivery_app:app_secret@127.0.0.1:5432/delivery` |
| `API_BASE_URL` | Нет (только для тестов) | Если задана, `pytest` отправляет реальные HTTP-запросы на указанный сервер (запросы будут видны в логах `uvicorn`). Если не задана — используется встроенный `TestClient` в памяти | `http://127.0.0.1:8000` |
| `DATABASE_URL` | Нет (для админ-скриптов/Alembic) | Строка подключения владельца БД `delivery_owner` | `postgresql+psycopg://delivery_owner:owner_secret@127.0.0.1:5432/delivery` |

---

## 4. Установка зависимостей

Откройте терминал в корне репозитория и создайте виртуальное окружение.

**Windows PowerShell:**
```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install fastapi "uvicorn[standard]" "psycopg[binary]" pydantic pytest httpx allure-pytest
```

**Linux / macOS / Git Bash:**
```bash
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install fastapi "uvicorn[standard]" "psycopg[binary]" pydantic pytest httpx allure-pytest
```

---

## 5. Запуск базы данных (PostgreSQL 17)

### Вариант А: Отдельный контейнер с PostgreSQL + `schema.sql`

**1. Создайте и запустите контейнер:**
```powershell
docker run -d `
  --name delivery-db `
  -e POSTGRES_DB=delivery `
  -e POSTGRES_USER=delivery_owner `
  -e POSTGRES_PASSWORD=owner_secret `
  -p 127.0.0.1:5432:5432 `
  postgres:17
```

**2. Примените схему, функции, роль `delivery_app` и тестовые данные:**
```powershell
docker cp schema.sql delivery-db:/tmp/schema.sql
docker exec -i delivery-db psql -U delivery_owner -d delivery -f /tmp/schema.sql
```

> Если контейнер уже создавался ранее и был остановлен, просто запустите его:
> `docker start delivery-db`

### Вариант Б: Через Docker Compose (если в репозитории есть `compose.yaml`)
```powershell
$env:POSTGRES_PASSWORD = 'owner_secret'
$env:DELIVERY_APP_DB_PASSWORD = 'app_secret'
docker compose up -d --build api
docker compose ps -a
```

---

## 6. Запуск API-сервиса

Задайте переменную окружения `DELIVERY_APP_DATABASE_URL` и запустите Uvicorn.

**Windows PowerShell:**
```powershell
$env:DELIVERY_APP_DATABASE_URL = "postgresql://delivery_app:app_secret@127.0.0.1:5432/delivery"
.\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

**Linux / macOS / Git Bash:**
```bash
export DELIVERY_APP_DATABASE_URL="postgresql://delivery_app:app_secret@127.0.0.1:5432/delivery"
./venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

**Проверка работоспособности:**
* Health-check: `http://127.0.0.1:8000/health` (ожидаемый ответ: `{"status": "ok"}`)
* Интерактивная документация Swagger UI: `http://127.0.0.1:8000/docs`

---

## 7. Запуск тестов (`pytest` + Allure)

В тестах проверяются:
1. `test_oop_customer_and_address_rollback` — атомарность транзакций и откат (`ROLLBACK`) при работе через ООП-классы.
2. `test_api_out_of_zone_order_422` — бизнес-ограничение зоны доставки `[-3000, 3000)` и маппинг ошибки БД в HTTP `422`.
3. `test_api_full_order_lifecycle` — сквозной цикл заказа (`placed` → `ready` → `pickup` → `deliver` → `pay`) и запись истории статусов.
4. `test_api_concurrent_ready_no_double_assign` — конкурентный вызов `/ready` из двух потоков (защита от двойного назначения одного курьера).

### Вариант 1: Запуск в памяти (`TestClient`, без запущенного `uvicorn`)

**PowerShell:**
```powershell
$env:DELIVERY_APP_DATABASE_URL = "postgresql://delivery_app:app_secret@127.0.0.1:5432/delivery"
Remove-Item Env:API_BASE_URL -ErrorAction SilentlyContinue
.\venv\Scripts\python.exe -m pytest tests/test_oop_api.py --alluredir=allure-results --clean-alluredir -v
```

### Вариант 2: Запуск против работающего сервера (запросы видны в логах API)

Откройте **второй терминал** (в первом должен работать `uvicorn` на порту `8000`):

**PowerShell:**
```powershell
$env:DELIVERY_APP_DATABASE_URL = "postgresql://delivery_app:app_secret@127.0.0.1:5432/delivery"
$env:API_BASE_URL = "http://127.0.0.1:8000"
.\venv\Scripts\python.exe -m pytest tests/test_oop_api.py --alluredir=allure-results --clean-alluredir -v
```

### Просмотр HTML-отчёта Allure

После завершения тестов выполните:
```powershell
allure serve allure-results
```
В браузере откроется отчёт с пошаговой детализацией и JSON-вложениями промежуточных состояний БД (созданный заказ, позиции, история статусов, назначения курьеров, результат `ROLLBACK`).

---

## 8. Частые проблемы и решения

| Симптом | Причина и решение |
| --- | --- |
| `503 Service Unavailable` / `connection to server at "127.0.0.1", port 5432 failed` | Контейнер PostgreSQL не запущен или слушает другой порт. Проверьте `docker ps` и при необходимости выполните `docker start delivery-db`. |
| `RuntimeError: Не задана переменная окружения DELIVERY_APP_DATABASE_URL` | Задайте `$env:DELIVERY_APP_DATABASE_URL` в текущем окне терминала перед запуском `uvicorn` или `pytest`. |
| `invalid input value for enum order_status: "pickup"` | В вашей схеме БД функция `advance_delivery` принимает значения enum `order_status`: используйте `'out_for_delivery'::order_status` и `'delivered'::order_status` в `app/models/order.py`. |
| В логах `uvicorn` нет запросов от `pytest` | Не задана переменная `API_BASE_URL` — тесты выполняются через встроенный `TestClient` в памяти. Задайте `$env:API_BASE_URL = "http://127.0.0.1:8000"`. |