"""price_policies + price_policy_versions 数据访问。"""

from __future__ import annotations

from typing import Any

from lunz.db import jsonb, offset_limit, update_with_version
from lunz.db.pool import DictConnection

POLICY_COLS = (
    "id, name, status, current_version_id, remark, version, created_at, created_by_id, updated_at, updated_by_id"
)
VERSION_COLS = "id, policy_id, version_no, periods, created_at, created_by_id"


async def insert_policy(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO price_policies (name, remark, created_by_id)
            VALUES (%s, %s, %s) RETURNING {POLICY_COLS}""",
        (values["name"], values.get("remark"), values.get("created_by_id")),
    )
    return await cur.fetchone()


async def find_policy(conn: DictConnection, policy_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {POLICY_COLS} FROM price_policies WHERE id = %s AND deleted IS FALSE", (policy_id,)
    )
    return await cur.fetchone()


async def find_policy_by_name(conn: DictConnection, name: str) -> dict[str, Any] | None:
    cur = await conn.execute(f"SELECT {POLICY_COLS} FROM price_policies WHERE name = %s AND deleted IS FALSE", (name,))
    return await cur.fetchone()


def _list_where(keyword: str = "", status: str = "") -> tuple[str, list[Any]]:
    where = "WHERE TRUE"  # 视图已排除逻辑删除
    params: list[Any] = []
    if keyword:
        where += " AND name ILIKE %s"
        params.append(f"%{keyword}%")
    if status:
        where += " AND status = %s"
        params.append(status)
    return where, params


async def list_policies(
    conn: DictConnection, *, offset: int, limit: int, keyword: str = "", status: str = ""
) -> list[dict[str, Any]]:
    where, params = _list_where(keyword, status)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT * FROM v_price_policy_list {where} ORDER BY created_at DESC {page_sql}",
        (*params, *page_params),
    )
    return list(await cur.fetchall())


async def count_policies(conn: DictConnection, *, keyword: str = "", status: str = "") -> int:
    where, params = _list_where(keyword, status)
    cur = await conn.execute(f"SELECT count(*) AS total FROM v_price_policy_list {where}", params)
    return int((await cur.fetchone())["total"])


async def update_policy(
    conn: DictConnection, policy_id: str, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any] | None:
    allowed = {"name", "remark", "status", "current_version_id"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key not in allowed:
            continue
        sets.append(f"{key} = %s")
        params.append(value)
    if not sets:
        return await find_policy(conn, policy_id)
    sets.append("version = version + 1")
    sets.append("updated_by_id = %s")
    params.append(operator_id)
    params += [policy_id, version]
    return await update_with_version(
        conn,
        f"""UPDATE price_policies SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {POLICY_COLS}""",
        params,
    )


async def insert_version(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO price_policy_versions (policy_id, version_no, periods, created_by_id)
            VALUES (%s, %s, %s, %s) RETURNING {VERSION_COLS}""",
        (values["policy_id"], values["version_no"], jsonb(values["periods"]), values.get("created_by_id")),
    )
    return await cur.fetchone()


async def find_version(conn: DictConnection, version_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(f"SELECT {VERSION_COLS} FROM price_policy_versions WHERE id = %s", (version_id,))
    return await cur.fetchone()


async def next_version_no(conn: DictConnection, policy_id: str) -> int:
    cur = await conn.execute(
        "SELECT coalesce(max(version_no), 0) + 1 AS no FROM price_policy_versions WHERE policy_id = %s", (policy_id,)
    )
    return int((await cur.fetchone())["no"])


async def list_versions(conn: DictConnection, policy_id: str) -> list[dict[str, Any]]:
    cur = await conn.execute(
        f"SELECT {VERSION_COLS} FROM price_policy_versions WHERE policy_id = %s ORDER BY version_no DESC", (policy_id,)
    )
    return list(await cur.fetchall())


async def count_models_using(conn: DictConnection, policy_id: str) -> int:
    cur = await conn.execute(
        "SELECT count(*) AS n FROM model_aliases WHERE price_policy_id = %s AND deleted IS FALSE", (policy_id,)
    )
    return int((await cur.fetchone())["n"])


async def list_model_aliases_using(conn: DictConnection, policy_id: str) -> list[str]:
    """绑定该策略的模型别名名称（未删除，按名排序），用于停用被拒时的提示。"""
    cur = await conn.execute(
        "SELECT alias FROM model_aliases WHERE price_policy_id = %s AND deleted IS FALSE ORDER BY alias", (policy_id,)
    )
    return [row["alias"] for row in await cur.fetchall()]


async def soft_delete_policy(conn: DictConnection, policy_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE price_policies SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE AND status = 'DRAFT'""",
        (operator_id, policy_id),
    )
    return cur.rowcount > 0
