"""model_aliases + model_upstream_routes + model_alias_revisions 数据访问。"""

from __future__ import annotations

from typing import Any

from lunz.db import jsonb, offset_limit, update_with_version
from lunz.db.pool import DictConnection

ALIAS_COLS = (
    "id, alias, display_name, modality, required_capabilities, status, current_revision_id, "
    "published_at, price_policy_id, version, remark, created_at, created_by_id, updated_at, updated_by_id"
)
ROUTE_COLS = "id, alias_id, channel_model_id, priority, weight, is_enabled, version, created_at, created_by_id, updated_at, updated_by_id"
REVISION_COLS = "id, alias_id, revision_no, candidates, source_revision_id, published_by_id, published_at, created_at"


async def insert_alias(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO model_aliases (alias, display_name, modality, required_capabilities, price_policy_id, remark, created_by_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING {ALIAS_COLS}""",
        (
            values["alias"],
            values.get("display_name"),
            values["modality"],
            jsonb(values.get("required_capabilities") or {}),
            values.get("price_policy_id"),
            values.get("remark"),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_alias(conn: DictConnection, alias_id: str, *, for_update: bool = False) -> dict[str, Any] | None:
    lock = " FOR UPDATE" if for_update else ""
    cur = await conn.execute(
        f"SELECT {ALIAS_COLS} FROM model_aliases WHERE id = %s AND deleted IS FALSE{lock}", (alias_id,)
    )
    return await cur.fetchone()


async def find_alias_by_name(conn: DictConnection, alias: str) -> dict[str, Any] | None:
    cur = await conn.execute(f"SELECT {ALIAS_COLS} FROM model_aliases WHERE alias = %s AND deleted IS FALSE", (alias,))
    return await cur.fetchone()


def _list_where(keyword: str = "", status: str = "") -> tuple[str, list[Any]]:
    where = "WHERE TRUE"
    params: list[Any] = []
    if keyword:
        where += " AND (alias ILIKE %s OR display_name ILIKE %s)"
        like = f"%{keyword}%"
        params += [like, like]
    if status:
        where += " AND status = %s"
        params.append(status)
    return where, params


async def list_aliases(
    conn: DictConnection, *, offset: int, limit: int, keyword: str = "", status: str = ""
) -> list[dict[str, Any]]:
    # DBFirst：列表走 v_model_alias_list 视图（附线路数/最新修订号）。不带 count——总数走 count_aliases 懒查
    where, params = _list_where(keyword, status)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT * FROM v_model_alias_list {where} ORDER BY created_at DESC, id {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_aliases(conn: DictConnection, *, keyword: str = "", status: str = "") -> int:
    where, params = _list_where(keyword, status)
    cur = await conn.execute(f"SELECT count(*) AS total FROM v_model_alias_list {where}", params)
    return int((await cur.fetchone())["total"])


async def update_alias(
    conn: DictConnection, alias_id: str, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any] | None:
    allowed = {"display_name", "required_capabilities", "price_policy_id", "remark"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key not in allowed:
            continue
        sets.append(f"{key} = %s")
        params.append(jsonb(value) if key == "required_capabilities" else value)
    if not sets:
        return await find_alias(conn, alias_id)
    sets.append("version = version + 1")
    sets.append("updated_by_id = %s")
    params.append(operator_id)
    params += [alias_id, version]
    return await update_with_version(
        conn,
        f"""UPDATE model_aliases SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {ALIAS_COLS}""",
        params,
    )


async def set_alias_status(
    conn: DictConnection,
    alias_id: str,
    target: str,
    operator_id: str,
    *,
    current_revision_id: str | None = None,
) -> dict[str, Any] | None:
    if current_revision_id:
        cur = await conn.execute(
            f"""UPDATE model_aliases
                SET status = %s, current_revision_id = %s, published_at = now(), version = version + 1, updated_by_id = %s
                WHERE id = %s AND deleted IS FALSE
                RETURNING {ALIAS_COLS}""",
            (target, current_revision_id, operator_id, alias_id),
        )
    else:
        cur = await conn.execute(
            f"""UPDATE model_aliases SET status = %s, version = version + 1, updated_by_id = %s
                WHERE id = %s AND deleted IS FALSE
                RETURNING {ALIAS_COLS}""",
            (target, operator_id, alias_id),
        )
    return await cur.fetchone()


async def soft_delete_alias(conn: DictConnection, alias_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE model_aliases SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE AND status = 'DRAFT'""",
        (operator_id, alias_id),
    )
    return cur.rowcount > 0


# ---- model_upstream_routes ----


async def insert_route(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO model_upstream_routes (alias_id, channel_model_id, priority, weight, created_by_id)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING {ROUTE_COLS}""",
        (
            values["alias_id"],
            values["channel_model_id"],
            values.get("priority", 0),
            values.get("weight", 100),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def list_routes(conn: DictConnection, alias_id: str) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "SELECT * FROM v_alias_route_list WHERE alias_id = %s ORDER BY priority, id",
        (alias_id,),
    )
    return list(await cur.fetchall())


async def find_route(conn: DictConnection, route_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {ROUTE_COLS} FROM model_upstream_routes WHERE id = %s AND deleted IS FALSE", (route_id,)
    )
    return await cur.fetchone()


async def update_route(
    conn: DictConnection, route_id: str, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any] | None:
    allowed = {"priority", "weight", "is_enabled"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key in allowed:
            sets.append(f"{key} = %s")
            params.append(value)
    if not sets:
        return await find_route(conn, route_id)
    sets.append("version = version + 1")
    sets.append("updated_by_id = %s")
    params.append(operator_id)
    params += [route_id, version]
    return await update_with_version(
        conn,
        f"""UPDATE model_upstream_routes SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {ROUTE_COLS}""",
        params,
    )


async def soft_delete_route(conn: DictConnection, route_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE model_upstream_routes SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE""",
        (operator_id, route_id),
    )
    return cur.rowcount > 0


async def count_enabled_routes(conn: DictConnection, alias_id: str) -> int:
    cur = await conn.execute(
        "SELECT count(*) AS n FROM model_upstream_routes WHERE alias_id = %s AND deleted IS FALSE AND is_enabled",
        (alias_id,),
    )
    return (await cur.fetchone())["n"]


# ---- model_alias_revisions ----


async def next_revision_no(conn: DictConnection, alias_id: str) -> int:
    cur = await conn.execute(
        "SELECT COALESCE(max(revision_no), 0) + 1 AS n FROM model_alias_revisions WHERE alias_id = %s",
        (alias_id,),
    )
    return (await cur.fetchone())["n"]


async def insert_revision(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO model_alias_revisions (alias_id, revision_no, candidates, source_revision_id, published_by_id, published_at)
            VALUES (%s, %s, %s, %s, %s, now())
            RETURNING {REVISION_COLS}""",
        (
            values["alias_id"],
            values["revision_no"],
            jsonb(values["candidates"]),
            values.get("source_revision_id"),
            values.get("published_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_revision(conn: DictConnection, revision_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(f"SELECT {REVISION_COLS} FROM model_alias_revisions WHERE id = %s", (revision_id,))
    return await cur.fetchone()


async def list_revisions(conn: DictConnection, alias_id: str) -> list[dict[str, Any]]:
    cur = await conn.execute(
        f"SELECT {REVISION_COLS} FROM model_alias_revisions WHERE alias_id = %s ORDER BY revision_no DESC",
        (alias_id,),
    )
    return list(await cur.fetchall())


async def list_published_alias_names(conn: DictConnection) -> list[str]:
    """复制配置用：全部已发布模型别名（按名排序）。"""
    cur = await conn.execute(
        "SELECT alias FROM model_aliases WHERE deleted IS FALSE AND status = 'PUBLISHED' ORDER BY alias"
    )
    return [row["alias"] for row in await cur.fetchall()]


async def available_candidates(conn: DictConnection, model_ids: list[str]) -> set[tuple[str, str, str]]:
    """回滚前改用当前渠道状态校验历史候选，不依赖编辑中的草稿。"""
    cur = await conn.execute(
        """SELECT cm.id, cm.channel_id, cm.upstream_model
           FROM channel_models cm JOIN channels c ON c.id = cm.channel_id
           WHERE cm.id = ANY(%s) AND NOT cm.deleted AND cm.is_enabled
             AND NOT c.deleted AND c.admin_status = 'ACTIVE'""",
        (model_ids,),
    )
    return {(row["id"], row["channel_id"], row["upstream_model"]) for row in await cur.fetchall()}
