# Исследование производительности PostgreSQL

В первых двух экспериментах сравнили чтение на 100 000 заказов. Когда активные заказы получили
последние ID, ускорение от частичного индекса снизилось с 29,38× до 1,13×.
Индекс истории сохранил преимущество. [Сравнение и новые планы](#repeat).
В третьем эксперименте [сопоставили чтение и запись для каждого индекса](#writes).

**Итог.** [Миграция 003](../migrations/versions/003_order_indexes.py) добавляет
`idx_history_order_time` и `idx_orders_active`. Индекс клиента в схему не вошёл.
Ниже сохранён ход экспериментов, включая первоначальные гипотезы.

## Подготовка

Команды PowerShell выполняются из корня проекта. Для исследования нужен отдельный
проект Compose `deliverybench` с пустой базой. Генератор запускаем один раз.
Если набор уже загружен, переходим к проверке данных.
Для повторения последних замеров на существующей базе замените `deliverybench`
на `deliverybenchchrono` во всех командах. Проверьте, что активных заказов 100.

```powershell
docker compose -p deliverybench build migrate
docker compose -p deliverybench run --rm migrate
docker compose -p deliverybench run --rm migrate python scripts/generate_data.py --orders 100000 --seed 42
```

Проверяем распределение статусов и целостность данных. Счётчики ошибок должны быть нулевыми.

```powershell
$OutputEncoding = [Text.Encoding]::UTF8
Get-Content tests/check_data.sql -Raw -Encoding UTF8 | docker compose -p deliverybench exec -T db psql -X -U delivery_owner -d delivery -v ON_ERROR_STOP=1
```

## Запуск исследования

Запускайте скрипт только в отдельной исследовательской базе без параллельной нагрузки.
После миграции 003 скрипт временно удаляет два индекса оптимизации внутри транзакции.
Это может заблокировать даже чтение таблиц до конца исследования. Итоговый
`ROLLBACK` восстанавливает индексы. Индексы целостности остаются на месте.
Команда выводит планы в терминал и сохраняет их в переменной текущего сеанса PowerShell.

```powershell
$OutputEncoding = [Console]::OutputEncoding = [Text.Encoding]::UTF8
Get-Content optimization.sql -Raw -Encoding UTF8 | docker compose -p deliverybench exec -T db psql -X -U delivery_owner -d delivery -v ON_ERROR_STOP=1 | Tee-Object -Variable plans
```

При успешном завершении последняя строка вывода — `ROLLBACK`. Повторно вывести планы
можно командой `$plans`. Перед закрытием терминала переносим результаты в этот документ.

## Методика

Скрипт обновляет статистику через `ANALYZE`, выводит исходные индексы и выбирает
последний по времени создания доставленный заказ и его клиента. Для каждого запроса
сначала измеряем исходный вариант, затем создаём один индекс и повторяем измерение.
После сравнения откатываем создание индекса до точки сохранения.

Первый `EXPLAIN (ANALYZE, BUFFERS)` показывает план и прогревает кеш.
Следующая строка с метриками содержит медианы пяти дополнительных запусков по каждому
показателю. В таблицу переносим эти медианы. Планы прогрева используем для разбора
узлов, числа строк и фильтрации. Кеш между запусками не сбрасываем.

| Запрос | Проверяемая гипотеза |
|---|---|
| История статусов | Индекс по `(order_id, changed_at, id)` позволит найти события заказа в нужном порядке без отдельной сортировки. |
| Заказы клиента | Индекс по `(customer_id, created_at DESC, id DESC)` ускорит выборку первой страницы. Проверим долю времени на агрегацию позиций в `v_order_details`. |
| Активные заказы | Частичный индекс по `(created_at, id)` ограничит чтение активными заказами. Проверяем влияние их доли и расположения по ID. |

## Эксперимент 1. Четыре активных заказа в начале истории

18 декабря 2026 года, PostgreSQL 17.12 (Debian, x86-64). Docker видит 12 логических
процессоров и 15,54 ГиБ памяти. Использован существующий набор `deliverybench`.
Данные повторно не генерировались. Значение seed для этого набора не проверялось.

- Всего 100 000 заказов, из них 91 930 доставлены, 8 066 отменены и 4 активны.
  В каждом из статусов `placed`, `awaiting_courier`, `courier_assigned` и `out_for_delivery` по одному заказу.
- 299 660 позиций и 402 090 записей истории. Все три счётчика ошибок в `tests/check_data.sql` равны нулю.
- Выбраны заказ **81076** и клиент **3746**. До эксперимента в таблицах `orders` и
  `order_status_history` были только индексы первичных ключей.
- При `ANALYZE` PostgreSQL предупредил о пропуске системных каталогов из-за прав
  роли. Эксперимент завершился командой `ROLLBACK`. Проверка в отдельном подключении
  нашла 0 индексов с префиксом `bench_` в схеме `public`.

### Медианы пяти запусков

| Запрос | Вариант | Планирование, мс | Выполнение, мс | Shared hit | Shared read | Размер индекса |
|---|---|---:|---:|---:|---:|---:|
| История | Исходный | 0,058 | 9,250 | 3 061 | 0 | — |
| История | С индексом | 0,023 | 0,006 | 4 | 0 | 16 MB |
| Клиент | Исходный | 1,511 | 104,113 | 6 000 | 0 | — |
| Клиент | С индексом | 1,600 | 104,225 | 4 578 | 0 | 3 984 kB |
| Активные | Исходный | 1,072 | 4,907 | 1 479 | 0 | — |
| Активные | С индексом | 1,373 | 0,167 | 54 | 0 | 16 kB |

Ускорение рассчитано делением исходной медианы выполнения на медиану с индексом.
Планирование, передача данных и работа API в коэффициент не входят.
Нулевые медианы Shared read характеризуют прогретый кеш.

| Запрос | Изменение плана | Ускорение | Вывод для обсуждения |
|---|---|---:|---|
| История | Parallel Seq Scan и Sort → Index Scan | ≈ 1 542× | Экономия 9,244 мс за вызов. Кандидат для схемы. |
| Клиент | Seq Scan → Bitmap Heap Scan | 0,999× | Время почти одинаковое. Сначала проверить агрегацию позиций. |
| Активные | Seq Scan → Bitmap Heap Scan | 29,38× | Кандидат при малой доле активных заказов. |

## Планы и выводы

Планы ниже сняты при прогреве. Их время отличается от медиан в таблице.

### 1. История статусов

Исходный план оценил результат в две строки, вернул четыре и отбросил 402 086
строк суммарно за два цикла параллельного сканирования. Индекс дал точную оценку
и вернул четыре события в нужном порядке без сортировки. Медиана с индексом всего
6 микросекунд, поэтому относительное ускорение чувствительно к округлению.

<details>
<summary>Исходный план · прогрев</summary>

```text
Gather Merge  (cost=6972.56..6972.79 rows=2 width=32) (actual time=8.712..10.034 rows=4 loops=1)
  Workers Planned: 1
  Workers Launched: 1
  Buffers: shared hit=3066
  ->  Sort  (cost=5972.55..5972.56 rows=2 width=32) (actual time=6.064..6.065 rows=2 loops=2)
        Sort Key: order_status_history.changed_at, order_status_history.id
        Sort Method: quicksort  Memory: 25kB
        Buffers: shared hit=3066
        Worker 0:  Sort Method: quicksort  Memory: 25kB
        ->  Parallel Seq Scan on order_status_history  (cost=0.00..5972.54 rows=2 width=32) (actual time=5.511..6.034 rows=2 loops=2)
              Filter: (order_id = 81076)
              Rows Removed by Filter: 201043
              Buffers: shared hit=3016
Planning:
  Buffers: shared hit=26
Planning Time: 0.122 ms
Execution Time: 10.058 ms
```

</details>

<details>
<summary>С индексом · прогрев</summary>

```text
Index Scan using bench_history_idx on order_status_history  (cost=0.42..13.74 rows=4 width=32) (actual time=0.043..0.045 rows=4 loops=1)
  Index Cond: (order_id = 81076)
  Buffers: shared hit=4 read=3
Planning:
  Buffers: shared hit=4 read=1
Planning Time: 0.133 ms
Execution Time: 0.053 ms
```

</details>

### 2. Заказы клиента

Оба плана точно оценили выборку из `orders` в шесть строк. Индекс избавил от
фильтрации 99 994 заказов, но сортировка осталась. В обоих случаях `GroupAggregate`
обработал 294 452 позиции и выдал 98 228 групп. В прогревочном плане с индексом
этот узел вместе с чтением позиций занял около 98 из 103 мс. Разница медиан
+0,112 мс (0,11 %) не доказывает устойчивого замедления.

Следующий эксперимент — сначала выбрать страницу заказов и посчитать суммы
только для её идентификаторов. При сравнении нужно проверить совпадение строк,
порядка и сумм с результатом `v_order_details`.

<details>
<summary>Исходный план · прогрев</summary>

```text
Limit  (cost=23017.92..23017.93 rows=5 width=271) (actual time=133.001..133.006 rows=6 loops=1)
  Buffers: shared hit=6000
  ->  Sort  (cost=23017.92..23017.93 rows=5 width=271) (actual time=133.000..133.004 rows=6 loops=1)
        Sort Key: o.created_at DESC, o.id DESC
        Sort Method: quicksort  Memory: 27kB
        Buffers: shared hit=6000
        ->  Nested Loop Left Join  (cost=2683.37..23017.86 rows=5 width=271) (actual time=132.616..132.997 rows=6 loops=1)
              Join Filter: (k.id = d.courier_id)
              Rows Removed by Join Filter: 1542
              Buffers: shared hit=6000
              ->  Nested Loop Left Join  (cost=2683.37..22965.97 rows=5 width=236) (actual time=132.573..132.731 rows=6 loops=1)
                    Buffers: shared hit=5992
                    ->  Nested Loop  (cost=2683.08..22924.42 rows=5 width=228) (actual time=132.561..132.692 rows=6 loops=1)
                          Buffers: shared hit=5974
                          ->  Nested Loop  (cost=2682.79..22882.90 rows=5 width=202) (actual time=132.547..132.665 rows=6 loops=1)
                                Join Filter: (e.id = o.establishment_id)
                                Rows Removed by Join Filter: 1200
                                Buffers: shared hit=5956
                                ->  Seq Scan on establishments e  (cost=0.00..5.01 rows=201 width=49) (actual time=0.009..0.021 rows=201 loops=1)
                                      Buffers: shared hit=3
                                ->  Materialize  (cost=2682.79..22862.82 rows=5 width=161) (actual time=0.054..0.660 rows=6 loops=201)
                                      Buffers: shared hit=5953
                                      ->  Nested Loop  (cost=2682.79..22862.80 rows=5 width=161) (actual time=10.846..132.501 rows=6 loops=1)
                                            Buffers: shared hit=5953
                                            ->  Index Scan using customers_pkey on customers c  (cost=0.29..8.30 rows=1 width=37) (actual time=0.015..0.017 rows=1 loops=1)
                                                  Index Cond: (id = 3746)
                                                  Buffers: shared hit=3
                                            ->  Merge Join  (cost=2682.50..22854.44 rows=5 width=132) (actual time=10.827..132.474 rows=6 loops=1)
                                                  Merge Cond: (o.id = order_items.order_id)
                                                  Buffers: shared hit=5950
                                                  ->  Sort  (cost=2682.08..2682.09 rows=6 width=92) (actual time=7.661..7.665 rows=6 loops=1)
                                                        Sort Key: o.id
                                                        Sort Method: quicksort  Memory: 25kB
                                                        Buffers: shared hit=1432
                                                        ->  Seq Scan on orders o  (cost=0.00..2682.00 rows=6 width=92) (actual time=0.090..7.647 rows=6 loops=1)
                                                              Filter: (customer_id = 3746)
                                                              Rows Removed by Filter: 99994
                                                              Buffers: shared hit=1432
                                                  ->  GroupAggregate  (cost=0.42..19107.52 rows=85181 width=48) (actual time=0.070..120.088 rows=98228 loops=1)
                                                        Group Key: order_items.order_id
                                                        Buffers: shared hit=4518
                                                        ->  Index Scan using order_items_pkey on order_items  (cost=0.42..14297.01 rows=299660 width=17) (actual time=0.056..35.402 rows=294452 loops=1)
                                                              Buffers: shared hit=4518
                          ->  Index Scan using addresses_pkey on addresses a  (cost=0.29..8.30 rows=1 width=42) (actual time=0.003..0.003 rows=1 loops=6)
                                Index Cond: (id = o.delivery_address_id)
                                Buffers: shared hit=18
                    ->  Index Scan using delivery_assignments_pkey on delivery_assignments d  (cost=0.29..8.31 rows=1 width=16) (actual time=0.006..0.006 rows=1 loops=6)
                          Index Cond: (order_id = o.id)
                          Buffers: shared hit=18
              ->  Materialize  (cost=0.00..15.52 rows=501 width=36) (actual time=0.002..0.030 rows=258 loops=6)
                    Buffers: shared hit=8
                    ->  Seq Scan on couriers k  (cost=0.00..13.01 rows=501 width=36) (actual time=0.011..0.052 rows=498 loops=1)
                          Buffers: shared hit=8
Planning:
  Buffers: shared hit=255
Planning Time: 2.111 ms
Execution Time: 133.059 ms
```

</details>

<details>
<summary>С индексом · прогрев</summary>

```text
Limit  (cost=20363.29..20363.30 rows=5 width=271) (actual time=102.550..102.554 rows=6 loops=1)
  Buffers: shared hit=4574 read=4
  ->  Sort  (cost=20363.29..20363.30 rows=5 width=271) (actual time=102.549..102.553 rows=6 loops=1)
        Sort Key: o.created_at DESC, o.id DESC
        Sort Method: quicksort  Memory: 27kB
        Buffers: shared hit=4574 read=4
        ->  Nested Loop Left Join  (cost=28.74..20363.23 rows=5 width=271) (actual time=102.157..102.546 rows=6 loops=1)
              Join Filter: (k.id = d.courier_id)
              Rows Removed by Join Filter: 1542
              Buffers: shared hit=4574 read=4
              ->  Nested Loop Left Join  (cost=28.74..20311.34 rows=5 width=236) (actual time=102.129..102.273 rows=6 loops=1)
                    Buffers: shared hit=4566 read=4
                    ->  Nested Loop  (cost=28.45..20269.79 rows=5 width=228) (actual time=102.123..102.252 rows=6 loops=1)
                          Buffers: shared hit=4548 read=4
                          ->  Nested Loop  (cost=28.16..20228.27 rows=5 width=202) (actual time=102.110..102.229 rows=6 loops=1)
                                Join Filter: (e.id = o.establishment_id)
                                Rows Removed by Join Filter: 1200
                                Buffers: shared hit=4530 read=4
                                ->  Seq Scan on establishments e  (cost=0.00..5.01 rows=201 width=49) (actual time=0.008..0.021 rows=201 loops=1)
                                      Buffers: shared hit=3
                                ->  Materialize  (cost=28.16..20208.20 rows=5 width=161) (actual time=0.013..0.508 rows=6 loops=201)
                                      Buffers: shared hit=4527 read=4
                                      ->  Nested Loop  (cost=28.16..20208.17 rows=5 width=161) (actual time=2.599..102.070 rows=6 loops=1)
                                            Buffers: shared hit=4527 read=4
                                            ->  Index Scan using customers_pkey on customers c  (cost=0.29..8.30 rows=1 width=37) (actual time=0.008..0.009 rows=1 loops=1)
                                                  Index Cond: (id = 3746)
                                                  Buffers: shared hit=3
                                            ->  Merge Join  (cost=27.87..20199.82 rows=5 width=132) (actual time=2.589..102.053 rows=6 loops=1)
                                                  Merge Cond: (o.id = order_items.order_id)
                                                  Buffers: shared hit=4524 read=4
                                                  ->  Sort  (cost=27.45..27.47 rows=6 width=92) (actual time=0.067..0.072 rows=6 loops=1)
                                                        Sort Key: o.id
                                                        Sort Method: quicksort  Memory: 25kB
                                                        Buffers: shared hit=6 read=4
                                                        ->  Bitmap Heap Scan on orders o  (cost=4.46..27.37 rows=6 width=92) (actual time=0.055..0.064 rows=6 loops=1)
                                                              Recheck Cond: (customer_id = 3746)
                                                              Heap Blocks: exact=6
                                                              Buffers: shared hit=6 read=4
                                                              ->  Bitmap Index Scan on bench_customer_idx  (cost=0.00..4.46 rows=6 width=0) (actual time=0.038..0.038 rows=6 loops=1)
                                                                    Index Cond: (customer_id = 3746)
                                                                    Buffers: shared read=4
                                                  ->  GroupAggregate  (cost=0.42..19107.52 rows=85181 width=48) (actual time=0.021..98.118 rows=98228 loops=1)
                                                        Group Key: order_items.order_id
                                                        Buffers: shared hit=4518
                                                        ->  Index Scan using order_items_pkey on order_items  (cost=0.42..14297.01 rows=299660 width=17) (actual time=0.006..26.059 rows=294452 loops=1)
                                                              Buffers: shared hit=4518
                          ->  Index Scan using addresses_pkey on addresses a  (cost=0.29..8.30 rows=1 width=42) (actual time=0.003..0.003 rows=1 loops=6)
                                Index Cond: (id = o.delivery_address_id)
                                Buffers: shared hit=18
                    ->  Index Scan using delivery_assignments_pkey on delivery_assignments d  (cost=0.29..8.31 rows=1 width=16) (actual time=0.003..0.003 rows=1 loops=6)
                          Index Cond: (order_id = o.id)
                          Buffers: shared hit=18
              ->  Materialize  (cost=0.00..15.52 rows=501 width=36) (actual time=0.002..0.033 rows=258 loops=6)
                    Buffers: shared hit=8
                    ->  Seq Scan on couriers k  (cost=0.00..13.01 rows=501 width=36) (actual time=0.011..0.063 rows=498 loops=1)
                          Buffers: shared hit=8
Planning:
  Buffers: shared hit=53 read=1
Planning Time: 1.763 ms
Execution Time: 102.649 ms
```

</details>

### 3. Активные заказы

Планировщик ожидал семь строк в `orders`, нашёл четыре. Частичный индекс
позволил избежать отбрасывания 99 996 строк. Итоговая сортировка сохранилась.
В обоих планах для агрегации хватило 13 позиций. Активны всего 0,004 % заказов,
поэтому результат стоит перепроверить при большей очереди.

<details>
<summary>Исходный план · прогрев</summary>

```text
Sort  (cost=22264.27..22264.28 rows=6 width=191) (actual time=4.920..4.924 rows=4 loops=1)
  Sort Key: o.created_at, o.id
  Sort Method: quicksort  Memory: 25kB
  Buffers: shared hit=1479
  ->  Nested Loop Left Join  (cost=2691.18..22264.19 rows=6 width=191) (actual time=4.826..4.918 rows=4 loops=1)
        Buffers: shared hit=1479
        ->  Nested Loop  (cost=2690.91..22262.39 rows=6 width=164) (actual time=4.822..4.908 rows=4 loops=1)
              Buffers: shared hit=1473
              ->  Hash Join  (cost=2690.62..22212.56 rows=6 width=138) (actual time=4.813..4.887 rows=4 loops=1)
                    Hash Cond: (o.establishment_id = e.id)
                    Buffers: shared hit=1461
                    ->  Nested Loop Left Join  (cost=2683.10..22205.02 rows=6 width=105) (actual time=4.750..4.821 rows=4 loops=1)
                          Buffers: shared hit=1458
                          ->  Nested Loop  (cost=2682.81..22155.16 rows=6 width=97) (actual time=4.746..4.811 rows=4 loops=1)
                                Buffers: shared hit=1448
                                ->  Merge Join  (cost=2682.52..22105.33 rows=6 width=76) (actual time=4.725..4.734 rows=4 loops=1)
                                      Merge Cond: (o.id = order_items.order_id)
                                      Buffers: shared hit=1436
                                      ->  Sort  (cost=2682.10..2682.12 rows=7 width=44) (actual time=4.696..4.697 rows=4 loops=1)
                                            Sort Key: o.id
                                            Sort Method: quicksort  Memory: 25kB
                                            Buffers: shared hit=1432
                                            ->  Seq Scan on orders o  (cost=0.00..2682.00 rows=7 width=44) (actual time=0.006..4.690 rows=4 loops=1)
                                                  Filter: (status <> ALL ('{delivered,cancelled}'::order_status[]))
                                                  Rows Removed by Filter: 99996
                                                  Buffers: shared hit=1432
                                      ->  GroupAggregate  (cost=0.42..18358.37 rows=85181 width=48) (actual time=0.024..0.029 rows=4 loops=1)
                                            Group Key: order_items.order_id
                                            Buffers: shared hit=4
                                            ->  Index Scan using order_items_pkey on order_items  (cost=0.42..14297.01 rows=299660 width=17) (actual time=0.013..0.016 rows=13 loops=1)
                                                  Buffers: shared hit=4
                                ->  Index Scan using customers_pkey on customers c  (cost=0.29..8.30 rows=1 width=37) (actual time=0.018..0.018 rows=1 loops=4)
                                      Index Cond: (id = o.customer_id)
                                      Buffers: shared hit=12
                          ->  Index Scan using delivery_assignments_pkey on delivery_assignments d  (cost=0.29..8.31 rows=1 width=16) (actual time=0.002..0.002 rows=0 loops=4)
                                Index Cond: (order_id = o.id)
                                Buffers: shared hit=10
                    ->  Hash  (cost=5.01..5.01 rows=201 width=49) (actual time=0.058..0.058 rows=201 loops=1)
                          Buckets: 1024  Batches: 1  Memory Usage: 25kB
                          Buffers: shared hit=3
                          ->  Seq Scan on establishments e  (cost=0.00..5.01 rows=201 width=49) (actual time=0.013..0.031 rows=201 loops=1)
                                Buffers: shared hit=3
              ->  Index Scan using addresses_pkey on addresses a  (cost=0.29..8.30 rows=1 width=42) (actual time=0.004..0.005 rows=1 loops=4)
                    Index Cond: (id = o.delivery_address_id)
                    Buffers: shared hit=12
        ->  Index Scan using couriers_pkey on couriers k  (cost=0.27..0.29 rows=1 width=36) (actual time=0.001..0.001 rows=0 loops=4)
              Index Cond: (id = d.courier_id)
              Buffers: shared hit=6
Planning:
  Buffers: shared hit=55
Planning Time: 1.282 ms
Execution Time: 5.002 ms
```

</details>

<details>
<summary>С индексом · прогрев</summary>

```text
Sort  (cost=19627.65..19627.66 rows=6 width=191) (actual time=0.136..0.139 rows=4 loops=1)
  Sort Key: o.created_at, o.id
  Sort Method: quicksort  Memory: 25kB
  Buffers: shared hit=53 read=1
  ->  Nested Loop Left Join  (cost=36.58..19627.57 rows=6 width=191) (actual time=0.083..0.132 rows=4 loops=1)
        Buffers: shared hit=53 read=1
        ->  Nested Loop Left Join  (cost=36.30..19625.77 rows=6 width=164) (actual time=0.081..0.124 rows=4 loops=1)
              Buffers: shared hit=47 read=1
              ->  Nested Loop  (cost=36.01..19575.91 rows=6 width=156) (actual time=0.077..0.113 rows=4 loops=1)
                    Buffers: shared hit=37 read=1
                    ->  Nested Loop  (cost=35.72..19526.08 rows=6 width=130) (actual time=0.071..0.097 rows=4 loops=1)
                          Buffers: shared hit=25 read=1
                          ->  Nested Loop  (cost=35.58..19507.93 rows=6 width=97) (actual time=0.067..0.087 rows=4 loops=1)
                                Buffers: shared hit=17 read=1
                                ->  Merge Join  (cost=35.29..19458.10 rows=6 width=76) (actual time=0.058..0.066 rows=4 loops=1)
                                      Merge Cond: (o.id = order_items.order_id)
                                      Buffers: shared hit=5 read=1
                                      ->  Sort  (cost=34.87..34.89 rows=7 width=44) (actual time=0.034..0.035 rows=4 loops=1)
                                            Sort Key: o.id
                                            Sort Method: quicksort  Memory: 25kB
                                            Buffers: shared hit=1 read=1
                                            ->  Bitmap Heap Scan on orders o  (cost=8.15..34.77 rows=7 width=44) (actual time=0.029..0.031 rows=4 loops=1)
                                                  Recheck Cond: (status <> ALL ('{delivered,cancelled}'::order_status[]))
                                                  Heap Blocks: exact=1
                                                  Buffers: shared hit=1 read=1
                                                  ->  Bitmap Index Scan on bench_active_idx  (cost=0.00..8.15 rows=7 width=0) (actual time=0.020..0.021 rows=4 loops=1)
                                                        Buffers: shared read=1
                                      ->  GroupAggregate  (cost=0.42..18358.37 rows=85181 width=48) (actual time=0.021..0.026 rows=4 loops=1)
                                            Group Key: order_items.order_id
                                            Buffers: shared hit=4
                                            ->  Index Scan using order_items_pkey on order_items  (cost=0.42..14297.01 rows=299660 width=17) (actual time=0.010..0.012 rows=13 loops=1)
                                                  Buffers: shared hit=4
                                ->  Index Scan using customers_pkey on customers c  (cost=0.29..8.30 rows=1 width=37) (actual time=0.004..0.004 rows=1 loops=4)
                                      Index Cond: (id = o.customer_id)
                                      Buffers: shared hit=12
                          ->  Index Scan using establishments_pkey on establishments e  (cost=0.14..3.02 rows=1 width=49) (actual time=0.002..0.002 rows=1 loops=4)
                                Index Cond: (id = o.establishment_id)
                                Buffers: shared hit=8
                    ->  Index Scan using addresses_pkey on addresses a  (cost=0.29..8.30 rows=1 width=42) (actual time=0.004..0.004 rows=1 loops=4)
                          Index Cond: (id = o.delivery_address_id)
                          Buffers: shared hit=12
              ->  Index Scan using delivery_assignments_pkey on delivery_assignments d  (cost=0.29..8.31 rows=1 width=16) (actual time=0.002..0.002 rows=0 loops=4)
                    Index Cond: (order_id = o.id)
                    Buffers: shared hit=10
        ->  Index Scan using couriers_pkey on couriers k  (cost=0.27..0.29 rows=1 width=36) (actual time=0.001..0.001 rows=0 loops=4)
              Index Cond: (id = d.courier_id)
              Buffers: shared hit=6
Planning:
  Buffers: shared hit=49 read=1
Planning Time: 2.037 ms
Execution Time: 0.208 ms
```

</details>

### Влияние на запись

Индекс истории (16 MB) пополняется при каждом новом событии. Индекс клиента
(3 984 kB) требует записи при создании каждого заказа. Частичный индекс (16 kB)
пополняется при оформлении заказа. После вручения или отмены новая версия строки
в него не попадает, а устаревшие записи требуют очистки. Малый размер частичного
индекса не исключает затрат при смене статуса. Время записи в этом опыте не измерялось.

<a id="repeat"></a>

## Эксперимент 2. Активные заказы в конце истории

18 декабря 2026 года, PostgreSQL 17.12, отдельный проект `deliverybenchchrono`.
Скрипт `optimization.sql` и методика остались прежними. Для воспроизведения
используйте команды выше с новым именем проекта и обновлённым генератором.

При `--orders 100000 --seed 42` получено 91 862 доставленных и 8 038 отменённых
заказов. Последние 100 заказов (ID 99 901–100 000) активны, по 25 на каждый
из четырёх статусов. Доля 0,1 % задана для эксперимента. В базе 299 494 позиции
и 402 253 события. Проверки `tests/check_data.sql` вернули три нуля. Даты создания
не убывают по ID. Все 50 незавершённых назначений принадлежат разным курьерам
на смене. После отката пробных индексов в схеме не осталось.

### Медианы пяти запусков

| Запрос | Вариант | Планирование, мс | Выполнение, мс | Shared hit | Shared read | Размер индекса |
|---|---|---:|---:|---:|---:|---:|
| История | Исходный | 0,059 | 10,748 | 3 021 | 0 | — |
| История | С индексом | 0,021 | 0,007 | 4 | 0 | 16 MB |
| Клиент | Исходный | 1,431 | 105,514 | 6 105 | 0 | — |
| Клиент | С индексом | 1,502 | 99,174 | 4 640 | 0 | 3 984 kB |
| Активные | Исходный | 0,982 | 114,213 | 11 677 | 0 | — |
| Активные | С индексом | 1,007 | 100,868 | 5 789 | 0 | 16 kB |

### Сравнение с первым экспериментом

| Запрос | Ускорение ранее | Ускорение теперь | Экономия времени теперь |
|---|---:|---:|---:|
| История | ≈ 1 542× | ≈ 1 535× | 10,741 мс |
| Клиент | 0,999× | 1,064× | 6,340 мс |
| Активные | 29,38× | 1,132× | 13,345 мс |

**История заказа 99900.** Индекс снова вернул четыре записи в нужном порядке.
Число обращений к страницам в кеше упало с 3 021 до 4. Эффект повторился на обоих наборах.

**Клиент 3432.** В обоих планах для шести заказов прочитано 299 215 позиций
и сформировано 99 900 групп. Индекс ускорил поиск заказов, но агрегация осталась.
Скрипт выбирает клиента последнего созданного доставленного заказа, поэтому здесь
заведомо есть заказ с большим ID. Это ограничивает перенос вывода на других клиентов.

**Активные заказы.** В первом опыте с индексом хватило 13 позиций. Теперь
`Merge Join` потребовал от `GroupAggregate` все 100 000 групп и все 299 494 позиции.
В плане прогрева чтение 100 заказов по индексу заняло 0,036 мс, а агрегация
с чтением позиций — 100,612 мс из 105,433 мс. Без индекса использовался
параллельный план, где у агрегации два цикла и в среднем 99 978 групп за цикл.
Разница во времени включает и смену плана.

Наблюдение согласуется с объяснением через порядок ID. Одновременно изменились
число активных заказов, хронология и состав данных, поэтому отделить вклад
каждого фактора по этим двум опытам нельзя. Следующим стоит проверить расчёт
сумм только для выбранных заказов. Для выбора индексов дополнительно измерили запись.

### Планы прогрева второго эксперимента

<details>
<summary>История · исходный план</summary>

```text
Gather Merge  (cost=6933.76..6933.99 rows=2 width=32) (actual time=9.672..10.942 rows=4 loops=1)
  Workers Planned: 1
  Workers Launched: 1
  Buffers: shared hit=3026
  ->  Sort  (cost=5933.75..5933.76 rows=2 width=32) (actual time=7.217..7.218 rows=2 loops=2)
        Sort Key: order_status_history.changed_at, order_status_history.id
        Sort Method: quicksort  Memory: 25kB
        Buffers: shared hit=3026
        Worker 0:  Sort Method: quicksort  Memory: 25kB
        ->  Parallel Seq Scan on order_status_history  (cost=0.00..5933.74 rows=2 width=32) (actual time=7.185..7.187 rows=2 loops=2)
              Filter: (order_id = 99900)
              Rows Removed by Filter: 201124
              Buffers: shared hit=2976
Planning:
  Buffers: shared hit=34
Planning Time: 0.217 ms
Execution Time: 10.967 ms
```

</details>

<details>
<summary>История · с индексом</summary>

```text
Index Scan using bench_history_idx on order_status_history  (cost=0.42..13.74 rows=4 width=32) (actual time=0.038..0.039 rows=4 loops=1)
  Index Cond: (order_id = 99900)
  Buffers: shared hit=4 read=3
Planning:
  Buffers: shared hit=4 read=1
Planning Time: 0.138 ms
Execution Time: 0.050 ms
```

</details>

<details>
<summary>Клиент · исходный план</summary>

```text
Limit  (cost=23008.85..23008.86 rows=5 width=271) (actual time=105.424..105.430 rows=6 loops=1)
  Buffers: shared hit=6105
  ->  Sort  (cost=23008.85..23008.86 rows=5 width=271) (actual time=105.423..105.428 rows=6 loops=1)
        Sort Key: o.created_at DESC, o.id DESC
        Sort Method: quicksort  Memory: 26kB
        Buffers: shared hit=6105
        ->  Nested Loop Left Join  (cost=2725.37..23008.79 rows=5 width=271) (actual time=105.186..105.421 rows=6 loops=1)
              Join Filter: (k.id = d.courier_id)
              Rows Removed by Join Filter: 1706
              Buffers: shared hit=6105
              ->  Nested Loop Left Join  (cost=2725.37..22956.91 rows=5 width=236) (actual time=105.034..105.180 rows=6 loops=1)
                    Buffers: shared hit=6097
                    ->  Nested Loop  (cost=2725.08..22915.36 rows=5 width=228) (actual time=105.029..105.163 rows=6 loops=1)
                          Buffers: shared hit=6079
                          ->  Nested Loop  (cost=2724.79..22873.83 rows=5 width=202) (actual time=105.014..105.140 rows=6 loops=1)
                                Join Filter: (e.id = o.establishment_id)
                                Rows Removed by Join Filter: 1200
                                Buffers: shared hit=6061
                                ->  Seq Scan on establishments e  (cost=0.00..5.01 rows=201 width=49) (actual time=0.008..0.019 rows=201 loops=1)
                                      Buffers: shared hit=3
                                ->  Materialize  (cost=2724.79..22853.76 rows=5 width=161) (actual time=0.086..0.523 rows=6 loops=201)
                                      Buffers: shared hit=6058
                                      ->  Nested Loop  (cost=2724.79..22853.73 rows=5 width=161) (actual time=17.178..104.982 rows=6 loops=1)
                                            Buffers: shared hit=6058
                                            ->  Index Scan using customers_pkey on customers c  (cost=0.29..8.30 rows=1 width=37) (actual time=0.014..0.015 rows=1 loops=1)
                                                  Index Cond: (id = 3432)
                                                  Buffers: shared hit=3
                                            ->  Merge Join  (cost=2724.50..22845.38 rows=5 width=132) (actual time=17.161..104.958 rows=6 loops=1)
                                                  Merge Cond: (o.id = order_items.order_id)
                                                  Buffers: shared hit=6055
                                                  ->  Sort  (cost=2724.08..2724.09 rows=6 width=92) (actual time=3.275..3.280 rows=6 loops=1)
                                                        Sort Key: o.id
                                                        Sort Method: quicksort  Memory: 25kB
                                                        Buffers: shared hit=1474
                                                        ->  Seq Scan on orders o  (cost=0.00..2724.00 rows=6 width=92) (actual time=0.404..3.269 rows=6 loops=1)
                                                              Filter: (customer_id = 3432)
                                                              Rows Removed by Filter: 99994
                                                              Buffers: shared hit=1474
                                                  ->  GroupAggregate  (cost=0.42..19079.71 rows=83321 width=48) (actual time=0.029..97.788 rows=99900 loops=1)
                                                        Group Key: order_items.order_id
                                                        Buffers: shared hit=4581
                                                        ->  Index Scan using order_items_pkey on order_items  (cost=0.42..14294.52 rows=299494 width=17) (actual time=0.019..25.691 rows=299215 loops=1)
                                                              Buffers: shared hit=4581
                          ->  Index Scan using addresses_pkey on addresses a  (cost=0.29..8.30 rows=1 width=42) (actual time=0.003..0.003 rows=1 loops=6)
                                Index Cond: (id = o.delivery_address_id)
                                Buffers: shared hit=18
                    ->  Index Scan using delivery_assignments_pkey on delivery_assignments d  (cost=0.29..8.31 rows=1 width=16) (actual time=0.002..0.002 rows=1 loops=6)
                          Index Cond: (order_id = o.id)
                          Buffers: shared hit=18
              ->  Materialize  (cost=0.00..15.52 rows=501 width=36) (actual time=0.002..0.026 rows=285 loops=6)
                    Buffers: shared hit=8
                    ->  Seq Scan on couriers k  (cost=0.00..13.01 rows=501 width=36) (actual time=0.010..0.040 rows=472 loops=1)
                          Buffers: shared hit=8
Planning:
  Buffers: shared hit=320
Planning Time: 2.474 ms
Execution Time: 105.481 ms
```

</details>

<details>
<summary>Клиент · с индексом</summary>

```text
Limit  (cost=20312.24..20312.25 rows=5 width=271) (actual time=100.057..100.061 rows=6 loops=1)
  Buffers: shared hit=4637 read=3
  ->  Sort  (cost=20312.24..20312.25 rows=5 width=271) (actual time=100.056..100.059 rows=6 loops=1)
        Sort Key: o.created_at DESC, o.id DESC
        Sort Method: quicksort  Memory: 26kB
        Buffers: shared hit=4637 read=3
        ->  Nested Loop Left Join  (cost=28.76..20312.18 rows=5 width=271) (actual time=99.824..100.053 rows=6 loops=1)
              Join Filter: (k.id = d.courier_id)
              Rows Removed by Join Filter: 1706
              Buffers: shared hit=4637 read=3
              ->  Nested Loop Left Join  (cost=28.76..20260.30 rows=5 width=236) (actual time=99.671..99.814 rows=6 loops=1)
                    Buffers: shared hit=4629 read=3
                    ->  Nested Loop  (cost=28.47..20218.75 rows=5 width=228) (actual time=99.665..99.796 rows=6 loops=1)
                          Buffers: shared hit=4611 read=3
                          ->  Nested Loop  (cost=28.18..20177.22 rows=5 width=202) (actual time=99.652..99.773 rows=6 loops=1)
                                Join Filter: (e.id = o.establishment_id)
                                Rows Removed by Join Filter: 1200
                                Buffers: shared hit=4593 read=3
                                ->  Seq Scan on establishments e  (cost=0.00..5.01 rows=201 width=49) (actual time=0.011..0.023 rows=201 loops=1)
                                      Buffers: shared hit=3
                                ->  Materialize  (cost=28.18..20157.15 rows=5 width=161) (actual time=0.060..0.496 rows=6 loops=201)
                                      Buffers: shared hit=4590 read=3
                                      ->  Nested Loop  (cost=28.18..20157.12 rows=5 width=161) (actual time=12.112..99.620 rows=6 loops=1)
                                            Buffers: shared hit=4590 read=3
                                            ->  Index Scan using customers_pkey on customers c  (cost=0.29..8.30 rows=1 width=37) (actual time=0.009..0.010 rows=1 loops=1)
                                                  Index Cond: (id = 3432)
                                                  Buffers: shared hit=3
                                            ->  Merge Join  (cost=27.89..20148.77 rows=5 width=132) (actual time=12.100..99.600 rows=6 loops=1)
                                                  Merge Cond: (o.id = order_items.order_id)
                                                  Buffers: shared hit=4587 read=3
                                                  ->  Sort  (cost=27.47..27.48 rows=6 width=92) (actual time=0.034..0.038 rows=6 loops=1)
                                                        Sort Key: o.id
                                                        Sort Method: quicksort  Memory: 25kB
                                                        Buffers: shared hit=6 read=3
                                                        ->  Bitmap Heap Scan on orders o  (cost=4.46..27.39 rows=6 width=92) (actual time=0.023..0.030 rows=6 loops=1)
                                                              Recheck Cond: (customer_id = 3432)
                                                              Heap Blocks: exact=6
                                                              Buffers: shared hit=6 read=3
                                                              ->  Bitmap Index Scan on bench_customer_idx  (cost=0.00..4.46 rows=6 width=0) (actual time=0.016..0.017 rows=6 loops=1)
                                                                    Index Cond: (customer_id = 3432)
                                                                    Buffers: shared read=3
                                                  ->  GroupAggregate  (cost=0.42..19079.71 rows=83321 width=48) (actual time=0.014..95.441 rows=99900 loops=1)
                                                        Group Key: order_items.order_id
                                                        Buffers: shared hit=4581
                                                        ->  Index Scan using order_items_pkey on order_items  (cost=0.42..14294.52 rows=299494 width=17) (actual time=0.006..25.237 rows=299215 loops=1)
                                                              Buffers: shared hit=4581
                          ->  Index Scan using addresses_pkey on addresses a  (cost=0.29..8.30 rows=1 width=42) (actual time=0.003..0.003 rows=1 loops=6)
                                Index Cond: (id = o.delivery_address_id)
                                Buffers: shared hit=18
                    ->  Index Scan using delivery_assignments_pkey on delivery_assignments d  (cost=0.29..8.31 rows=1 width=16) (actual time=0.003..0.003 rows=1 loops=6)
                          Index Cond: (order_id = o.id)
                          Buffers: shared hit=18
              ->  Materialize  (cost=0.00..15.52 rows=501 width=36) (actual time=0.002..0.027 rows=285 loops=6)
                    Buffers: shared hit=8
                    ->  Seq Scan on couriers k  (cost=0.00..13.01 rows=501 width=36) (actual time=0.009..0.041 rows=472 loops=1)
                          Buffers: shared hit=8
Planning:
  Buffers: shared hit=52 read=1
Planning Time: 2.049 ms
Execution Time: 100.120 ms
```

</details>

<details>
<summary>Активные · исходный план</summary>

```text
Gather Merge  (cost=23352.07..23356.21 rows=36 width=191) (actual time=112.768..114.453 rows=100 loops=1)
  Workers Planned: 1
  Workers Launched: 1
  Buffers: shared hit=11677
  ->  Sort  (cost=22352.06..22352.15 rows=36 width=191) (actual time=110.449..110.454 rows=50 loops=2)
        Sort Key: o.created_at, o.id
        Sort Method: quicksort  Memory: 34kB
        Buffers: shared hit=11677
        Worker 0:  Sort Method: quicksort  Memory: 32kB
        ->  Nested Loop Left Join  (cost=2219.55..22351.13 rows=36 width=191) (actual time=110.049..110.428 rows=50 loops=2)
              Buffers: shared hit=11664
              ->  Nested Loop  (cost=2219.27..22340.31 rows=36 width=164) (actual time=110.034..110.377 rows=50 loops=2)
                    Buffers: shared hit=11513
                    ->  Hash Join  (cost=2218.99..22096.57 rows=36 width=138) (actual time=110.020..110.268 rows=50 loops=2)
                          Hash Cond: (o.establishment_id = e.id)
                          Buffers: shared hit=11212
                          ->  Nested Loop Left Join  (cost=2211.46..22088.95 rows=36 width=105) (actual time=109.945..110.179 rows=50 loops=2)
                                Buffers: shared hit=11197
                                ->  Nested Loop  (cost=2211.17..21813.46 rows=36 width=97) (actual time=109.925..110.120 rows=50 loops=2)
                                      Buffers: shared hit=10946
                                      ->  Merge Join  (cost=2210.88..21583.52 rows=36 width=76) (actual time=109.903..109.968 rows=50 loops=2)
                                            Merge Cond: (o.id = order_items.order_id)
                                            Buffers: shared hit=10645
                                            ->  Sort  (cost=2210.46..2210.57 rows=43 width=44) (actual time=2.910..2.914 rows=50 loops=2)
                                                  Sort Key: o.id
                                                  Sort Method: quicksort  Memory: 28kB
                                                  Buffers: shared hit=1474
                                                  Worker 0:  Sort Method: quicksort  Memory: 27kB
                                                  ->  Parallel Seq Scan on orders o  (cost=0.00..2209.29 rows=43 width=44) (actual time=2.885..2.900 rows=50 loops=2)
                                                        Filter: (status <> ALL ('{delivered,cancelled}'::order_status[]))
                                                        Rows Removed by Filter: 49950
                                                        Buffers: shared hit=1474
                                            ->  GroupAggregate  (cost=0.42..18330.97 rows=83321 width=48) (actual time=0.019..103.014 rows=99978 loops=2)
                                                  Group Key: order_items.order_id
                                                  Buffers: shared hit=9171
                                                  ->  Index Scan using order_items_pkey on order_items  (cost=0.42..14294.52 rows=299494 width=17) (actual time=0.012..27.818 rows=299432 loops=2)
                                                        Buffers: shared hit=9171
                                      ->  Index Scan using customers_pkey on customers c  (cost=0.29..6.39 rows=1 width=37) (actual time=0.003..0.003 rows=1 loops=100)
                                            Index Cond: (id = o.customer_id)
                                            Buffers: shared hit=301
                                ->  Index Scan using delivery_assignments_pkey on delivery_assignments d  (cost=0.29..7.65 rows=1 width=16) (actual time=0.001..0.001 rows=0 loops=100)
                                      Index Cond: (order_id = o.id)
                                      Buffers: shared hit=251
                          ->  Hash  (cost=5.01..5.01 rows=201 width=49) (actual time=0.064..0.065 rows=201 loops=2)
                                Buckets: 1024  Batches: 1  Memory Usage: 25kB
                                Buffers: shared hit=6
                                ->  Seq Scan on establishments e  (cost=0.00..5.01 rows=201 width=49) (actual time=0.011..0.036 rows=201 loops=2)
                                      Buffers: shared hit=6
                    ->  Index Scan using addresses_pkey on addresses a  (cost=0.29..6.77 rows=1 width=42) (actual time=0.002..0.002 rows=1 loops=100)
                          Index Cond: (id = o.delivery_address_id)
                          Buffers: shared hit=301
              ->  Index Scan using couriers_pkey on couriers k  (cost=0.27..0.29 rows=1 width=36) (actual time=0.001..0.001 rows=0 loops=100)
                    Index Cond: (id = d.courier_id)
                    Buffers: shared hit=151
Planning:
  Buffers: shared hit=54
Planning Time: 1.306 ms
Execution Time: 114.594 ms
```

</details>

<details>
<summary>Активные · с индексом</summary>

```text
Sort  (cost=20829.97..20830.13 rows=61 width=191) (actual time=105.320..105.326 rows=100 loops=1)
  Sort Key: o.created_at, o.id
  Sort Method: quicksort  Memory: 41kB
  Buffers: shared hit=5788 read=1
  ->  Nested Loop Left Join  (cost=142.02..20828.17 rows=61 width=191) (actual time=104.670..105.296 rows=100 loops=1)
        Buffers: shared hit=5788 read=1
        ->  Nested Loop Left Join  (cost=141.74..20809.83 rows=61 width=164) (actual time=104.664..105.225 rows=100 loops=1)
              Buffers: shared hit=5638 read=1
              ->  Nested Loop  (cost=141.45..20343.03 rows=61 width=156) (actual time=104.659..105.155 rows=100 loops=1)
                    Buffers: shared hit=5388 read=1
                    ->  Nested Loop  (cost=141.16..19930.02 rows=61 width=130) (actual time=104.653..105.005 rows=100 loops=1)
                          Buffers: shared hit=5088 read=1
                          ->  Nested Loop  (cost=141.02..19903.39 rows=61 width=97) (actual time=104.647..104.920 rows=100 loops=1)
                                Buffers: shared hit=4888 read=1
                                ->  Merge Join  (cost=140.73..19513.77 rows=61 width=76) (actual time=104.634..104.758 rows=100 loops=1)
                                      Merge Cond: (o.id = order_items.order_id)
                                      Buffers: shared hit=4588 read=1
                                      ->  Sort  (cost=140.31..140.49 rows=73 width=44) (actual time=0.047..0.054 rows=100 loops=1)
                                            Sort Key: o.id
                                            Sort Method: quicksort  Memory: 31kB
                                            Buffers: shared hit=2 read=1
                                            ->  Index Scan using bench_active_idx on orders o  (cost=0.14..138.05 rows=73 width=44) (actual time=0.025..0.036 rows=100 loops=1)
                                                  Buffers: shared hit=2 read=1
                                      ->  GroupAggregate  (cost=0.42..18330.97 rows=83321 width=48) (actual time=0.016..100.612 rows=100000 loops=1)
                                            Group Key: order_items.order_id
                                            Buffers: shared hit=4586
                                            ->  Index Scan using order_items_pkey on order_items  (cost=0.42..14294.52 rows=299494 width=17) (actual time=0.007..27.173 rows=299494 loops=1)
                                                  Buffers: shared hit=4586
                                ->  Index Scan using customers_pkey on customers c  (cost=0.29..6.39 rows=1 width=37) (actual time=0.001..0.001 rows=1 loops=100)
                                      Index Cond: (id = o.customer_id)
                                      Buffers: shared hit=300
                          ->  Index Scan using establishments_pkey on establishments e  (cost=0.14..0.44 rows=1 width=49) (actual time=0.001..0.001 rows=1 loops=100)
                                Index Cond: (id = o.establishment_id)
                                Buffers: shared hit=200
                    ->  Index Scan using addresses_pkey on addresses a  (cost=0.29..6.77 rows=1 width=42) (actual time=0.001..0.001 rows=1 loops=100)
                          Index Cond: (id = o.delivery_address_id)
                          Buffers: shared hit=300
              ->  Index Scan using delivery_assignments_pkey on delivery_assignments d  (cost=0.29..7.65 rows=1 width=16) (actual time=0.000..0.000 rows=0 loops=100)
                    Index Cond: (order_id = o.id)
                    Buffers: shared hit=250
        ->  Index Scan using couriers_pkey on couriers k  (cost=0.27..0.29 rows=1 width=36) (actual time=0.000..0.000 rows=0 loops=100)
              Index Cond: (id = d.courier_id)
              Buffers: shared hit=150
Planning:
  Buffers: shared hit=48 read=1
Planning Time: 1.832 ms
Execution Time: 105.433 ms
```

</details>

<a id="writes"></a>

## Эксперимент 3. Выигрыш при чтении и стоимость записи

18 декабря 2026 года, PostgreSQL 17.12, проект `deliverybenchchrono`.
Повторили чтение на том же наборе, что во втором эксперименте (заказ 99900,
клиент 3432). Все значения ниже получены в одном запуске `optimization.sql`.

### Медианное время выполнения

Для SELECT указано время одного запроса, для INSERT и UPDATE — одной команды
на 10 000 строк. Изменение равно `(с индексом / без индекса − 1) × 100 %`.
Положительное значение означает увеличение времени.

| Индекс | Операция | Без индекса, мс | С индексом, мс | Изменение |
|---|---|---:|---:|---:|
| История | SELECT событий заказа | 8,775 | 0,004 | −99,95 % |
| История | INSERT событий | 11,133 | 17,761 | +59,53 % |
| Клиент | SELECT страницы заказов | 104,715 | 101,352 | −3,21 % |
| Клиент | INSERT заказов | 14,514 | 31,922 | +119,94 % |
| Активные | SELECT открытых заказов | 117,413 | 99,717 | −15,07 % |
| Активные | INSERT заказов | 15,806 | 22,252 | +40,78 % |
| Активные | UPDATE при вручении | 31,457 | 29,760 | −5,39 % |

### Как измеряли запись

Для каждого варианта выполнены прогрев и пять контрольных запусков.
Порядок вариантов чередуется. Перед каждой командой создаётся новая обычная
таблица в схеме `bench_write` с исходным первичным ключом. Только во втором
варианте добавляется исследуемый индекс. Подготовка копии, создание индекса
и сбор статистики в измерение не входят. Данные копируются с готовыми ID,
без вызова последовательностей исходных таблиц, внешних ключей и триггеров.
Так оценивается запись в одну таблицу без сопутствующих бизнес-операций и COMMIT.

- **История.** К 392 253 строкам добавляются последние 10 000 событий по ID.
- **Клиент и активные заказы (INSERT).** К 90 000 заказам добавляются 10 000 со статусом `placed`.
  Все они попадают в частичный индекс. Для каждого индекса отдельно повторяется
  исходный замер, поэтому базовые времена немного различаются.
- **Активные заказы (UPDATE).** На копии последние 10 000 заказов заранее переведены в
  `out_for_delivery`. Одна команда меняет их статус на `delivered`.
  Это нагрузочный сценарий с 10 % активных строк. Для SELECT их доля равна 0,1 %.

Используется `EXPLAIN (ANALYZE, BUFFERS, WAL)` в формате JSON. По `RETURNING 1`
проверяется, что каждый раз затронуто ровно 10 000 строк. После общего отката
в базе остались 100 000 заказов, схема копий и пробные индексы отсутствуют.

### Журнал предзаписи и страницы данных

В каждой паре сначала указан результат без дополнительного индекса, затем с ним.
Последний столбец показывает число ранее чистых страниц, изменённых командой.

| Операция | WAL, байт | Записей WAL | Shared Dirtied Blocks |
|---|---:|---:|---:|
| INSERT событий | 1 530 520 → 2 372 192 | 20 027 → 30 076 | 100 → 151 |
| INSERT заказов (клиент) | 1 931 280 → 3 532 736 | 20 028 → 30 242 | 150 → 811 |
| INSERT заказов (активные) | 1 931 280 → 2 683 260 | 20 028 → 30 067 | 150 → 191 |
| UPDATE при вручении | 2 843 984 → 2 843 984 | 30 135 → 30 135 | 160 → 160 |

### Выводы для выбора индексов

1. **История.** Экономия на чтении одного заказа составила 8,771 мс.
   Вставка 10 000 событий заняла на 6,628 мс больше. Индекс остаётся наиболее
   убедительным кандидатом для внедрения.
2. **Клиент.** Чтение ускорилось на 3,363 мс. Вставка партии заняла дополнительно
   17,408 мс. В первом эксперименте выигрыш чтения отсутствовал. Сначала стоит
   проверить оптимизацию расчёта сумм для выбранных заказов.
3. **Активные.** Выборка ускорилась на 17,696 мс. Вставка той же партии, что и
   для индекса клиента, обошлась на 6,446 мс дороже своего исходного варианта
   и сформировала дополнительно 751 980 байт WAL. Это стоимость добавления
   10 000 записей в изначально пустой частичный индекс в условиях этого теста.

UPDATE включает поиск строк. При вручении новые версии строк уже не удовлетворяют
условию частичного индекса. Объём WAL и число изменённых страниц совпали,
а разница в 1,697 мс не доказывает ускорения самой записи. Очистка старых
индексных записей в измерение не входит.

### Решение для схемы

| Индекс | Решение | Обоснование на данных эксперимента 3 |
|---|---|---|
| `idx_history_order_time` | Включён | Поиск по заказу заменил полный просмотр истории. Один вызов сэкономил 8,771 мс, добавка к 10 000 вставок составила 6,628 мс. |
| `(customer_id, created_at DESC, id DESC)` | Отклонён | На хронологическом наборе в одном опыте выборка ускорилась на 6,340 мс, в следующем на 3,363 мс. Вставка 10 000 заказов подорожала на 17,408 мс. Индекс не устраняет обработку почти всей таблицы позиций. Для этой выборки сначала стоит изменить расчёт сумм. |
| `idx_orders_active` | Включён | Для регулярного просмотра очереди экономия составила 17,696 мс на выборку. Доплата за 10 000 вставок составила 6,446 мс. На исходных 100 активных заказах индекс занял 16 kB. |

Выбор отражает приоритет истории заказа и регулярного просмотра активных доставок.
Частота вызовов в эксплуатации неизвестна. Пакетные измерения нельзя напрямую
переносить на одиночные HTTP-запросы или складывать их проценты. Замеры выполнены
для отдельных индексов. При проверке 19 декабря 2026 года после запуска полного
скрипта оба постоянных индекса восстановились, в базе осталось 100 000 заказов.
