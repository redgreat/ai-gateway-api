"""api_keys 数据访问。"""

from __future__ import annotations

import json
from typing import Any

from lunz.db import offset_limit, update_with_version
from lunz.db.pool import DictConnection

KEY_COLS = (
    "id, name, key_type, owner_type, bound_system_id, bound_staff_id, key_prefix, status, "
    "expires_at, rpm_override, tpm_override, allowed_ips, last_used_at, version, remark, "
    "created_at, created_by_id, updated_at, updated_by_id"
)
KEY_COLS_WITH_HASH = KEY_COLS + ", key_hash"


async def insert_key(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO api_keys (name, key_type, owner_type, bound_system_id, bound_staff_id, key_prefix, key_hash,
                                  expires_at, rpm_override, tpm_override, allowed_ips, remark, created_by_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
            RETURNING {KEY_COLS}""",
        (
            values["name"],
            values["key_type"],
            values.get("owner_type", "SYSTEM"),
            values.get("bound_system_id"),
            values.get("bound_staff_id"),
            values["key_prefix"],
            values["key_hash"],
            values.get("expires_at"),
            values.get("rpm_override"),
            values.get("tpm_override"),
            json.dumps(values.get("allowed_ips") or []),
            values.get("remark"),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_key(conn: DictConnection, key_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(f"SELECT {KEY_COLS} FROM api_keys WHERE id = %s AND deleted IS FALSE", (key_id,))
    return await cur.fetchone()


async def find_key_by_hash(conn: DictConnection, key_hash: str) -> dict[str, Any] | None:
    """调用面鉴权用：含停用 / 过期信息，由上层判断。"""
    cur = await conn.execute(
        f"SELECT {KEY_COLS_WITH_HASH} FROM api_keys WHERE key_hash = %s AND deleted IS FALSE", (key_hash,)
    )
    return await cur.fetchone()


def _list_where(
    keyword: str = "", key_type: str = "", bound_system_id: str = "", status: str = ""
) -> tuple[str, list[Any]]:
    where = "WHERE TRUE"
    params: list[Any] = []
    if keyword:
        where += " AND (name ILIKE %s OR key_prefix ILIKE %s)"
        like = f"%{keyword}%"
        params += [like, like]
    if key_type:
        where += " AND key_type = %s"
        params.append(key_type)
    if bound_system_id:
        where += " AND bound_system_id = %s"
        params.append(bound_system_id)
    if status:
        where += " AND status = %s"
        params.append(status)
    return where, params


async def list_keys(
    conn: DictConnection,
    *,
    offset: int,
    limit: int,
    keyword: str = "",
    key_type: str = "",
    bound_system_id: str = "",
    status: str = "",
) -> list[dict[str, Any]]:
    # DBFirst：列表走 v_api_key_list 视图（关联系统/人员名，绝不含 key_hash）。不带 count——总数走 count_keys 懒查
    where, params = _list_where(keyword, key_type, bound_system_id, status)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT * FROM v_api_key_list {where} ORDER BY created_at DESC, id {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_keys(
    conn: DictConnection, *, keyword: str = "", key_type: str = "", bound_system_id: str = "", status: str = ""
) -> int:
    where, params = _list_where(keyword, key_type, bound_system_id, status)
    cur = await conn.execute(f"SELECT count(*) AS total FROM v_api_key_list {where}", params)
    return int((await cur.fetchone())["total"])


async def update_key(
    conn: DictConnection, key_id: str, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any] | None:
    allowed = {"name", "expires_at", "rpm_override", "tpm_override", "remark", "bound_system_id", "allowed_ips"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key not in allowed:
            continue
        if key == "allowed_ips":
            sets.append("allowed_ips = %s::jsonb")
            params.append(json.dumps(value or []))
        else:
            sets.append(f"{key} = %s")
            params.append(value)
    if not sets:
        return await find_key(conn, key_id)
    sets.append("version = version + 1")
    sets.append("updated_by_id = %s")
    params.append(operator_id)
    params += [key_id, version]
    return await update_with_version(
        conn,
        f"""UPDATE api_keys SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {KEY_COLS}""",
        params,
    )


async def set_key_status(
    conn: DictConnection, key_id: str, status: str, version: int, operator_id: str
) -> dict[str, Any] | None:
    return await update_with_version(
        conn,
        f"""UPDATE api_keys SET status = %s, version = version + 1, updated_by_id = %s
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {KEY_COLS}""",
        (status, operator_id, key_id, version),
    )


async def soft_delete_key(conn: DictConnection, key_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE api_keys SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE AND status = 'DISABLED'""",
        (operator_id, key_id),
    )
    return cur.rowcount > 0


async def disable_personal_keys_for_staff(conn: DictConnection, staff_id: str, operator_id: str) -> int:
    """员工停用时级联停用其个人 Key（U07）；触发器会 NOTIFY 快照重载。"""
    cur = await conn.execute(
        """UPDATE api_keys
           SET status = 'DISABLED', version = version + 1, updated_by_id = %s
           WHERE bound_staff_id = %s AND owner_type = 'PERSONAL'
             AND deleted IS FALSE AND status = 'ACTIVE'""",
        (operator_id, staff_id),
    )
    return int(cur.rowcount or 0)


async def touch_last_used(conn: DictConnection, key_ids: list[str]) -> None:
    """日志写入器批量回写 last_used_at。"""
    if not key_ids:
        return
    await conn.execute(
        "UPDATE api_keys SET last_used_at = now() WHERE id = ANY(%s)",
        (key_ids,),
    )
