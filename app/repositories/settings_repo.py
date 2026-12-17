"""sys_settings 数据访问。"""

from __future__ import annotations

from typing import Any

from lunz.db import jsonb, offset_limit, update_with_version
from lunz.db.pool import DictConnection

COLS = (
    "id, setting_key, setting_value, value_type, setting_name, is_secret, remark, "
    "version, created_at, created_by_id, updated_at, updated_by_id"
)


def _keyword_where(keyword: str) -> tuple[str, list[Any]]:
    where = "WHERE deleted IS FALSE"
    params: list[Any] = []
    if keyword:
        where += " AND (setting_key ILIKE %s OR setting_name ILIKE %s)"
        params.append(f"%{keyword}%")
        params.append(f"%{keyword}%")
    return where, params


async def list_settings(
    conn: DictConnection, *, offset: int = 0, limit: int = 200, keyword: str = ""
) -> list[dict[str, Any]]:
    where, params = _keyword_where(keyword)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT {COLS} FROM sys_settings {where} ORDER BY setting_key {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_settings(conn: DictConnection, *, keyword: str = "") -> int:
    where, params = _keyword_where(keyword)
    cur = await conn.execute(f"SELECT count(*) AS total FROM sys_settings {where}", params)
    return int((await cur.fetchone())["total"])


async def find_by_key(conn: DictConnection, setting_key: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {COLS} FROM sys_settings WHERE setting_key = %s AND deleted IS FALSE",
        (setting_key,),
    )
    return await cur.fetchone()


async def upsert_setting(
    conn: DictConnection,
    *,
    setting_key: str,
    setting_value: Any,
    value_type: str,
    setting_name: str,
    is_secret: bool,
    remark: str | None,
    operator_id: str,
) -> dict[str, Any]:
    """按 key upsert；已存在时版本 +1。返回行。"""
    cur = await conn.execute(
        """INSERT INTO sys_settings (setting_key, setting_value, value_type, setting_name, is_secret, remark, created_by_id, updated_by_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (setting_key) WHERE deleted IS FALSE DO NOTHING
           RETURNING id""",
        (setting_key, jsonb(setting_value), value_type, setting_name, is_secret, remark, operator_id, operator_id),
    )
    row = await cur.fetchone()
    if row is None:
        # 部分唯一索引下 ON CONFLICT 推断不可靠时退化为 UPDATE
        cur = await conn.execute(
            """UPDATE sys_settings
               SET setting_value = %s, value_type = %s, setting_name = %s, is_secret = %s,
                   remark = %s, updated_by_id = %s, version = version + 1
               WHERE setting_key = %s AND deleted IS FALSE""",
            (jsonb(setting_value), value_type, setting_name, is_secret, remark, operator_id, setting_key),
        )
    return await find_by_key(conn, setting_key)  # type: ignore[return-value]


async def update_value(
    conn: DictConnection, setting_key: str, setting_value: Any, operator_id: str, version: int
) -> dict[str, Any] | None:
    """只改值（乐观锁）；并发冲突或不存在时 update_with_version 抛 VersionConflict。"""
    return await update_with_version(
        conn,
        f"""UPDATE sys_settings
           SET setting_value = %s, updated_by_id = %s, version = version + 1
           WHERE setting_key = %s AND deleted IS FALSE AND version = %s
           RETURNING {COLS}""",
        (jsonb(setting_value), operator_id, setting_key, version),
    )


async def list_by_prefix(conn: DictConnection, prefix: str) -> list[dict[str, Any]]:
    cur = await conn.execute(
        f"SELECT {COLS} FROM sys_settings WHERE setting_key LIKE %s AND deleted IS FALSE ORDER BY setting_key",
        (f"{prefix}%",),
    )
    return list(await cur.fetchall())
