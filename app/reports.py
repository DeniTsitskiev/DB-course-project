from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field, create_model

from scripts.analytics import DEFAULTS, QUERY_PARAMETERS, run_query

from .database import Database
from .schemas import MAX_ID, EntityId, OrderStatus, Payload


router = APIRouter(prefix="/reports", tags=["Отчёты"])


def report_router(name, parameters):
    field_types = {
        "from_date": date, "to_date": date, "status": OrderStatus, "min_units": EntityId,
        "offset": Annotated[int, Field(ge=0, le=MAX_ID)],
        "limit": Annotated[int, Field(ge=1, le=200)],
    }
    fields = {}
    for field in parameters:
        default = DEFAULTS.get(field, ...)
        field_type = field_types.get(field, EntityId)
        if default is None:
            field_type = field_type | None
        fields[field] = (field_type, default)
    model_name = "".join(part.title() for part in name.split("_")) + "Params"
    query_model = create_model(model_name, __base__=Payload, **fields)

    @router.get(f"/{name}", name=f"report_{name}")
    def report(connection: Database, query: Annotated[query_model, Query()]) -> list[dict]:
        try:
            return run_query(connection, name, **query.model_dump())
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error


for query_name, query_parameters in QUERY_PARAMETERS.items():
    report_router(query_name, query_parameters)
