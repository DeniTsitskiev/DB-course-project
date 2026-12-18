"""Генерация истории доставок в отдельной учебной базе PostgreSQL."""
import argparse
import os
from datetime import datetime, timedelta, timezone
from random import Random

import psycopg
from faker import Faker

# Фиксированная дата среза позволяет повторить опыт с тем же seed.
NOW = datetime(2026, 12, 1, 19, 30, tzinfo=timezone(timedelta(hours=3)))
MIN = timedelta(minutes=1)
DAY = timedelta(days=1)
MENUS = {
    "Пиццерия": ["Маргарита", "Пепперони", "Четыре сыра", "Кальцоне", "Ветчина и грибы"],
    "Суши-бар": ["Филадельфия", "Калифорния", "Маки с тунцом", "Эби ролл", "Том ям"],
    "Бургерная": ["Чизбургер", "Двойной бургер", "Чикенбургер", "Картофель фри", "Наггетсы"],
    "Кафе": ["Борщ", "Сырники", "Куриная лапша", "Пельмени", "Плов"],
}
EXTRAS = ["Цезарь", "Овощной салат", "Чизкейк", "Брауни", "Мороженое",
          "Морс", "Лимонад", "Чай", "Капучино", "Вода"]


def generate(conn, count, seed):
    rng = Random(seed)
    fake = Faker("ru_RU")
    fake.seed_instance(seed)
    conn.execute("LOCK TABLE orders IN ACCESS EXCLUSIVE MODE")
    if conn.execute("SELECT EXISTS (SELECT FROM orders)").fetchone()[0]:
        raise SystemExit("В базе уже есть заказы. Используйте новый проект Compose.")
    sectors = conn.execute("""
        SELECT id, grid_column, grid_row FROM sectors WHERE is_active ORDER BY id
    """).fetchall()
    if len(sectors) != 16:
        raise SystemExit("Для генерации нужна исходная сетка из 16 активных секторов.")

    def ids(table, size):
        # Резервируем настоящие идентификаторы для связанных строк COPY.
        return [row[0] for row in conn.execute(
            "SELECT nextval(pg_get_serial_sequence(%s, 'id')) FROM generate_series(1, %s)",
            (table, size),
        )]

    def load(columns, rows):
        # Имена таблиц и столбцов задаются только внутри скрипта.
        with conn.cursor().copy(f"COPY {columns} FROM STDIN") as stream:
            for row in rows:
                stream.write_row(row)

    def person():
        if rng.randrange(2):
            return fake.first_name_male(), fake.last_name_male()
        return fake.first_name_female(), fake.last_name_female()

    def point(sector):
        _, x, y = sectors[sector]
        return x * 1500 + rng.randrange(1500), y * 1500 + rng.randrange(1500)

    customers = ids("customers", max(200, count // 5))
    shops = ids("establishments", max(20, count // 500))
    couriers = ids("couriers", max(50, count // 200))
    vehicles = ids("vehicles", len(couriers) * 3 // 5)
    homes = len(customers) * 3 // 2
    addresses = ids("addresses", homes + len(shops))
    load("addresses(id,address_text,x_m,y_m)", (
        (aid, f"{fake.street_name()}, д. {rng.randint(1, 160)}", *point(i % 16))
        for i, aid in enumerate(addresses)
    ))
    load("customers(id,first_name,last_name,phone,email,registered_at)", (
        (cid, *person(), f"+791{i:08}", f"client{i}@example.org", NOW - DAY * rng.randint(181, 700))
        for i, cid in enumerate(customers)
    ))
    clients = [[] for _ in sectors]
    links = []
    for i in range(homes):
        customer = customers[i % len(customers)]
        links.append((customer, addresses[i], "Дом" if i < len(customers) else "Работа"))
        if customer != customers[-1]:  # Клиент без заказов для отчётов.
            clients[i % 16].append((customer, addresses[i]))
    load("customer_addresses(customer_id,address_id,label)", links)

    conn.execute("UPDATE addresses SET x_m = -3000, y_m = -3000 WHERE id = %s", (addresses[0],))
    conn.execute("UPDATE addresses SET x_m = 2999, y_m = 2999 WHERE id = %s", (addresses[15],))

    menus = list(MENUS)
    load("establishments(id,address_id,name,phone)", (
        (shop, addresses[homes+i], f"{menus[i%4]} «{fake.city()}»", f"+792{i:08}")
        for i, shop in enumerate(shops)
    ))
    products = iter(ids("products", len(shops) * 15))
    catalog = []
    for i, shop in enumerate(shops):
        for j, name in enumerate(MENUS[menus[i % 4]] + EXTRAS):
            price = rng.randint(25, 75) if j < 5 else rng.randint(8, 28)
            catalog.append((next(products), shop, name, price * 10))
    load("products(id,establishment_id,name,current_price)", catalog)
    conn.execute("""
        INSERT INTO products (establishment_id, name, current_price, archived_at)
        VALUES (%s, 'Сезонный лимонад', 150, %s)
    """, (shops[0], NOW - 30 * DAY))
    models = [("Lada Granta", 400), ("Kia Rio", 420), ("Honda Dio", 90)]
    load("vehicles(id,plate_number,model,load_capacity_kg)", (
        (vid, f"А{i%1000:03}ВС{77+i//1000}", *rng.choice(models))
        for i, vid in enumerate(vehicles)
    ))
    # В первом секторе все курьеры вне смены, поэтому там есть очередь.
    load("couriers(id,sector_id,vehicle_id,first_name,last_name,phone,on_shift,"
         "location_x_m,location_y_m,location_recorded_at)", (
        (cid, sectors[i%16][0], vehicles[i] if i < len(vehicles) else None,
         *person(), f"+793{i:08}", i % 16 != 0 and (i < 16 or rng.random() < .65),
         *point(i % 16), NOW - MIN * rng.randint(1, 5))
        for i, cid in enumerate(couriers)
    ))

    # Загружаем настоящие даты переходов вместо времени запуска триггера.
    # Блокировка и отключение действуют внутри одной транзакции.
    conn.execute("ALTER TABLE orders DISABLE TRIGGER order_status_changed")
    order_ids = ids("orders", count)
    # Один слот на курьера в час. Больше заказов приходится на обед и ужин.
    hours = [9, 11, 12, 13, 14, 17, 18, 19, 20, 21]
    # На каждые 4000 заказов оставляем по одному в каждом активном статусе.
    # Для двух статусов с назначением нужны разные курьеры на смене.
    on_shift = {row[0] for row in conn.execute("SELECT id FROM couriers WHERE on_shift")}
    workers = [i for i, cid in enumerate(couriers) if cid in on_shift]
    rng.shuffle(workers)
    groups = min(max(1, count // 4000), len(workers) // 2)
    slots = rng.sample(range(180 * len(hours) * len(couriers)), count - 4 * groups)
    # Сортируем до разбиения на пакеты COPY, чтобы ID росли вместе с датой.
    schedule = []
    for value in slots:
        slot, worker = divmod(value, len(couriers))
        day, hour = divmod(slot, len(hours))
        created = (NOW - DAY * (day + 1)).replace(hour=hours[hour], minute=rng.randrange(6))
        status = "cancelled" if rng.random() < .08 else "delivered"
        schedule.append((created, worker, status))
    for _ in range(groups):
        schedule.extend([
            (NOW - MIN * rng.randint(25, 35), workers.pop(), "out_for_delivery"),
            (NOW - MIN * rng.randint(15, 30), 0, "awaiting_courier"),
            (NOW - MIN * rng.randint(14, 17), workers.pop(), "courier_assigned"),
            (NOW - MIN * rng.randint(1, 7), rng.randrange(len(couriers)), "placed"),
        ])
    schedule.sort()
    for start in range(0, count, 5000):
        orders, items, deliveries, history = [], [], [], []
        for i in range(start, min(start + 5000, count)):
            oid = order_ids[i]
            created, worker, status = schedule[i]
            sector = worker % 16
            customer, address = rng.choice(clients[sector])
            shop = int(rng.random() ** 1.6 * len(shops))
            events = [("placed", created)]
            ready = paid = None
            if status == "cancelled":
                events.append((status, created + MIN * rng.randint(1, 6)))
            elif status != "placed":
                ready = created + MIN * rng.randint(8, 14)
                wait = status == "delivered" and rng.random() < .2
                if wait or status == "awaiting_courier":
                    events.append(("awaiting_courier", ready))
                if status != "awaiting_courier":
                    assigned = ready + MIN * (rng.randint(1, 6) if wait else 0)
                    events.append(("courier_assigned", assigned))
                    pickup = delivered = None
                    if status != "courier_assigned":
                        pickup = assigned + MIN * rng.randint(4, 10)
                        events.append(("out_for_delivery", pickup))
                    if status == "delivered":
                        delivered = pickup + MIN * rng.randint(8, 23)
                        paid = delivered + MIN
                        events.append(("delivered", delivered))
                    deliveries.append((oid, couriers[worker], assigned, pickup, delivered))
            orders.append((oid, customer, address, shops[shop], addresses[homes+shop],
                           sectors[sector][0], status, created, ready, paid))
            previous = None
            for new, at in events:
                history.append((oid, previous, new, at))
                previous = new
            # Основное блюдо и до четырёх других позиций из того же меню.
            choices = rng.sample(range(5, 15), rng.randrange(5))
            for index in [rng.randrange(5), *choices]:
                product, _, _, price = catalog[shop * 15 + index]
                if created < NOW - 90 * DAY and index % 3 == 0:
                    price -= 20
                items.append((oid, product, rng.choice([1, 1, 1, 2, 3]), price))
        load("orders(id,customer_id,delivery_address_id,establishment_id,pickup_address_id,"
             "sector_id,status,created_at,ready_at,paid_at)", orders)
        load("order_items(order_id,product_id,quantity,unit_price)", items)
        load("delivery_assignments(order_id,courier_id,assigned_at,picked_up_at,delivered_at)", deliveries)
        load("order_status_history(order_id,previous_status,new_status,changed_at)", history)
    conn.execute("ALTER TABLE orders ENABLE TRIGGER order_status_changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orders", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if args.orders < 4:
        parser.error("Для четырёх текущих состояний нужно минимум 4 заказа")
    with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
        generate(conn, args.orders, args.seed)
        conn.execute("REFRESH MATERIALIZED VIEW mv_daily_sales")
    print(f"Загружено заказов {args.orders}, seed {args.seed}")
