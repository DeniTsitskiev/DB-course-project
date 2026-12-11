import argparse
import json
import sys
from contextlib import nullcontext
from itertools import islice
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from .database import connect


ORDER_FIELDS = {"external_id", "customer_id", "delivery_address_id", "establishment_id", "items"}
ORDER_IDS = ("customer_id", "delivery_address_id", "establishment_id")
MAX_BIGINT = 2**63 - 1


def input_text(value, field):
    if not isinstance(value, str) or not 1 <= len(value) <= 120 or value != value.strip():
        raise ValueError(f"{field} must contain between 1 and 120 characters without surrounding spaces.")
    if not value.isprintable():
        raise ValueError(f"{field} must contain printable characters.")
    return value


def is_identifier(value):
    return type(value) is int and 1 <= value <= MAX_BIGINT


def decode_order(raw_line):
    row = json.loads(raw_line.decode("utf-8-sig"))
    if not isinstance(row, dict) or set(row) != ORDER_FIELDS:
        raise ValueError(f"Expected an object with these fields: {', '.join(sorted(ORDER_FIELDS))}.")
    external_id = input_text(row.pop("external_id"), "external_id")

    for key in ORDER_IDS:
        if not is_identifier(row[key]):
            raise ValueError(f"{key} must be a positive bigint.")

    if not isinstance(row["items"], list):
        raise ValueError("items must be an array.")
    for item in row["items"]:
        if not isinstance(item, dict) or set(item) != {"product_id", "quantity"}:
            raise ValueError("Every item must have product_id and quantity fields.")
        if not is_identifier(item["product_id"]) or type(item["quantity"]) is not int:
            raise ValueError("Expected a positive bigint product_id and integer quantity.")
    row["items"].sort(key=lambda item: item["product_id"])
    return external_id, row


def store_order(connection, source, external_id, payload):
    previous = connection.execute("""
        SELECT payload = %s FROM imported_orders WHERE source = %s AND external_id = %s
    """, (Jsonb(payload), source, external_id)).fetchone()
    if previous is not None:
        if not previous[0]:
            raise ValueError("This source and external_id already belong to a different order.")
        return "skipped"

    order_id = connection.execute(
        "SELECT create_order(%s, %s, %s, %s)",
        (*[payload[key] for key in ORDER_IDS], Jsonb(payload["items"])),
    ).fetchone()[0]
    connection.execute("""
        INSERT INTO imported_orders (source, external_id, order_id, payload)
        VALUES (%s, %s, %s, %s)
    """, (source, external_id, order_id, Jsonb(payload)))
    return "imported"


def import_orders(connection, lines, source, batch_size, error_report):
    source = input_text(source, "source")
    if batch_size < 1:
        raise ValueError("Batch size must be positive.")
    rows = ((line_number, raw_line) for line_number, raw_line in enumerate(lines, 1) if raw_line.strip())
    counts = {"imported": 0, "skipped": 0, "rejected": 0}

    while batch := list(islice(rows, batch_size)):
        rejected = []
        with connection.transaction():
            # Keep imports from the same source in order across concurrent processes.
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('delivery.order_import:' || %s, 0))",
                (source,),
            )
            for line_number, raw_line in batch:
                external_id = None
                try:
                    external_id, payload = decode_order(raw_line)
                    with connection.transaction():
                        outcome = store_order(connection, source, external_id, payload)
                except (ValueError, RecursionError) as error:
                    rejected.append((line_number, external_id, "invalid_input", str(error)))
                except (psycopg.DataError, psycopg.IntegrityError) as error:
                    rejected.append((line_number, external_id, error.sqlstate, error.diag.message_primary))
                else:
                    counts[outcome] += 1
        for line_number, external_id, code, message in rejected:
            print(json.dumps({
                "line": line_number,
                "external_id": external_id,
                "code": code,
                "message": message,
            }, ensure_ascii=False), file=error_report)
        counts["rejected"] += len(rejected)

    return counts


def main():
    parser = argparse.ArgumentParser(description="Import a UTF-8 JSON Lines file of delivery orders.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--source", required=True, help="Stable name of the originating system.")
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--errors", type=Path, help="Write rejected rows to a new JSON Lines file.")
    args = parser.parse_args()

    try:
        input_text(args.source, "source")
        if args.batch_size < 1:
            raise ValueError("Batch size must be positive.")
        with args.file.open("rb") as lines, connect() as connection:
            report = args.errors.open("x", encoding="utf-8") if args.errors else nullcontext(sys.stderr)
            with report as error_report:
                counts = import_orders(connection, lines, args.source, args.batch_size, error_report)
    except (OSError, ValueError, psycopg.Error) as error:
        parser.exit(2, f"{error}\n")

    print(json.dumps(counts))
    sys.exit(1 if counts["rejected"] else 0)


if __name__ == "__main__":
    main()
