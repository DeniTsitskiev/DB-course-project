"""Создать локальные пароли один раз, не перезаписывая существующий .env."""
from secrets import token_hex

with open(".env", "x", encoding="utf-8") as config:
    # Compose может получить пустое имя из названия папки на кириллице.
    print("COMPOSE_PROJECT_NAME=delivery_db", file=config)
    for key in ("POSTGRES_PASSWORD", "OWNER_PASSWORD", "DELIVERY_APP_DB_PASSWORD"):
        print(f"{key}={token_hex(24)}", file=config)
