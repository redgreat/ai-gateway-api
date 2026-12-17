"""alert_senders / alert_send_logs 数据访问。"""

from __future__ import annotations

from typing import Any

from lunz.db import offset_limit, update_with_version
from lunz.db.pool import DictConnection

SENDER_COLS = (
    "id, name, channel_type, target, is_enabled, remark, version, created_at, created_by_id, updated_at, updated_by_id"
)
LOG_COLS = "id, sender_id, sender_name, channel_type, alert_type, content, status, response, created_at"


# ---- 预警对象 ----


async def insert_sender(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO alert_senders (name, channel_type, target, is_enabled, remark, created_by_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING {SENDER_COLS}""",
        (
            values["name"],
            values.get("channel_type", "WECOM_GROUP"),
            values["target"],
            values.get("is_enabled", True),
            values.get("remark"),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_sender(conn: DictConnection, sender_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {SENDER_COLS} FROM alert_senders WHERE id = %s AND deleted IS FALSE", (sender_id,)
    )
    return await cur.fetchone()


async def list_senders(conn: DictConnection, *, offset: int, limit: int, keyword: str = "") -> list[dict[str, Any]]:
    where = "WHERE deleted IS FALSE"
    params: list[Any] = []
    if keyword:
        where += " AND name ILIKE %s"
        params.append(f"%{keyword}%")
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT {SENDER_COLS} FROM alert_senders {where} ORDER BY created_at DESC, id {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_senders(conn: DictConnection, *, keyword: str = "") -> int:
    where = "WHERE deleted IS FALSE"
    params: list[Any] = []
    if keyword:
        where += " AND name ILIKE %s"
        params.append(f"%{keyword}%")
    cur = await conn.execute(f"SELECT count(*) AS total FROM alert_senders {where}", params)
    return int((await cur.fetchone())["total"])


async def update_sender(
    conn: DictConnection, sender_id: str, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any] | None:
    allowed = {"name", "target", "is_enabled", "remark"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key in allowed:
            sets.append(f"{key} = %s")
            params.append(value)
    if not sets:
        return await find_sender(conn, sender_id)
    sets.append("version = version + 1")
    sets.append("updated_by_id = %s")
    params.append(operator_id)
    params += [sender_id, version]
    return await update_with_version(
        conn,
        f"""UPDATE alert_senders SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {SENDER_COLS}""",
        params,
    )


async def count_rules_by_sender(conn: DictConnection, sender_id: str) -> int:
    """引用检查：还有多少条未删除的预警规则绑定该对象（sender_ids JSONB 数组包含）。"""
    cur = await conn.execute(
        """SELECT count(*) AS total FROM alert_rules
           WHERE deleted IS FALSE AND sender_ids @> %s::jsonb""",
        (f'["{sender_id}"]',),
    )
    return int((await cur.fetchone())["total"])


async def soft_delete_sender(conn: DictConnection, sender_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE alert_senders SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE""",
        (operator_id, sender_id),
    )
    return cur.rowcount > 0


async def list_enabled_senders(conn: DictConnection) -> list[dict[str, Any]]:
    """预警任务用：全部启用中的对象。"""
    cur = await conn.execute(
        f"SELECT {SENDER_COLS} FROM alert_senders WHERE deleted IS FALSE AND is_enabled IS TRUE ORDER BY id"
    )
    return list(await cur.fetchall())


# ---- 预警日志 ----


async def insert_send_log(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO alert_send_logs (sender_id, sender_name, channel_type, alert_type, content, status, response)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING {LOG_COLS}""",
        (
            values.get("sender_id"),
            values["sender_name"],
            values["channel_type"],
            values["alert_type"],
            values["content"],
            values["status"],
            (values.get("response") or "")[:1000] or None,
        ),
    )
    return await cur.fetchone()


async def list_send_logs(
    conn: DictConnection, *, offset: int, limit: int, alert_type: str = "", status: str = ""
) -> list[dict[str, Any]]:
    where = "WHERE TRUE"
    params: list[Any] = []
    if alert_type:
        where += " AND alert_type = %s"
        params.append(alert_type)
    if status:
        where += " AND status = %s"
        params.append(status)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT {LOG_COLS} FROM alert_send_logs {where} ORDER BY created_at DESC, id {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_send_logs(conn: DictConnection, *, alert_type: str = "", status: str = "") -> int:
    where = "WHERE TRUE"
    params: list[Any] = []
    if alert_type:
        where += " AND alert_type = %s"
        params.append(alert_type)
    if status:
        where += " AND status = %s"
        params.append(status)
    cur = await conn.execute(f"SELECT count(*) AS total FROM alert_send_logs {where}", params)
    return int((await cur.fetchone())["total"])


# ---- 预警规则 ----

RULE_COLS = (
    "id, name, metric, scope, target, window_minutes, threshold, cooldown_minutes, sender_ids,"
    " is_enabled, remark, version, created_at, created_by_id, updated_at, updated_by_id"
)


async def insert_rule(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    import json

    cur = await conn.execute(
        f"""INSERT INTO alert_rules
            (name, metric, scope, target, window_minutes, threshold, cooldown_minutes, sender_ids, is_enabled, remark, created_by_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)
            RETURNING {RULE_COLS}""",
        (
            values["name"],
            values["metric"],
            values.get("scope", "GLOBAL"),
            values.get("target") or None,
            values.get("window_minutes", 10),
            values["threshold"],
            values.get("cooldown_minutes", 30),
            json.dumps(values["sender_ids"]),
            values.get("is_enabled", True),
            values.get("remark"),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_rule(conn: DictConnection, rule_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(f"SELECT {RULE_COLS} FROM alert_rules WHERE id = %s AND deleted IS FALSE", (rule_id,))
    return await cur.fetchone()


async def list_rules(conn: DictConnection, *, offset: int, limit: int, keyword: str = "") -> list[dict[str, Any]]:
    where = "WHERE deleted IS FALSE"
    params: list[Any] = []
    if keyword:
        where += " AND name ILIKE %s"
        params.append(f"%{keyword}%")
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT {RULE_COLS} FROM alert_rules {where} ORDER BY created_at DESC, id {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_rules(conn: DictConnection, *, keyword: str = "") -> int:
    where = "WHERE deleted IS FALSE"
    params: list[Any] = []
    if keyword:
        where += " AND name ILIKE %s"
        params.append(f"%{keyword}%")
    cur = await conn.execute(f"SELECT count(*) AS total FROM alert_rules {where}", params)
    return int((await cur.fetchone())["total"])


async def update_rule(
    conn: DictConnection, rule_id: str, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any] | None:
    import json

    allowed = {
        "name",
        "metric",
        "scope",
        "target",
        "window_minutes",
        "threshold",
        "cooldown_minutes",
        "sender_ids",
        "is_enabled",
        "remark",
    }
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key in allowed:
            if key == "sender_ids":
                sets.append("sender_ids = %s::jsonb")
                params.append(json.dumps(value))
            else:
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
        f"""UPDATE alert_rules SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {RULE_COLS}""",
        params,
    )


async def soft_delete_rule(conn: DictConnection, rule_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE alert_rules SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE""",
        (operator_id, rule_id),
    )
    return cur.rowcount > 0


async def list_enabled_rules(conn: DictConnection) -> list[dict[str, Any]]:
    """评估 worker 用：全部启用中的规则。"""
    cur = await conn.execute(
        f"SELECT {RULE_COLS} FROM alert_rules WHERE deleted IS FALSE AND is_enabled IS TRUE ORDER BY id"
    )
    return list(await cur.fetchall())
