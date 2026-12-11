from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response
from psycopg import sql
from pydantic import BaseModel

from .database import Database, PathId
from .repository import insert_record, page_result, paginate, required, update_record
from .schemas import (
    AddressLabel, ArchiveQuery, CourierCreate, CourierPatch, CourierQuery, CustomerCreate, CustomerPatch,
    EstablishmentCreate, EstablishmentPatch, PageQuery, ProductCreate, ProductPatch, ProductQuery,
    SavedAddress, SearchQuery, VehicleCreate, VehiclePatch,
)


@dataclass(frozen=True)
class Resource:
    table: str
    tag: str
    create_model: type[BaseModel]
    patch_model: type[BaseModel]
    list_model: type[SearchQuery]
    searchable: tuple[str, ...]
    sortable: tuple[str, ...]
    nullable: tuple[str, ...] = ()


RESOURCES = (
    Resource("customers", "Клиенты", CustomerCreate, CustomerPatch, ArchiveQuery,
             ("first_name", "last_name", "phone", "email"),
             ("id", "first_name", "last_name", "registered_at"), ("email",)),
    Resource("establishments", "Заведения", EstablishmentCreate, EstablishmentPatch, ArchiveQuery,
             ("name", "phone"), ("id", "name")),
    Resource("products", "Товары", ProductCreate, ProductPatch, ProductQuery,
             ("name", "description"), ("id", "name", "current_price"), ("description",)),
    Resource("couriers", "Курьеры", CourierCreate, CourierPatch, CourierQuery,
             ("first_name", "last_name", "phone"), ("id", "last_name", "sector_id"), ("vehicle_id",)),
    Resource("vehicles", "Транспорт", VehicleCreate, VehiclePatch, SearchQuery,
             ("plate_number", "model"), ("id", "plate_number", "model", "load_capacity_kg")),
)

router = APIRouter()


def write_values(connection, values):
    if "address" in values:
        values["address_id"] = insert_record(connection, "addresses", values.pop("address"))["id"]
    return values


def resource_router(resource):
    table = resource.table
    endpoints = APIRouter(prefix=f"/{table}", tags=[resource.tag])

    @endpoints.get("", name=f"list_{table}")
    def list_records(connection: Database, query: Annotated[resource.list_model, Query()]) -> dict:
        conditions = []
        if query.q is not None:
            columns = sql.SQL(", ").join(sql.Identifier(key) for key in resource.searchable)
            conditions.append((
                sql.SQL("strpos(lower(concat_ws(' ', {}) COLLATE pg_catalog.pg_c_utf8), "
                        "lower(%s COLLATE pg_catalog.pg_c_utf8)) > 0").format(columns), (query.q,),
            ))
        for key in ("establishment_id", "sector_id"):
            value = getattr(query, key, None)
            if value is not None:
                conditions.append((sql.SQL("{} = %s").format(sql.Identifier(key)), (value,)))
        if isinstance(query, ArchiveQuery):
            archived = "archived_at IS NOT NULL" if query.archived else "archived_at IS NULL"
            conditions.append((sql.SQL(archived), ()))
        return paginate(connection, table, query, default_sort="id", sort_fields=resource.sortable, conditions=conditions)

    @endpoints.get("/{record_id}", name=f"get_{table}")
    def get_record(record_id: PathId, connection: Database) -> dict:
        return required(connection.execute(
            sql.SQL("SELECT * FROM {} WHERE id = %s").format(sql.Identifier(table)), (record_id,),
        ).fetchone(), table)

    @endpoints.post("", status_code=201, name=f"create_{table}")
    def create_record(payload: resource.create_model, connection: Database) -> dict:
        with connection.transaction():
            return insert_record(connection, table, write_values(connection, payload.model_dump()))

    @endpoints.patch("/{record_id}", name=f"update_{table}")
    def patch_record(record_id: PathId, payload: resource.patch_model, connection: Database) -> dict:
        values = payload.model_dump(exclude_unset=True)
        if not values or any(value is None and key not in resource.nullable for key, value in values.items()):
            raise HTTPException(status_code=422, detail="Provide at least one change and values for required fields.")
        with connection.transaction():
            return required(update_record(connection, table, record_id, write_values(connection, values)), table)

    @endpoints.delete("/{record_id}", status_code=204, name=f"delete_{table}")
    def delete_record(record_id: PathId, connection: Database):
        if table == "vehicles":
            statement = sql.SQL("DELETE FROM vehicles WHERE id = %s RETURNING id")
        else:
            extra = sql.SQL(", on_shift = false") if table == "couriers" else sql.SQL("")
            statement = sql.SQL("UPDATE {} SET archived_at = COALESCE(archived_at, clock_timestamp()) {} "
                                "WHERE id = %s RETURNING id").format(sql.Identifier(table), extra)
        required(connection.execute(statement, (record_id,)).fetchone(), table)
        return Response(status_code=204)

    return endpoints


