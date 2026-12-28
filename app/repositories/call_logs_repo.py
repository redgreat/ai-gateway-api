"""model_call_logs 数据访问：批量写入（COPY）与 keyset 分页查询。"""

from __future__ import annotations

from typing import Any

from lunz.db import jsonb, offset_limit
from lunz.db.pool import DictConnection

LOG_COLS = (
    "id, created_at, request_id, finished_at, api_key_id, key_prefix, alias, alias_revision_no, "
    "channel_id, channel_model_id, upstream_model, attempts, endpoint, is_stream, system_code, module, "
    "user_login, user_name, source_missing, trace_id, is_retry, sdk_version, client_ip, attachments, ext, status, "
    "http_status, error_code, error_message, reject_layer, prompt_tokens, completion_tokens, cached_tokens, "
    "total_tokens, usage_source, latency_ms, ttft_ms, price_version_id, input_cost, output_cost, total_cost, cost_status"
)

LOG_DISPLAY_COLS = """
    (SELECT s.name FROM integrated_systems s WHERE s.system_code = log.system_code AND s.deleted IS FALSE) AS system_name,
    (SELECT m.display_name FROM system_modules m
     WHERE m.system_code = log.system_code AND m.module = log.module) AS module_name
"""

INSERT_SQL = """
INSERT INTO model_call_logs (
    created_at, request_id, finished_at, api_key_id, key_prefix, alias, alias_revision_no,
    channel_id, channel_model_id, upstream_model, attempts, endpoint, is_stream, system_code, module,
    user_login, user_name, source_missing, trace_id, is_retry, sdk_version, client_ip, attachments, ext, status,
    http_status, error_code, error_message, reject_layer, prompt_tokens, completion_tokens, cached_tokens,
    total_tokens, usage_source, latency_ms, ttft_ms, price_version_id, input_cost, output_cost, total_cost, cost_status
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


def log_to_params(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row["created_at"],
        row["request_id"],
        row.get("finished_at"),
        row.get("api_key_id"),
        row.get("key_prefix"),
        row.get("alias"),
        row.get("alias_revision_no"),
        row.get("channel_id"),
        row.get("channel_model_id"),
        row.get("upstream_model"),
        jsonb(row.get("attempts")),
        row["endpoint"],
        row["is_stream"],
        row.get("system_code"),
        row.get("module"),
        row.get("user_login"),
        row.get("user_name"),
        row.get("source_missing"),
        row.get("trace_id"),
        row.get("is_retry"),
        row.get("sdk_version"),
        row.get("client_ip"),
        jsonb(row.get("attachments")),
        jsonb(row.get("ext")),
        row["status"],
        row.get("http_status"),
        row.get("error_code"),
        row.get("error_message"),
        row.get("reject_layer"),
        row.get("prompt_tokens"),
        row.get("completion_tokens"),
        row.get("cached_tokens"),
        row.get("total_tokens"),
        row.get("usage_source"),
        row.get("latency_ms"),
        row.get("ttft_ms"),
        row.get("price_version_id"),
        row.get("input_cost"),
        row.get("output_cost"),
        row.get("total_cost"),
        row.get("cost_status"),
    )


async def unwritten_events(conn: DictConnection, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按结算编号加事务锁，再检查提交状态；客户端可复用 request_id。"""
    events = {row["ext"]["settlement_id"]: row for row in rows}
    await conn.execute(
        """SELECT pg_advisory_xact_lock(k) FROM (
               SELECT DISTINCT hashtextextended(id, 0) AS k FROM unnest(%s::text[]) AS ids(id) ORDER BY k
           ) locks""",
        (list(events),),
    )
    cur = await conn.execute(
        """SELECT ext->>'settlement_id' AS event_id FROM model_call_logs
           WHERE created_at BETWEEN %s AND %s AND request_id = ANY(%s)
             AND ext->>'settlement_id' = ANY(%s)""",
        (
            min(r["created_at"] for r in rows),
            max(r["created_at"] for r in rows),
            [r["request_id"] for r in rows],
            list(events),
        ),
    )
    for saved in await cur.fetchall():
        events.pop(saved["event_id"], None)
    return list(events.values())


async def insert_logs_batch(conn: DictConnection, rows: list[dict[str, Any]]) -> int:
    """批量写入调用日志。返回写入行数。"""
    if not rows:
        return 0
    async with conn.cursor() as cur:
        await cur.executemany(INSERT_SQL, [log_to_params(row) for row in rows])
    return len(rows)


