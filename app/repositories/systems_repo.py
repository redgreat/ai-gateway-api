"""integrated_systems + system_modules 数据访问。"""

from __future__ import annotations

from typing import Any

from lunz.db import jsonb, offset_limit, update_with_version
from lunz.db.pool import DictConnection

SYSTEM_COLS = (
    "id, system_code, name, owner_staff_id, access_mode, min_sdk_version, required_fields, status, "
    "version, remark, created_at, created_by_id, updated_at, updated_by_id"
)
MODULE_COLS = "id, system_code, module, display_name, first_seen_at, last_seen_at, created_at"
USER_COLS = "id, system_code, login_name, user_name, first_seen_at, last_seen_at, created_at"


async def insert_system(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO integrated_systems (system_code, name, owner_staff_id, access_mode, min_sdk_version, required_fields, remark, created_by_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {SYSTEM_COLS}""",
        (
            values["system_code"],
            values["name"],
            values.get("owner_staff_id"),
            values["access_mode"],
            values.get("min_sdk_version"),
            jsonb(values.get("required_fields") or {"module": True, "user": True}),
            values.get("remark"),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_system(conn: DictConnection, system_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {SYSTEM_COLS} FROM integrated_systems WHERE id = %s AND deleted IS FALSE", (system_id,)
    )
    return await cur.fetchone()


async def find_system_by_code(conn: DictConnection, system_code: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {SYSTEM_COLS} FROM integrated_systems WHERE system_code = %s AND deleted IS FALSE",
        (system_code,),
    )
    return await cur.fetchone()


def _list_where(keyword: str = "") -> tuple[str, list[Any]]:
    where = "WHERE TRUE"
    params: list[Any] = []
    if keyword:
        where += " AND (name ILIKE %s OR system_code ILIKE %s)"
        like = f"%{keyword}%"
        params += [like, like]
    return where, params


async def list_systems(conn: DictConnection, *, offset: int, limit: int, keyword: str = "") -> list[dict[str, Any]]:
    # DBFirst：列表走 v_system_list 视图（附负责人/模块数/Key 数）。不带 count——总数走 count_systems 懒查
    where, params = _list_where(keyword)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT * FROM v_system_list {where} ORDER BY created_at DESC, id {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_systems(conn: DictConnection, *, keyword: str = "") -> int:
    where, params = _list_where(keyword)
    cur = await conn.execute(f"SELECT count(*) AS total FROM v_system_list {where}", params)
    return int((await cur.fetchone())["total"])


async def update_system(
    conn: DictConnection, system_id: str, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any] | None:
    allowed = {"name", "owner_staff_id", "access_mode", "min_sdk_version", "required_fields", "remark"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key not in allowed:
            continue
        sets.append(f"{key} = %s")
        params.append(jsonb(value) if key == "required_fields" else value)
    if not sets:
        return await find_system(conn, system_id)
    sets.append("version = version + 1")
    sets.append("updated_by_id = %s")
    params.append(operator_id)
    params += [system_id, version]
    return await update_with_version(
        conn,
        f"""UPDATE integrated_systems SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {SYSTEM_COLS}""",
        params,
    )


async def set_system_status(
    conn: DictConnection, system_id: str, status: str, version: int, operator_id: str
) -> dict[str, Any] | None:
    return await update_with_version(
        conn,
        f"""UPDATE integrated_systems SET status = %s, version = version + 1, updated_by_id = %s
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {SYSTEM_COLS}""",
        (status, operator_id, system_id, version),
    )


async def soft_delete_system(conn: DictConnection, system_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE integrated_systems SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE AND status = 'DISABLED'""",
        (operator_id, system_id),
    )
    return cur.rowcount > 0


# ---- system_modules ----


async def list_modules(conn: DictConnection, system_code: str = "", *, limit: int = 200) -> list[dict[str, Any]]:
    if system_code:
        cur = await conn.execute(
            f"SELECT {MODULE_COLS} FROM system_modules WHERE system_code = %s ORDER BY module LIMIT %s",
            (system_code, limit),
        )
    else:
        cur = await conn.execute(
            f"SELECT {MODULE_COLS} FROM system_modules ORDER BY system_code, module LIMIT %s", (limit,)
        )
    return list(await cur.fetchall())


async def list_users(conn: DictConnection, system_code: str = "", *, limit: int = 500) -> list[dict[str, Any]]:
    if system_code:
        cur = await conn.execute(
            f"SELECT {USER_COLS} FROM system_users WHERE system_code = %s ORDER BY login_name LIMIT %s",
            (system_code, limit),
        )
    else:
        cur = await conn.execute(
            f"SELECT {USER_COLS} FROM system_users ORDER BY system_code, login_name LIMIT %s", (limit,)
        )
    return list(await cur.fetchall())


async def upsert_module(conn: DictConnection, system_code: str, module: str) -> None:
    await conn.execute(
        """INSERT INTO system_modules (system_code, module, first_seen_at, last_seen_at)
           VALUES (%s, %s, now(), now())
           ON CONFLICT (system_code, module) DO UPDATE SET last_seen_at = now()""",
        (system_code, module),
    )


async def upsert_user(conn: DictConnection, system_code: str, login_name: str, user_name: str | None) -> None:
    """使用人捕获：user_name 取最新上报值（空值不覆盖已有姓名）。"""
    await conn.execute(
        """INSERT INTO system_users (system_code, login_name, user_name, first_seen_at, last_seen_at)
           VALUES (%s, %s, %s, now(), now())
           ON CONFLICT (system_code, login_name) DO UPDATE SET
               last_seen_at = now(),
               user_name = COALESCE(EXCLUDED.user_name, system_users.user_name)""",
        (system_code, login_name, user_name),
    )


async def update_module_name(conn: DictConnection, module_id: str, name: str | None) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"UPDATE system_modules SET display_name = %s WHERE id = %s RETURNING {MODULE_COLS}",
        (name, module_id),
    )
    return await cur.fetchone()