for resource in RESOURCES:
    router.include_router(resource_router(resource))


@router.get("/sectors", tags=["Секторы"])
def sectors(connection: Database, query: Annotated[PageQuery, Query()]) -> dict:
    return paginate(connection, "sectors", query, default_sort="id", sort_fields=("id", "grid_column", "grid_row"))


def saved_address(connection, customer_id, address_id):
    return required(connection.execute("""
        SELECT a.*, ca.label, ca.archived_at
        FROM customer_addresses AS ca JOIN addresses AS a ON a.id = ca.address_id
        WHERE ca.customer_id = %s AND ca.address_id = %s
    """, (customer_id, address_id)).fetchone(), "Saved address")


@router.get("/customers/{customer_id}/addresses", tags=["Адреса клиента"])
def addresses(customer_id: PathId, connection: Database, query: Annotated[ArchiveQuery, Query()]) -> dict:
    required(connection.execute("SELECT id FROM customers WHERE id = %s", (customer_id,)).fetchone(), "Customer")
    sort = query.sort or "id"
    if sort not in ("id", "label", "address_text"):
        raise HTTPException(status_code=422, detail="Sort must be one of: id, label, address_text.")
    direction = sql.SQL(query.direction)
    rows = connection.execute(sql.SQL("""
        SELECT a.*, ca.label, ca.archived_at
        FROM customer_addresses AS ca JOIN addresses AS a ON a.id = ca.address_id
        WHERE ca.customer_id = %s AND (ca.archived_at IS NOT NULL) = %s
          AND (%s::text IS NULL OR strpos(
              lower(concat_ws(' ', ca.label, a.address_text) COLLATE pg_catalog.pg_c_utf8),
              lower(%s COLLATE pg_catalog.pg_c_utf8)
          ) > 0)
        ORDER BY {} {} NULLS LAST, a.id {} LIMIT %s OFFSET %s
    """).format(sql.Identifier(sort), direction, direction), (
        customer_id, query.archived, query.q, query.q, query.limit + 1, query.offset,
    )).fetchall()
    return page_result(rows, query)


@router.get("/customers/{customer_id}/addresses/{address_id}", tags=["Адреса клиента"])
def get_address(customer_id: PathId, address_id: PathId, connection: Database) -> dict:
    return saved_address(connection, customer_id, address_id)


@router.post("/customers/{customer_id}/addresses", status_code=201, tags=["Адреса клиента"])
def add_address(customer_id: PathId, payload: SavedAddress, connection: Database) -> dict:
    with connection.transaction():
        required(connection.execute(
            "SELECT id FROM customers WHERE id = %s AND archived_at IS NULL FOR SHARE", (customer_id,),
        ).fetchone(), "Active customer")
        address = insert_record(connection, "addresses", payload.model_dump(exclude={"label"}))
        insert_record(connection, "customer_addresses", {
            "customer_id": customer_id, "address_id": address["id"], "label": payload.label,
        })
        return {**address, "label": payload.label, "archived_at": None}


@router.patch("/customers/{customer_id}/addresses/{address_id}", tags=["Адреса клиента"])
def patch_address(customer_id: PathId, address_id: PathId, payload: AddressLabel, connection: Database) -> dict:
    with connection.transaction():
        required(connection.execute("""
            UPDATE customer_addresses SET label = %s
            WHERE customer_id = %s AND address_id = %s RETURNING address_id
        """, (payload.label, customer_id, address_id)).fetchone(), "Saved address")
        return saved_address(connection, customer_id, address_id)


@router.delete("/customers/{customer_id}/addresses/{address_id}", status_code=204, tags=["Адреса клиента"])
def archive_address(customer_id: PathId, address_id: PathId, connection: Database):
    required(connection.execute("""
        UPDATE customer_addresses SET archived_at = COALESCE(archived_at, clock_timestamp())
        WHERE customer_id = %s AND address_id = %s RETURNING address_id
    """, (customer_id, address_id)).fetchone(), "Saved address")
    return Response(status_code=204)
