import argparse
import json
import os
import platform
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from uuid import uuid4

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from sqlalchemy.engine import make_url

from .analytics import SQL_DIR, query_arguments, run_query
from .database import connect
from .seed_data import seed_data


ROOT = Path(__file__).resolve().parents[1]
BASELINE = "0006"
INDEXED = "0007"
WARMUPS = 3
WRITE_QUERY = """
    UPDATE orders SET status = 'awaiting_courier'
    WHERE id = %(order_id)s AND status = 'placed'
"""
EXPLAIN = "EXPLAIN (ANALYZE, BUFFERS, WAL, TIMING OFF, FORMAT JSON) "


@contextmanager
def benchmark_schema():
    value = os.environ.get("DATABASE_URL")
    if not value:
        raise ValueError("Set DATABASE_URL before running the benchmark.")
    schema = f"delivery_benchmark_{uuid4().hex}"
    url = make_url(value).update_query_dict({"options": f"-c search_path={schema}"})
    with connect(autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield url
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def migrate(url, revision):
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = url
    command.upgrade(config, revision)


def explain(connection, statement, parameters, rollback=False):
    if rollback:
        # EXPLAIN ANALYZE executes DML. Undo the change and all trigger side effects.
        with connection.transaction(force_rollback=True):
            return connection.execute(EXPLAIN + statement, parameters, prepare=False).fetchone()[0][0]
    return connection.execute(EXPLAIN + statement, parameters, prepare=False).fetchone()[0][0]


def measure(connection, statement, parameters, runs, *, rollback=False):
    for _ in range(WARMUPS):
        explain(connection, statement, parameters, rollback)
    plans = [explain(connection, statement, parameters, rollback) for _ in range(runs)]
    execution_times = [plan["Execution Time"] for plan in plans]
    typical_time = median(execution_times)
    representative = min(plans, key=lambda plan: abs(plan["Execution Time"] - typical_time))
    shared_hits = [plan["Plan"].get("Shared Hit Blocks", 0) for plan in plans]
    shared_reads = [plan["Plan"].get("Shared Read Blocks", 0) for plan in plans]
    wal_bytes = [plan["Plan"].get("WAL Bytes", 0) for plan in plans]
    return {
        "execution_ms": execution_times,
        "median_execution_ms": typical_time,
        "median_planning_ms": median(plan["Planning Time"] for plan in plans),
        "median_shared_hit_blocks": median(shared_hits),
        "median_shared_read_blocks": median(shared_reads),
        "median_wal_bytes": median(wal_bytes),
        "representative_plan": representative,
    }


def index_sizes(connection):
    return dict(connection.execute("""
        SELECT idx.relname, pg_relation_size(idx.oid)
        FROM pg_class AS idx
        JOIN pg_namespace AS ns ON ns.oid = idx.relnamespace
        WHERE ns.nspname = current_schema() AND idx.relkind = 'i'
        ORDER BY idx.relname
    """).fetchall())


def run_benchmark(runs):
    if runs < 1:
        raise ValueError("The number of measured runs must be positive.")
    with benchmark_schema() as url:
        migrate(url, BASELINE)
        with connect(url, autocommit=True) as connection:
            dataset = seed_data(connection, "load")
            connection.execute("VACUUM (ANALYZE) orders, order_items, delivery_assignments, couriers")
            # Choose the busiest customer; the report period is a normal one-day lookup.
            customer_id = connection.execute("""
                SELECT customer_id FROM orders GROUP BY customer_id ORDER BY count(*) DESC, customer_id LIMIT 1
            """).fetchone()[0]
            placed_order = connection.execute("SELECT min(id) FROM orders WHERE status = 'placed'").fetchone()[0]
            queries = {
                "customer_orders": {"customer_id": customer_id, "limit": 50},
                "dispatch_queue": {"limit": 50},
                "top_products": {"from_date": "2026-11-16", "to_date": "2026-11-17", "min_units": 2, "limit": 50},
            }
            settings = connection.execute("""
                SELECT name, setting, unit FROM pg_settings
                WHERE name IN ('shared_buffers', 'work_mem', 'effective_cache_size',
                               'random_page_cost', 'max_parallel_workers_per_gather')
                ORDER BY name
            """).fetchall()
            baseline_indexes = index_sizes(connection)
            original_results = {name: run_query(connection, name, **params) for name, params in queries.items()}
            measurements = {name: {"parameters": params, "rows": len(original_results[name])}
                            for name, params in queries.items()}
            for phase, revision in (("before", BASELINE), ("after", INDEXED)):
                if phase == "after":
                    migrate(url, revision)
                for name, params in queries.items():
                    if run_query(connection, name, **params) != original_results[name]:
                        raise RuntimeError(f"Query results changed after migration: {name}.")
                    statement = (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8")
                    measurements[name][phase] = measure(connection, statement, query_arguments(name, params), runs)
                measurements.setdefault("mark_order_ready_update", {"parameters": {"order_id": placed_order}})
                measurements["mark_order_ready_update"][phase] = measure(
                    connection, WRITE_QUERY, {"order_id": placed_order}, runs, rollback=True,
                )
            if connection.execute("SELECT status FROM orders WHERE id = %s", (placed_order,)).fetchone()[0] != "placed":
                raise RuntimeError("The write benchmark left a changed order.")
            return {
                "server": connection.execute("SELECT version()").fetchone()[0],
                "client_platform": platform.platform(),
                "server_settings": {name: {"setting": setting, "unit": unit} for name, setting, unit in settings},
                "dataset": dataset,
                "migrations": {"before": BASELINE, "after": INDEXED},
                "warmups": WARMUPS,
                "runs": runs,
                "added_indexes_bytes": {name: size for name, size in index_sizes(connection).items()
                                        if name not in baseline_indexes},
                "measurements": measurements,
            }


def main():
    parser = argparse.ArgumentParser(description="Measure SQL plans before and after the delivery indexes.")
    parser.add_argument("--runs", type=int, default=9, help="Number of measured runs per query and phase.")
    parser.add_argument("--output", type=Path, help="Write the plans and measurements to a new JSON file.")
    args = parser.parse_args()

    try:
        if args.output is not None and args.output.exists():
            raise ValueError("Choose a new output filename.")
        result = run_benchmark(args.runs)
        if args.output is None:
            print(json.dumps(result, indent=2))
        else:
            with args.output.open("x", encoding="utf-8") as output:
                json.dump(result, output, indent=2)
                output.write("\n")
            print(f"Saved benchmark results to {args.output}.")
    except (OSError, ValueError, RuntimeError, psycopg.Error) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
