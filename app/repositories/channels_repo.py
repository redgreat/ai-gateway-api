"""channels + channel_models 数据访问。"""

from __future__ import annotations

from typing import Any

from lunz.db import jsonb, offset_limit, update_with_version
from lunz.db.pool import DictConnection

CHANNEL_COLS = (
    "id, name, protocol, base_url, secret_key_version, secret_fingerprint, admin_status, ever_activated, "
    "billing_mode, timeout_config, extra_headers, last_test_at, last_test_ok, last_test_error, "
    "balance_snapshot, balance_synced_at, version, remark, created_at, created_by_id, updated_at, updated_by_id"
)
# secret_ciphertext 只在写密钥 / 解密场景单独取，默认查询不返回
CHANNEL_COLS_WITH_SECRET = CHANNEL_COLS + ", secret_ciphertext"

MODEL_COLS = (
    "id, channel_id, upstream_model, modality, capabilities, context_window, is_enabled, "
    "version, created_at, created_by_id, updated_at, updated_by_id"
)


async def insert_channel(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO channels (
                name, protocol, base_url, secret_ciphertext, secret_key_version, secret_fingerprint,
                billing_mode, timeout_config, extra_headers, remark, created_by_id
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING {CHANNEL_COLS}""",
        (
            values["name"],
            values["protocol"],
            values["base_url"],
            values["secret_ciphertext"],
            values.get("secret_key_version", 1),
            values["secret_fingerprint"],
            values.get("billing_mode"),
            jsonb(values.get("timeout_config")),
            jsonb(values.get("extra_headers")),
            values.get("remark"),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_channel(conn: DictConnection, channel_id: str, *, with_secret: bool = False) -> dict[str, Any] | None:
    cols = CHANNEL_COLS_WITH_SECRET if with_secret else CHANNEL_COLS
    cur = await conn.execute(f"SELECT {cols} FROM channels WHERE id = %s AND deleted IS FALSE", (channel_id,))
    return await cur.fetchone()


def _list_where(keyword: str = "", admin_status: str = "") -> tuple[str, list[Any]]:
    where = "WHERE TRUE"
    params: list[Any] = []
    if keyword:
        where += " AND (name ILIKE %s OR base_url ILIKE %s)"
        like = f"%{keyword}%"
        params += [like, like]
    if admin_status:
        where += " AND admin_status = %s"
        params.append(admin_status)
    return where, params


async def list_channels(
    conn: DictConnection,
    *,
    offset: int,
    limit: int,
    keyword: str = "",
    admin_status: str = "",
) -> list[dict[str, Any]]:
    # DBFirst：列表走 v_channel_list 视图（已排除逻辑删除、附模型统计）。不带 count——总数走 count_channels 懒查
    where, params = _list_where(keyword, admin_status)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT * FROM v_channel_list {where} ORDER BY created_at DESC, id {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


async def count_channels(conn: DictConnection, *, keyword: str = "", admin_status: str = "") -> int:
    where, params = _list_where(keyword, admin_status)
    cur = await conn.execute(f"SELECT count(*) AS total FROM v_channel_list {where}", params)
    return int((await cur.fetchone())["total"])


async def update_channel(
    conn: DictConnection,
    channel_id: str,
    version: int,
    changes: dict[str, Any],
    operator_id: str,
) -> dict[str, Any] | None:
    """按白名单更新列；version 不符返回 None。"""
    allowed = {
        "name",
        "base_url",
        "billing_mode",
        "timeout_config",
        "extra_headers",
        "remark",
        "secret_ciphertext",
        "secret_key_version",
        "secret_fingerprint",
    }
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key not in allowed:
            continue
        sets.append(f"{key} = %s")
        params.append(value)
    if not sets:
        return await find_channel(conn, channel_id)
    sets.append("version = version + 1")
    sets.append("updated_by_id = %s")
    params.append(operator_id)
    params += [channel_id, version]
    return await update_with_version(
        conn,
        f"""UPDATE channels SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {CHANNEL_COLS}""",
        params,
    )


async def set_admin_status(
    conn: DictConnection,
    channel_id: str,
    from_statuses: tuple[str, ...],
    target: str,
    operator_id: str,
    *,
    ever_activated: bool | None = None,
) -> dict[str, Any] | None:
    """条件流转：只有当前状态在 from_statuses 才更新（并发安全）。不命中返回 None。"""
    ever = ", ever_activated = TRUE" if ever_activated else ""
    cur = await conn.execute(
        f"""UPDATE channels SET admin_status = %s, version = version + 1, updated_by_id = %s{ever}
            WHERE id = %s AND admin_status = ANY(%s) AND deleted IS FALSE
            RETURNING {CHANNEL_COLS}""",
        (target, operator_id, channel_id, list(from_statuses)),
    )
    return await cur.fetchone()


async def record_test_result(
    conn: DictConnection,
    channel_id: str,
    *,
    ok: bool,
    error: str | None,
) -> None:
    await conn.execute(
        "UPDATE channels SET last_test_at = now(), last_test_ok = %s, last_test_error = %s WHERE id = %s",
        (ok, error, channel_id),
    )


async def soft_delete_channel(conn: DictConnection, channel_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE channels SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE AND ever_activated IS FALSE AND admin_status = 'PENDING_VERIFY'""",
        (operator_id, channel_id),
    )
    return cur.rowcount > 0


async def list_aliases_losing_last_candidate(conn: DictConnection, channel_id: str) -> list[str]:
    """停用该渠道后将失去最后一个可用候选的「已发布」模型别名名称（按名排序）。

    口径与运行时一致：已发布别名按当前生效修订的候选链服务；候选可用 = 上游模型启用且未删、
    所属渠道为 ACTIVE 且未删。仅统计「当前有可用候选，且可用候选全部来自该渠道」的别名
    （本来就无可用候选的别名不是因本次停用而失去，不计入）。
    """
    cur = await conn.execute(
        """SELECT a.alias
           FROM model_aliases a
           JOIN model_alias_revisions rev ON rev.id = a.current_revision_id
           CROSS JOIN LATERAL jsonb_array_elements(rev.candidates) cand
           JOIN channel_models cm ON cm.id = (cand->>'channel_model_id') AND cm.deleted IS FALSE AND cm.is_enabled
           JOIN channels ch ON ch.id = cm.channel_id AND ch.deleted IS FALSE AND ch.admin_status = 'ACTIVE'
           WHERE a.deleted IS FALSE AND a.status = 'PUBLISHED'
           GROUP BY a.id, a.alias
           HAVING bool_or(ch.id = %s) AND NOT bool_or(ch.id <> %s)
           ORDER BY a.alias""",
        (channel_id, channel_id),
    )
    return [row["alias"] for row in await cur.fetchall()]


# ---- channel_models ----


async def insert_channel_model(conn: DictConnection, values: dict[str, Any]) -> dict[str, Any]:
    cur = await conn.execute(
        f"""INSERT INTO channel_models (channel_id, upstream_model, modality, capabilities, context_window, created_by_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING {MODEL_COLS}""",
        (
            values["channel_id"],
            values["upstream_model"],
            values["modality"],
            jsonb(values.get("capabilities") or {}),
            values.get("context_window"),
            values.get("created_by_id"),
        ),
    )
    return await cur.fetchone()


async def find_channel_model(conn: DictConnection, model_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(f"SELECT {MODEL_COLS} FROM channel_models WHERE id = %s AND deleted IS FALSE", (model_id,))
    return await cur.fetchone()


async def list_channel_models(conn: DictConnection, channel_id: str) -> list[dict[str, Any]]:
    cur = await conn.execute(
        "SELECT * FROM v_channel_model_list WHERE channel_id = %s ORDER BY upstream_model",
        (channel_id,),
    )
    return list(await cur.fetchall())


async def set_channel_model_enabled(
    conn: DictConnection, model_id: str, enabled: bool, version: int, operator_id: str
) -> dict[str, Any] | None:
    return await update_with_version(
        conn,
        f"""UPDATE channel_models SET is_enabled = %s, version = version + 1, updated_by_id = %s
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {MODEL_COLS}""",
        (enabled, operator_id, model_id, version),
    )


async def update_channel_model(
    conn: DictConnection, model_id: str, version: int, changes: dict[str, Any], operator_id: str
) -> dict[str, Any] | None:
    allowed = {"capabilities", "context_window", "is_enabled"}
    sets: list[str] = []
    params: list[Any] = []
    for key, value in changes.items():
        if key in allowed:
            sets.append(f"{key} = %s")
            params.append(value)
    if not sets:
        return await find_channel_model(conn, model_id)
    sets.append("version = version + 1")
    sets.append("updated_by_id = %s")
    params.append(operator_id)
    params += [model_id, version]
    return await update_with_version(
        conn,
        f"""UPDATE channel_models SET {", ".join(sets)}
            WHERE id = %s AND version = %s AND deleted IS FALSE
            RETURNING {MODEL_COLS}""",
        params,
    )


async def soft_delete_channel_model(conn: DictConnection, model_id: str, operator_id: str) -> bool:
    cur = await conn.execute(
        """UPDATE channel_models SET deleted = TRUE, deleted_at = now(), deleted_by_id = %s
           WHERE id = %s AND deleted IS FALSE""",
        (operator_id, model_id),
    )
    return cur.rowcount > 0
