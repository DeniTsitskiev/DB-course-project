"""Загрузить товары из CSV в меню действующих заведений."""
import argparse
import csv
import os
import re
from decimal import Decimal
from pathlib import Path

import psycopg


def import_products(conn, path):
    # Не даём параллельному импорту добавить те же товары.
    conn.execute("LOCK TABLE products IN SHARE ROW EXCLUSIVE MODE")
    shops = {row[0] for row in conn.execute(
        "SELECT id FROM establishments WHERE archived_at IS NULL FOR SHARE"
    )}
    seen = {(shop, name.strip().casefold()) for shop, name in conn.execute(
        "SELECT establishment_id, name FROM products WHERE archived_at IS NULL"
    )}
    loaded = rejected = 0
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = csv.reader(source, strict=True)
        if next(rows, None) != ["establishment_id", "name", "description", "current_price"]:
            raise ValueError("Заголовок должен совпадать с data/products.csv")
        with conn.cursor().copy(
            "COPY products (establishment_id, name, description, current_price) FROM STDIN"
        ) as batch:
            for row in rows:
                try:
                    if len(row) != 4 or any("\x00" in field for field in row):
                        raise ValueError("некорректный формат строки")
                    shop, name, description, price = (field.strip() for field in row)
                    if not re.fullmatch(r"[0-9]{1,19}", shop) or int(shop) not in shops:
                        raise ValueError("заведение не найдено или архивировано")
                    if not name:
                        raise ValueError("нет названия")
                    if not re.fullmatch(r"[0-9]{1,10}([.,][0-9]{1,2})?", price):
                        raise ValueError("нужна неотрицательная цена с точностью до копеек")
                    key = (int(shop), name.casefold())
                    if key in seen:
                        raise ValueError("товар уже есть в меню или CSV")
                    batch.write_row((int(shop), name, description or None, Decimal(price.replace(",", "."))))
                    seen.add(key)
                    loaded += 1
                except ValueError as error:
                    print(f"Строка {rows.line_num} — {error}")
                    rejected += 1
    return loaded, rejected


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, nargs="?", default=Path("data/products.csv"))
    args = parser.parse_args()
    try:
        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            loaded, rejected = import_products(conn, args.path)
    except (OSError, ValueError, csv.Error, psycopg.Error) as error:
        raise SystemExit(f"Импорт отменён — {error}")
    print(f"Всего {loaded + rejected}, загружено {loaded}, отклонено {rejected}")
