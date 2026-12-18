"""routing_rules + routing_kills 数据访问。"""

from __future__ import annotations

from typing import Any

from lunz.db import jsonb, offset_limit, update_with_version
from lunz.db.pool import DictConnection

RULE_COLS = (
    "id, layer, target, target_key, metric, window_unit, threshold, action, is_enabled, "
    "version, remark, created_at, created_by_id, updated_at, updated_by_id"
)
KILL_COLS = (
    "id, layer, target, target_key, reason, status, expires_at, lifted_at, lifted_by_id, created_at, created_by_id"
)


async def insert_rule(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO routing_rules (layer, target, target_key, metric, window_unit, threshold, action, remark, created_by_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {RULE_COLS}""",
        (
            values["layer"],
            jsonb(values["target"]),
            values["target_key"],
            values["metric"],
            values["window_unit"],
            values["threshold"],
            values.get("action", "REJECT"),
            values.get("remark"),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_rule(conn: DictConnection, rule_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(f"SELECT {RULE_COLS} FROM routing_rules WHERE id = %s AND deleted IS FALSE", (rule_id,))
    return await cur.fetchone()


def _rules_where(layer: str = "", target_key: str = "") -> tuple[str, list[Any]]:
    where = "WHERE TRUE"
    params: list[Any] = []
    if layer:
        where += " AND layer = %s"
        params.append(layer)
    if target_key:
        where += " AND target_key LIKE %s"
        params.append(f"{target_key}%")
    return where, params


async def list_rules(
    conn: DictConnection, *, offset: int, limit: int, layer: str = "", target_key: str = ""
) -> list[dict[str, Any]]:
    # DBFirst：列表走 v_routing_rule_list 视图。不带 count——总数走 count_rules 懒查
    where, params = _rules_where(layer, target_key)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT * FROM v_routing_rule_list {where} ORDER BY layer, target_key {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_rules(conn: DictConnection, *, layer: str = "", target_key: str = "") -> int:
    where, params = _rules_where(layer, target_key)
    cur = await conn.execute(f"SELECT count(*) AS total FROM v_routing_rule_list {where}", params)
    return int((await cur.fetchone())["total"])


async def update_rule(
    conn: DictConnection, rule_id: str, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any] | None:
    allowed = {"threshold", "action", "is_enabled", "remark"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key in allowed:
            sets.append(f"{key} = %s")
            params.append(value)
    if not sets:
        return await find_rule(conn, rule_id)
    sets.append("version = version + 1")
    sets.append("updated_by_id = %s")
    params.append(operator_id)
    params += [rule_id, version]
    return await update_with_version(
        conn,
        f"""UPDATE routing_rules SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {RULE_COLS}""",
        params,
    )


async def soft_delete_rule(conn: DictConnection, rule_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE routing_rules SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE""",
        (operator_id, rule_id),
    )
    return cur.rowcount > 0


async def soft_delete_rules_by_target(
    conn: DictConnection, *, layer: str, target_key: str, operator_id: str
) -> int:
    """按层级+目标键批量软删规则（删除 Key 时级联清理 API 层限额）。"""
    cur = await conn.execute(
        """UPDATE routing_rules SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE layer = %s AND target_key = %s AND deleted IS FALSE""",
        (operator_id, layer, target_key),
    )
    return int(cur.rowcount or 0)


# ---- routing_kills ----


async def insert_kill(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO routing_kills (layer, target, target_key, reason, expires_at, created_by_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING {KILL_COLS}""",
        (
            values["layer"],
            jsonb(values["target"]),
            values["target_key"],
            values["reason"],
            values.get("expires_at"),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_kill(conn: DictConnection, kill_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(f"SELECT {KILL_COLS} FROM routing_kills WHERE id = %s", (kill_id,))
    return await cur.fetchone()


def _kills_where(status: str = "") -> tuple[str, list[Any]]:
    where = "WHERE TRUE"
    params: list[Any] = []
    if status:
        where += " AND status = %s"
        params.append(status)
    return where, params


async def list_kills(conn: DictConnection, *, offset: int, limit: int, status: str = "") -> list[dict[str, Any]]:
    where, params = _kills_where(status)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT * FROM v_routing_kill_list {where} ORDER BY created_at DESC, id {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_kills(conn: DictConnection, *, status: str = "") -> int:
    where, params = _kills_where(status)
    cur = await conn.execute(f"SELECT count(*) AS total FROM v_routing_kill_list {where}", params)
    return int((await cur.fetchone())["total"])


async def lift_kill(conn: DictConnection, kill_id: str, operator_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"""UPDATE routing_kills SET status = 'LIFTED', lifted_at = now(), lifted_by_id = %s
            WHERE id = %s AND status = 'ACTIVE'
            RETURNING {KILL_COLS}""",
        (operator_id, kill_id),
    )
    return await cur.fetchone()


async def exists_active_kill(conn: DictConnection, layer: str, target_key: str) -> bool:
    cur = await conn.execute(
        """SELECT 1 FROM routing_kills
           WHERE layer = %s AND target_key = %s AND status = 'ACTIVE' AND (expires_at IS NULL OR expires_at > now())
           LIMIT 1""",
        (layer, target_key),
    )
    return await cur.fetchone() is not None
