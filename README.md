# Курсовая работа по курсу "Базы Данных"
Участники команды:
Беляк Андрей  
Рубан Кирилл  
Цицкиев Дени  
Тема: Доставка

## База данных

[Реляционная модель и ограничения](docs/database.md) · [Серверные операции и проверка транзакций](docs/transactions.md) · [Наполнение базы и импорт](docs/data.md) · [SQL-запросы и отчёты](docs/analytics.md) · [API и сценарий защиты](docs/api.md) · [Индексы и замеры](docs/performance.md)

[Сверка с ТЗ](docs/submission.md) · [Порядок защиты](docs/defense.md)

Для запуска приложения через Docker Compose задайте два локальных пароля.

```powershell
$env:POSTGRES_PASSWORD = '<пароль владельца БД>'
$env:DELIVERY_APP_DB_PASSWORD = '<отдельный пароль приложения>'
docker compose up -d --build api
```

Swagger доступен на [localhost:8000/docs](http://localhost:8000/docs). Сервис
`migrate` применяет миграции и выдаёт права отдельной роли приложения.

### Запуск БД и SQL-команд с хоста

Команды ниже запускают PostgreSQL 17 через Docker Compose. Для миграций нужен
Python 3.10 или новее. Локальный пароль задаётся в переменной окружения PowerShell.

```powershell
$env:POSTGRES_PASSWORD = '<ваш локальный пароль>'
docker compose up -d --wait db

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$dbPassword = [Uri]::EscapeDataString($env:POSTGRES_PASSWORD)
$env:DATABASE_URL = "postgresql+psycopg://delivery_owner:${dbPassword}@localhost:5432/delivery"
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m alembic current
```

Миграция `0001` создаёт схему и генерирует сетку секторов. Миграция `0002`
добавляет поля последней известной позиции курьера и сохраняет существующие
записи. Миграция `0003` добавляет оформление заказа, назначение и ведение
доставки, триггеры и аудит. Миграция `0004` хранит ключи импортированных
заказов для безопасной повторной загрузки. Миграция `0005` добавляет
представления заказов, доступности курьеров и дневной выручки. Миграция
`0006` добавляет защищённый вызов операций заказа и отметку учебной оплаты.
Миграция `0007` добавляет три индекса для операционных и аналитических
запросов. Для уже запущенного PostgreSQL достаточно указать его строку
подключения в `DATABASE_URL` и выполнить миграции.

Для наполнения пустой базы демонстрационными данными:

```powershell
.\.venv\Scripts\python.exe -m scripts.seed_data --profile demo
.\.venv\Scripts\python.exe -m scripts.analytics refresh
```

Интеграционные проверки создают временные схемы и прикладные роли в указанной
БД. Запускайте их от администратора отдельной тестовой инсталляции PostgreSQL.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
