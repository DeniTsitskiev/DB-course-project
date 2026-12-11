from fastapi import HTTPException
from psycopg import sql


def required(row, resource):
    if row is None:
        raise HTTPException(status_code=404, detail=f"{resource} was not found.")
    return row


def insert_record(connection, table, values):
    return connection.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(
        sql.Identifier(table),
        sql.SQL(", ").join(sql.Identifier(column) for column in values),
        sql.SQL(", ").join(sql.Placeholder() for _ in values),
    ), tuple(values.values())).fetchone()


def update_record(connection, table, record_id, values):
    return connection.execute(sql.SQL("UPDATE {} SET {} WHERE id = %s RETURNING *").format(
        sql.Identifier(table),
        sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(column)) for column in values),
    ), (*values.values(), record_id)).fetchone()


def page_result(rows, page):
    return {"items": rows[:page.limit], "limit": page.limit, "offset": page.offset, "has_more": len(rows) > page.limit}


def paginate(connection, table, page, *, default_sort, sort_fields, id_column="id", conditions=()):
    sort = page.sort or default_sort
    if sort not in sort_fields:
        raise HTTPException(status_code=422, detail=f"Sort must be one of: {', '.join(sort_fields)}.")

    where = sql.SQL(" AND ").join(condition for condition, _ in conditions) if conditions else sql.SQL("true")
    query = sql.SQL("SELECT * FROM {} WHERE {} ORDER BY {} {} NULLS LAST, {} {} LIMIT %s OFFSET %s").format(
        sql.Identifier(table), where, sql.Identifier(sort), sql.SQL(page.direction),
        sql.Identifier(id_column), sql.SQL(page.direction),
    )
    params = [value for _, values in conditions for value in values]
    rows = connection.execute(query, (*params, page.limit + 1, page.offset)).fetchall()
    return page_result(rows, page)
