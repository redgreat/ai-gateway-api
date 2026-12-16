"""字典数据访问：sys_dict_types / sys_dict_items。"""

from __future__ import annotations

from typing import Any

from lunz.db import offset_limit, update_with_version
from lunz.db.pool import DictConnection

TYPE_COLS = "id, type_code, type_name, is_system, status, remark, version, created_at, updated_at"
ITEM_COLS = "id, type_code, item_value, item_label, sort, status, remark, version, created_at, updated_at"


def _types_where(keyword: str = "") -> tuple[str, list[Any]]:
    where = "WHERE t.deleted IS FALSE"
    params: list[Any] = []
    if keyword:
        where += " AND (t.type_code ILIKE %s OR t.type_name ILIKE %s)"
        like = f"%{keyword}%"
        params += [like, like]
    return where, params


async def list_types(conn: DictConnection, *, offset: int, limit: int, keyword: str = "") -> list[dict[str, Any]]:
    where, params = _types_where(keyword)
    page_sql, page_params = offset_limit(offset, limit)
    cols = ", ".join(f"t.{c.strip()}" for c in TYPE_COLS.split(","))
    cur = await conn.execute(
        f"""SELECT {cols},
                   (SELECT count(*) FROM sys_dict_items i WHERE i.type_code = t.type_code AND i.deleted IS FALSE) AS item_count
            FROM sys_dict_types t {where}
            ORDER BY t.type_code {page_sql}""",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_types(conn: DictConnection, *, keyword: str = "") -> int:
    where, params = _types_where(keyword)
    cur = await conn.execute(f"SELECT count(*) AS total FROM sys_dict_types t {where}", params)
    return int((await cur.fetchone())["total"])


async def find_type(conn: DictConnection, type_code: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {TYPE_COLS} FROM sys_dict_types WHERE type_code = %s AND deleted IS FALSE",
        (type_code,),
    )
    return await cur.fetchone()


async def insert_type(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        """INSERT INTO sys_dict_types (type_code, type_name, is_system, remark, created_by_id, updated_by_id)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
        (
            values["type_code"],
            values["type_name"],
            values.get("is_system", False),
            values.get("remark"),
            values["created_by_id"],
            values["created_by_id"],
        ),
    )
    row = await cur.fetchone()
    found = await find_type(conn, values["type_code"])
    if found is None or row is None:  # pragma: no cover - 同事务内插入后必存在
        raise RuntimeError("字典类型插入后读取失败")
    return found


async def update_type(
    conn: DictConnection,
    type_code: str,
    *,
    type_name: str,
    remark: str | None,
    status: str,
    operator_id: str,
    version: int,
) -> dict[str, Any] | None:
    return await update_with_version(
        conn,
        f"""UPDATE sys_dict_types
           SET type_name = %s, remark = %s, status = %s, updated_by_id = %s, version = version + 1
           WHERE type_code = %s AND deleted IS FALSE AND version = %s
           RETURNING {TYPE_COLS}""",
        (type_name, remark, status, operator_id, type_code, version),
    )


async def list_items(conn: DictConnection, type_code: str) -> list[dict[str, Any]]:
    cur = await conn.execute(
        f"SELECT {ITEM_COLS} FROM sys_dict_items WHERE type_code = %s AND deleted IS FALSE ORDER BY sort, item_value",
        (type_code,),
    )
    return list(await cur.fetchall())


async def list_enabled_items(conn: DictConnection, type_code: str) -> list[dict[str, Any]]:
    """前端下拉数据源：走 fn_getitemsbytype 函数。"""
    cur = await conn.execute("SELECT * FROM fn_getitemsbytype(%s)", (type_code,))
    return list(await cur.fetchall())


async def find_item(conn: DictConnection, item_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {ITEM_COLS} FROM sys_dict_items WHERE id = %s AND deleted IS FALSE",
        (item_id,),
    )
    return await cur.fetchone()


async def insert_item(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        """INSERT INTO sys_dict_items (type_code, item_value, item_label, sort, remark, created_by_id, updated_by_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (
            values["type_code"],
            values["item_value"],
            values["item_label"],
            values.get("sort", 0),
            values.get("remark"),
            values["created_by_id"],
            values["created_by_id"],
        ),
    )
    row = await cur.fetchone()
    found = await find_item(conn, row["id"])
    if found is None:  # pragma: no cover
        raise RuntimeError("字典项插入后读取失败")
    return found


async def update_item(
    conn: DictConnection, item_id: str, values: dict[str, Any], operator_id: str, version: int
) -> dict[str, Any] | None:
    return await update_with_version(
        conn,
        f"""UPDATE sys_dict_items
           SET item_label = %s, sort = %s, status = %s, remark = %s, updated_by_id = %s, version = version + 1
           WHERE id = %s AND deleted IS FALSE AND version = %s
           RETURNING {ITEM_COLS}""",
        (
            values["item_label"],
            values.get("sort", 0),
            values.get("status", "ACTIVE"),
            values.get("remark"),
            operator_id,
            item_id,
            version,
        ),
    )


async def soft_delete_item(conn: DictConnection, item_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        "UPDATE sys_dict_items SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s WHERE id = %s AND deleted IS FALSE",
        (operator_id, item_id),
    )
    return cur.rowcount > 0
