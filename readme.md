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
├── schema.sql                 # SQL-схема (таблицы, сетка 4x4, демо-данные)
├── functions.sql              # Операции с заказами и права приложения
├── setup_db.py                # Запуск миграций и загрузка SQL
├── views.sql                  # Представления и статистика продаж
├── analytics.sql              # Десять запросов для отчётов
├── triggers.sql               # История статусов, проверка товаров и аудит
├── init.sql                   # Роли и создание базовой схемы
├── migrations/                # Миграции Alembic
├── compose.yaml               # PostgreSQL 17, миграции и FastAPI
└── readme.md
```

---

## 2. Запуск через Docker Compose

Нужны Docker Compose v2 или новее и Python 3 для генерации локальных паролей.
Выполните команды из корня репозитория.

~~~powershell
python create_env.py
docker compose up --build -d
docker compose ps -a
~~~

Первую команду выполняйте один раз. Она создаёт игнорируемый Git файл
`.env` и отказывается перезаписывать его. Можно заполнить копию
`.env.example` самостоятельно. Используйте разные случайные значения.
Если порт 8000 занят, укажите другой `API_PORT` в `.env`.

- [Swagger UI](http://127.0.0.1:8000/docs)
- [Проверка связи с БД](http://127.0.0.1:8000/health)

PostgreSQL хранит данные в томе pgdata. Порт БД доступен внутри сети Compose.
При первом старте init.sql создаёт роли и выполняет schema.sql от имени
delivery_owner. Затем сервис migrate запускает setup_db.py. Сначала Alembic
добавляет недостающие столбцы и индексы, затем functions.sql, triggers.sql и views.sql выполняются
в одной транзакции. После успешного завершения migrate запускается API
под ролью delivery_app.

~~~powershell
docker compose logs db migrate api
docker compose exec db psql -U postgres -d delivery
docker compose down
~~~

Обычная остановка сохраняет данные. Изменение паролей в файле окружения
не меняет пароли внутри уже созданного тома.

## 3. Миграции

После изменения функций или триггеров выполните `docker compose up --build -d`.
Сервис migrate повторно загрузит SQL даже на последней версии схемы. Существующие
заказы, история статусов и записи аудита сохранятся.

Базовая схема содержит таблицы и демоданные без двух новых полей.
Диаграммы отражают столбцы после миграций 001 и 002. Миграция 003 добавляет только индексы.

| Версия | Изменение |
|---|---|
| 001_delivery_comment | Добавляет необязательный комментарий к заказу |
| 002_active_sector | Добавляет флаг активности сектора |
| 003_order_indexes | Индекс истории заказа и частичный индекс активных заказов |

Существующие секторы по умолчанию активны. Если поле уже есть, значения
сохраняются. Отключение сектора запрещает новые заказы, текущие можно завершать.
Откат 003 удаляет только два индекса. Откат 001 и 002 удаляет соответствующие столбцы вместе с их содержимым.
Перед запуском API после отката снова выполните setup_db.py.

Для демонстрации по шагам на новом отдельном томе выполните в PowerShell:

~~~powershell
docker compose -p deliverydemo up -d --wait db
docker compose -p deliverydemo build migrate
docker compose -p deliverydemo run --rm migrate alembic upgrade 001_delivery_comment
docker compose -p deliverydemo run --rm migrate
docker compose -p deliverydemo run --rm migrate alembic current
docker compose -p deliverydemo down
~~~

При обновлении старой БД сначала сделайте резервную копию и проверьте
обновление на копии. Нужны существующие таблицы, роль delivery_app и
права владельца на таблицы и функции. Для старой схемы проверьте также,
что у PUBLIC нет CREATE на public. Смените ранее опубликованный пароль роли.
Не выполняйте init.sql повторно. Установите переменную DATABASE_URL владельца
в формате postgresql://имя@хост/база и передайте пароль через PGPASSWORD
или файл паролей PostgreSQL. Остановите старый API и выполните:

~~~powershell
python -m pip install -r requirements.txt
python setup_db.py
python -m alembic current
~~~

Для локального запуска API укажите DELIVERY_APP_DATABASE_URL с ролью
delivery_app, переключите PGPASSWORD на пароль приложения и выполните
`python -m uvicorn app.main:app`. Для Compose эти параметры уже настроены.

## 4. Демонстрация через Swagger

На свежей базе отправьте POST /orders с телом

~~~json
{
  "customer_id": 1,
  "delivery_address_id": 1,
  "establishment_id": 1,
  "items": [{"product_id": 1, "quantity": 2}],
  "delivery_comment": "Позвонить в домофон"
}
~~~

Сохраните полученный id. Вызовите POST /orders/{id}/ready и проверьте
назначение через GET /orders/{id}. Для pickup и deliver передайте
`{"courier_id": 1}`, подставив назначенного курьера. Затем вызовите pay.
Оплата разрешена только после вручения. Повторная отметка сохраняет первое время.
Если курьер занят, заказ ожидает назначения через POST /sectors/{sector_id}/dispatch.

### Клиенты, меню и отчёты

В Swagger операции сгруппированы по назначению. Примеры для исходной базы:

| Метод и путь | Что проверить |
|---|---|
| `GET /customers?limit=20&offset=0` | Страница активных клиентов |
| `PATCH /customers/{id}` | Передайте `{"first_name":"Анна"}`. Для очистки почты передайте `{"email":null}` |
| `DELETE /customers/{id}` | Клиент исчезнет из списка, заказы сохранятся |
| `POST /establishments` | Укажите существующий адрес, например `{"address_id":1,"name":"Кафе","phone":"+79001230000"}` |
| `POST /establishments/{id}/menu` | Добавьте товар в новое заведение, например `{"name":"Чай","current_price":100}` |
| `PATCH /products/{id}` | Измените цену через `{"current_price":150}` и сравните с ценой в ранее созданном заказе |
| `DELETE /products/{id}` | Товар исчезнет из меню, история покупок сохранится |
| `GET /couriers` | Смена, транспорт и занятость курьеров |
| `GET /orders?status=delivered&customer_id=1&sort=desc&limit=10&offset=0` | Последние десять доставленных заказов клиента. Все параметры необязательны, сортировка по дате — asc или desc |
| `GET /reports/daily-sales` | Динамика выручки из запроса 8. Для учёта свежих оплат обновите статистику по инструкции в разделе 7 |
| `GET /reports/courier-efficiency` | Эффективность курьеров из запроса 9 |
| `GET /reports/sector-workload` | Нагрузка секторов из запроса 10 |

Для архивирования создайте отдельного клиента и товар, чтобы исходные записи
с id 1 остались доступными для тестов. Успешный DELETE возвращает 204 без тела.

## 5. Тесты

Используйте отдельный проект Compose с исходными демоданными и одним свободным
курьером. Тесты создают заказы и адреса. В PowerShell:

~~~powershell
$env:API_PORT = "18000"
docker compose -p deliverytest up --build -d
docker compose -p deliverytest exec api python -m pytest -q -p no:cacheprovider
docker compose -p deliverytest exec -e API_BASE_URL=http://localhost:8000 api python -m pytest -q -p no:cacheprovider
docker compose -p deliverytest down
Remove-Item Env:API_PORT
~~~

Первый прогон использует TestClient, второй отправляет запросы в запущенный
API. Оба работают с настоящим PostgreSQL. Для Allure добавьте к команде
pytest `--alluredir=/tmp/allure-results`, до остановки скопируйте результаты
командой `docker compose -p deliverytest cp api:/tmp/allure-results ./allure-results`
и запустите `allure serve allure-results` с установленным Allure CLI.

Для проверки архивирования, отключённых секторов, отмены и прав доступа
выполните до остановки тестовой базы:

~~~powershell
$OutputEncoding = [Text.Encoding]::UTF8
Get-Content tests/check_rules.sql -Raw -Encoding utf8 | docker compose -p deliverytest exec -T db psql -U delivery_owner -d delivery -v ON_ERROR_STOP=1
~~~

Скрипт завершает транзакцию откатом. Значения последовательностей могут увеличиться.

## 6. Данные для демонстрации и измерений

Выполняйте команды из корня проекта. Для каждого набора используйте отдельный
проект Compose. Сервис migrate подключается как владелец базы. Публиковать
порт PostgreSQL и запускать API для загрузки не требуется.

### Учебный набор

~~~powershell
docker compose -p deliverydemo build migrate
docker compose -p deliverydemo run --rm migrate
docker compose -p deliverydemo run --rm migrate python scripts/generate_data.py --orders 1000
docker compose -p deliverydemo up --build -d
~~~

Последняя команда запускает API на заполненной базе. Если порт занят,
выберите свободный через API_PORT. Исходные демозаписи остаются в базе.
Тесты жизненного цикла с одним курьером запускайте отдельно по разделу 5.

### Набор для измерений

~~~powershell
docker compose -p deliverybench build migrate
docker compose -p deliverybench run --rm migrate
docker compose -p deliverybench run --rm migrate python scripts/generate_data.py --orders 100000
docker compose -p deliverybench exec db psql -U delivery_owner -d delivery -c "ANALYZE"
~~~

Генератор рассчитан на свежую базу с 16 активными секторами. При наличии
заказов он остановится без очистки данных. Для повторения используйте новое
имя проекта. Параметр `--orders` задаёт количество заказов, минимум 4.
Для воспроизведения используйте одинаковые параметры и чистые базы.
По умолчанию `--seed 42`, дата среза 1 декабря 2026 года, 19:30 МСК.
Время фактической загрузки в аудите и исходных демозаписях будет отличаться.

История за 180 дней включает отмены, ожидание, завершённые доставки и
старые цены. ID идут в порядке создания заказов. Последние заказы показывают
четыре активных статуса. На каждые 4000 заказов оставляем по одному заказу
в каждом статусе, минимум по одному. При 100 000 заказов активны 100.
Для повторного исследования используйте свежий проект Compose (например,
`deliverybenchchrono`). [Результаты измерений](docs/optimization.md). На время
загрузки скрипт блокирует таблицу заказов и отключает только триггер
истории, чтобы записать даты переходов вручную. Вся загрузка выполняется
в одной транзакции. После завершения триггер снова активен.

Проверка связей, статусов и дат для большого набора (для малого замените
deliverybench на deliverydemo):

~~~powershell
$OutputEncoding = [Text.Encoding]::UTF8
Get-Content tests/check_data.sql -Raw -Encoding utf8 | docker compose -p deliverybench exec -T db psql -U delivery_owner -d delivery -v ON_ERROR_STOP=1
~~~

### Импорт товаров

~~~powershell
docker compose -p deliverydemo run --rm migrate python scripts/import_products.py
~~~

Файл data/products.csv в кодировке UTF-8 содержит две корректные строки
и пять примеров ошибок. При первом импорте в исходное меню добавятся
Пепперони и Капучино. Повторный запуск пропустит их как дубликаты.
Ключ сравнения — заведение и название без учёта регистра и пробелов по краям.
Цена должна быть неотрицательной, максимум две цифры после разделителя.
Записи с ошибками пропускаются с указанием номера строки. Ошибка чтения
файла, заголовка или БД отменяет весь импорт.

Чтобы загрузить собственный файл с тем же заголовком без пересборки образа:

~~~powershell
docker compose -p deliverydemo run --rm -v "${PWD}/data:/csv:ro" migrate python scripts/import_products.py /csv/menu.csv
~~~

## 7. SQL-отчёты

В корне проекта выполните `docker compose up --build -d`. Для наборов из раздела 6
добавляйте к командам тот же параметр проекта, например `docker compose -p deliverydemo`.
Для работы с отчётами достаточно запущенного db и успешно завершённого migrate.

Выполнить все десять запросов под ролью приложения в PowerShell можно так:

~~~powershell
$OutputEncoding = [Text.Encoding]::UTF8
Get-Content analytics.sql -Raw -Encoding utf8 | docker compose exec -T db psql -U delivery_app -d delivery -v ON_ERROR_STOP=1
~~~

Для просмотра одного отчёта откройте `docker compose exec db psql -U delivery_app -d delivery`
и вставьте нужный запрос из analytics.sql. Большие выборки удобнее смотреть по отдельности.

| № | Что показывает запрос |
|---|---|
| 1 | Активные заказы с адресом, суммой и назначенным курьером |
| 2 | Выручка заведений за 2026 год. Границы периода меняются в WHERE |
| 3 | Клиенты с более чем пятью оплаченными покупками |
| 4 | Товары, которых нет ни в одном заказе, включая отменённые |
| 5 | Три первых места по количеству проданных единиц. При равенстве возможны дополнительные строки |
| 6 | Среднее время от забора до вручения по секторам в минутах |
| 7 | Клиенты без покупок за 30 дней до запуска отчёта |
| 8 | Дневная выручка между первой и последней продажами, изменение за день и накопленная сумма |
| 9 | Время этапов доставки и доля доставок за 30 минут или быстрее от назначения. При равной доле выше курьер с меньшим средним временем |
| 10 | Нагрузка за всю историю. Все поступившие заказы делятся на число разных курьеров с назначениями. Без назначений нагрузка и место остаются NULL |

Время ожидания в отчёте 10 считается от готовности до назначения, включая
нулевое ожидание. Заказы без назначения в среднее время не входят.
Выручка учитывает только оплаченные доставленные заказы по цене продажи
из order_items. Дата оплаты определяется по московскому времени.

### Представления

~~~sql
SELECT * FROM v_order_details WHERE order_id = 1;
SELECT * FROM v_courier_workload ORDER BY courier_id LIMIT 10;
SELECT * FROM mv_daily_sales ORDER BY sale_date DESC, establishment_id LIMIT 10;
~~~

Первые два представления читают текущие данные. Материализованное представление
mv_daily_sales хранит статистику по дням и заведениям для запроса 8.
Оно обновляется при запуске setup_db.py и после генерации данных. Чтобы учесть
новые оплаты через API, выполните от имени владельца:

~~~powershell
docker compose exec db psql -U delivery_owner -d delivery -c "REFRESH MATERIALIZED VIEW mv_daily_sales"
~~~

### Проверка на контрольных данных

~~~powershell
docker compose run --rm migrate python -m pytest tests/check_analytics.py -q -p no:cacheprovider
~~~

Запускайте в тестовой базе после setup_db.py. Тест добавляет контрольное кафе,
два оплаченных заказа по 300 рублей и один отменённый, обновляет статистику
и выполняет все десять запросов под delivery_owner. После проверки транзакция
откатывается, включая обновление статистики. Счётчики идентификаторов могут увеличиться.
