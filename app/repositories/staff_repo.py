"""staff + identity_bindings 数据访问。"""

from __future__ import annotations

from typing import Any

from lunz.db import offset_limit, update_with_version
from lunz.db.pool import DictConnection

STAFF_COLS = "id, zr_employee_no, name, department, status, last_login_at, version, created_at, created_by_id, updated_at, updated_by_id"
BINDING_COLS = "id, staff_id, provider, external_id, external_login, last_synced_at, version"


async def find_staff_by_employee_no(conn: DictConnection, employee_no: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {STAFF_COLS} FROM staff WHERE zr_employee_no = %s AND deleted IS FALSE",
        (employee_no,),
    )
    return await cur.fetchone()


async def find_staff_by_id(conn: DictConnection, staff_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {STAFF_COLS} FROM staff WHERE id = %s AND deleted IS FALSE",
        (staff_id,),
    )
    return await cur.fetchone()


def _list_where(keyword: str = "") -> tuple[str, list[Any]]:
    where = "WHERE TRUE"
    params: list[Any] = []
    if keyword:
        where += " AND (name ILIKE %s OR zr_employee_no ILIKE %s)"
        like = f"%{keyword}%"
        params += [like, like]
    return where, params


async def list_staff(conn: DictConnection, *, offset: int, limit: int, keyword: str = "") -> list[dict[str, Any]]:
    # DBFirst：列表走 v_staff_list 视图（附 UCS 绑定登录名）。不带 count——总数走 count_staff 懒查
    where, params = _list_where(keyword)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT * FROM v_staff_list {where} ORDER BY zr_employee_no {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_staff(conn: DictConnection, *, keyword: str = "") -> int:
    where, params = _list_where(keyword)
    cur = await conn.execute(f"SELECT count(*) AS total FROM v_staff_list {where}", params)
    return int((await cur.fetchone())["total"])


async def insert_staff(
    conn: DictConnection,
    *,
    zr_employee_no: str,
    name: str,
    created_by_id: str | None = None,
) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO staff (zr_employee_no, name, created_by_id)
            VALUES (%s, %s, %s) RETURNING {STAFF_COLS}""",
        (zr_employee_no, name, created_by_id),
    )
    return await cur.fetchone()


async def touch_last_login(conn: DictConnection, staff_id: str) -> None:
    await conn.execute("UPDATE staff SET last_login_at = now() WHERE id = %s", (staff_id,))


async def sync_staff_name(conn: DictConnection, staff_id: str, name: str) -> None:
    """登录时按 UCS 令牌姓名同步档案（不触碰版本号——非业务编辑，只是身份源对齐）。"""
    await conn.execute("UPDATE staff SET name = %s WHERE id = %s", (name, staff_id))


async def sync_staff_department(conn: DictConnection, staff_id: str, department: str) -> None:
    """按用户中心同步部门（空串=已同步但 UCS 无部门；NULL=未同步）。不触碰版本号。"""
    await conn.execute("UPDATE staff SET department = %s WHERE id = %s", (department, staff_id))


async def set_staff_status(
    conn: DictConnection, staff_id: str, status: str, version: int, operator_id: str
) -> dict[str, Any] | None:
    return await update_with_version(
        conn,
        f"""UPDATE staff SET status = %s, version = version + 1, updated_by_id = %s
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {STAFF_COLS}""",
        (status, operator_id, staff_id, version),
    )


async def find_binding(conn: DictConnection, provider: str, external_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {BINDING_COLS} FROM identity_bindings WHERE provider = %s AND external_id = %s AND deleted IS FALSE",
        (provider, external_id),
    )
    return await cur.fetchone()


async def find_binding_by_staff(conn: DictConnection, staff_id: str) -> dict[str, Any] | None:
    """按本地 staff 反查 UCS 绑定（拿 external_id 拉用户详情用）。"""
    cur = await conn.execute(
        f"SELECT {BINDING_COLS} FROM identity_bindings WHERE staff_id = %s AND provider = 'UCS' AND deleted IS FALSE",
        (staff_id,),
    )
    return await cur.fetchone()


async def insert_binding(
    conn: DictConnection,
    *,
    staff_id: str,
    provider: str,
    external_id: str,
    external_login: str | None,
) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO identity_bindings (staff_id, provider, external_id, external_login, last_synced_at)
            VALUES (%s, %s, %s, %s, now()) RETURNING {BINDING_COLS}""",
        (staff_id, provider, external_id, external_login),
    )
    return await cur.fetchone()


async def touch_binding_sync(conn: DictConnection, binding_id: str, external_login: str | None) -> None:
    await conn.execute(
        "UPDATE identity_bindings SET last_synced_at = now(), external_login = COALESCE(%s, external_login) WHERE id = %s",
        (external_login, binding_id),
    )
