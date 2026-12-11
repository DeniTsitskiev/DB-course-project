import logging

import psycopg
from fastapi import FastAPI
from fastapi.responses import JSONResponse, RedirectResponse

from . import catalog, orders, reports
from .database import Database


logger = logging.getLogger(__name__)
app = FastAPI(
    title="Система доставки",
    version="1.0.0",
    description="Учебный API для оформления и доставки заказов, управления справочниками и получения отчётов.",
)
app.include_router(catalog.router)
app.include_router(orders.router)
app.include_router(reports.router)


@app.exception_handler(psycopg.Error)
async def handle_database_error(request, error):
    state = error.sqlstate or ""
    if state == "P0002":
        status, detail = 404, error.diag.message_primary
    elif state in {"23505", "23503", "40001", "40P01", "55P03"}:
        status, detail = 409, {
            "23505": "A record with the same unique values already exists.",
            "23503": "The operation conflicts with related records.",
        }.get(state, "Concurrent database change. Retry the request.")
    elif state.startswith("22") or state in {"23502", "23514"}:
        status, detail = 422, error.diag.message_primary
    elif isinstance(error, psycopg.OperationalError):
        status, detail = 503, "The database is unavailable."
    else:
        logger.error("Unexpected database error (SQLSTATE %s)", state)
        status, detail = 500, "Unexpected database error."
    return JSONResponse(status_code=status, content={"detail": detail})


@app.get("/", include_in_schema=False)
def index():
    return RedirectResponse("/docs")


@app.get("/health", tags=["Состояние"])
def health(connection: Database) -> dict:
    connection.execute("SELECT 1").fetchone()
    return {"status": "ok"}