def _logs_where(
    *,
    system_code: str = "",
    module: str = "",
    user_login: str = "",
    api_key_id: str = "",
    alias: str = "",
    status: str = "",
    request_id: str = "",
    trace_id: str = "",
    channel_id: str = "",
    cost_status: str = "",
    usage_source: str = "",
    time_from: Any = None,
    time_to: Any = None,
) -> tuple[str, list[Any]]:
    where = "WHERE TRUE"
    params: list[Any] = []
    for column, value in (
        ("system_code", system_code),
        ("module", module),
        ("user_login", user_login),
        ("api_key_id", api_key_id),
        ("alias", alias),
        ("status", status),
        ("request_id", request_id),
        ("trace_id", trace_id),
        ("channel_id", channel_id),
        ("cost_status", cost_status),
        ("usage_source", usage_source),
    ):
        if value:
            where += f" AND {column} = %s"
            params.append(value)
    if time_from is not None:
        where += " AND created_at >= %s"
        params.append(time_from)
    if time_to is not None:
        where += " AND created_at < %s"
        params.append(time_to)
    return where, params


async def query_logs(conn: DictConnection, *, offset: int = 0, limit: int = 50, **filters: Any) -> list[dict[str, Any]]:
    """offset 分页：按 (created_at, id) 倒序。大表不带 count——总数走 count_logs 懒查。"""
    where, params = _logs_where(**filters)
    page_sql, page_params = offset_limit(offset, limit)
    cur = await conn.execute(
        f"SELECT {LOG_COLS}, {LOG_DISPLAY_COLS} FROM model_call_logs log {where} ORDER BY created_at DESC, id DESC {page_sql}",
        [*params, *page_params],
    )
    return list(await cur.fetchall())


# 导出上限：防止一次拖垮 DB / 内存（U03 沿用当前筛选权限）
EXPORT_MAX_ROWS = 10_000

# 导出列：面向运营可读，不含 attempts/attachments 等大 JSON
EXPORT_COLS = (
    "created_at, request_id, system_code, module, user_login, alias, key_prefix, status, "
    "http_status, error_code, reject_layer, prompt_tokens, completion_tokens, total_tokens, "
    "usage_source, latency_ms, total_cost, cost_status, trace_id, client_ip"
)


async def export_logs(conn: DictConnection, *, limit: int = EXPORT_MAX_ROWS, **filters: Any) -> list[dict[str, Any]]:
    """按与列表相同的筛选导出（倒序，硬上限）。"""
    capped = max(1, min(int(limit), EXPORT_MAX_ROWS))
    where, params = _logs_where(**filters)
    cur = await conn.execute(
        f"SELECT {EXPORT_COLS} FROM model_call_logs {where} ORDER BY created_at DESC, id DESC LIMIT %s",
        [*params, capped],
    )
    return list(await cur.fetchall())


async def count_logs(conn: DictConnection, **filters: Any) -> int:
    where, params = _logs_where(**filters)
    cur = await conn.execute(f"SELECT count(*) AS total FROM model_call_logs {where}", params)
    return int((await cur.fetchone())["total"])


async def find_by_request_id(conn: DictConnection, request_id: str) -> dict[str, Any] | None:
    cur = await conn.execute(
        f"SELECT {LOG_COLS}, {LOG_DISPLAY_COLS} FROM model_call_logs log WHERE request_id = %s ORDER BY created_at DESC LIMIT 1",
        (request_id,),
    )
    return await cur.fetchone()


async def aggregate_module_stats(conn: DictConnection, since_minutes: int = 15) -> list[dict[str, Any]]:
    """worker 用：最近窗口内 (system_code, module) 去重，供 system_modules upsert。"""
    cur = await conn.execute(
        """SELECT DISTINCT system_code, module FROM model_call_logs
           WHERE created_at >= now() - make_interval(mins => %s)
             AND system_code IS NOT NULL AND module IS NOT NULL""",
        (since_minutes,),
    )
    return list(await cur.fetchall())


async def aggregate_user_stats(conn: DictConnection, since_minutes: int = 15) -> list[dict[str, Any]]:
    """worker 用：最近窗口内 (system_code, user_login, user_name) 去重，供 system_users upsert。

    user_name 取窗口内最新非空值（同一登录名可能多次上报）。
    """
    cur = await conn.execute(
        """SELECT DISTINCT ON (system_code, user_login) system_code, user_login, user_name
           FROM model_call_logs
           WHERE created_at >= now() - make_interval(mins => %s)
             AND system_code IS NOT NULL AND user_login IS NOT NULL
           ORDER BY system_code, user_login, created_at DESC""",
        (since_minutes,),
    )
    return list(await cur.fetchall())
