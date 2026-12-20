"""调用日志冷数据归档：按时间段打包上传 OSS → 从 hypertable 删除 → 查询命中时恢复。

冷热两级（无温数据）：
- 热： hypertable 最近 N 天，正常查询 / 导出；
- 冷： 更早数据按 M 天一段导出 CSV.gz 存入 OSS，库内删除；清单表 call_log_archive_manifest
  记录每段的对象键、行数、字节数与状态（ARCHIVED / RESTORED）。

查询侧按时间范围命中 ARCHIVED 段时自动恢复（DELETE 同段 + COPY 回灌），恢复后打 RESTORED；
worker 每日扫描 RESTORED 且超过保留时长的段，再次删除并回冷。全流程幂等：
- 归档前按 (segment_start, segment_end) 唯一约束判重；
- 恢复前先删同段，避免重复 COPY 产生双份。

失败降级：OSS 未启用 / 上传失败时不删库内数据（保留热数据，等待下次重试）；
恢复失败不阻断原查询，只记日志，用户看到的是"该时间段暂未恢复"的空结果。
"""

from __future__ import annotations

import gzip
import io
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from lunz.db.pool import DictConnection

from app.repositories.call_logs_repo import LOG_COLS
from app.repositories.settings_repo import find_by_key

logger = logging.getLogger("aigw.archive")

# 归档用全部业务列（不含 id：GENERATED ALWAYS，由 COPY 回灌时重新生成）
ARCHIVE_COLS = ", ".join(col for col in LOG_COLS.split(", ") if col != "id")
MANIFEST_COLS = (
    "id, segment_start, segment_end, oss_key, row_count, file_bytes, state, "
    "archived_at, restored_at, restore_count, archive_count"
)
COPY_IN_SQL = f"COPY model_call_logs ({ARCHIVE_COLS}) FROM STDIN WITH (FORMAT csv, HEADER true)"

MAX_ARCHIVE_SEGMENTS_PER_RUN = 50
MAX_RESTORE_SEGMENTS_PER_QUERY = 10

_DEFAULTS: dict[str, Any] = {
    "archive.enabled": False,
    "archive.cold_after_days": 90,
    "archive.segment_days": 7,
    "archive.auto_restore": True,
    "archive.restore_ttl_hours": 24,
}


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)


def _as_int(value: Any, default: int, *, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(number, high))


async def read_archive_settings(conn: DictConnection) -> dict[str, Any]:
    """worker 侧读最新设置（批量任务，非调用热路径）。"""
    result: dict[str, Any] = dict(_DEFAULTS)
    for key in _DEFAULTS:
        row = await find_by_key(conn, key)
        if row is not None:
            result[key] = row["setting_value"]
    return {
        "enabled": _as_bool(result["archive.enabled"]),
        "cold_after_days": _as_int(result["archive.cold_after_days"], 90, low=1, high=3650),
        "segment_days": _as_int(result["archive.segment_days"], 7, low=1, high=90),
        "auto_restore": _as_bool(result["archive.auto_restore"]),
        "restore_ttl_hours": _as_int(result["archive.restore_ttl_hours"], 24, low=1, high=8760),
    }


def _segments(oldest: datetime, cutoff: datetime, segment_days: int) -> list[tuple[datetime, datetime]]:
    """按 UTC 自然日对齐切段，返回完全早于 cutoff 的 [start, end) 列表。"""
    start = oldest.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    limit = cutoff.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    segments: list[tuple[datetime, datetime]] = []
    while start < limit and len(segments) < MAX_ARCHIVE_SEGMENTS_PER_RUN:
        end = start + timedelta(days=segment_days)
        if end > limit:
            break
        segments.append((start, end))
        start = end
    return segments


def _object_key(key_prefix: str, start: datetime, end: datetime) -> str:
    stamp = f"{start:%Y%m%dT%H%M%SZ}_{end:%Y%m%dT%H%M%SZ}"
    return f"{key_prefix}call-log-archives/{start:%Y%m%d}/{stamp}.csv.gz"


async def _archive_one(
    conn: DictConnection,
    storage: Any,
    key_prefix: str,
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    cur = await conn.execute(
        "SELECT count(*)::bigint AS n FROM model_call_logs WHERE created_at >= %s AND created_at < %s",
        (start, end),
    )
    row_count = int((await cur.fetchone())["n"])
    if row_count == 0:
        return {"segment_start": start.isoformat(), "skipped": "empty"}

    # 流式 COPY → gzip，避免一次性把整段装进内存
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as gz:
        async with conn.cursor() as export_cur, export_cur.copy(
            f"""COPY (SELECT {ARCHIVE_COLS} FROM model_call_logs
                    WHERE created_at >= %s AND created_at < %s ORDER BY created_at)
                    TO STDOUT WITH (FORMAT csv, HEADER true)""",
            (start, end),
        ) as copy:
            while True:
                chunk = await copy.read()
                if not chunk:
                    break
                gz.write(bytes(chunk))
    payload = buffer.getvalue()
    key = _object_key(key_prefix, start, end)
    await storage.put(key=key, data=payload, content_type="application/gzip")

    async with conn.transaction():
        cur = await conn.execute(
            """INSERT INTO call_log_archive_manifest
               (segment_start, segment_end, oss_key, row_count, file_bytes)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (segment_start, segment_end) DO NOTHING
               RETURNING id""",
            (start, end, key, row_count, len(payload)),
        )
        inserted = await cur.fetchone()
        if inserted is None:
            return {"segment_start": start.isoformat(), "skipped": "already_archived"}
        deleted = await conn.execute(
            "DELETE FROM model_call_logs WHERE created_at >= %s AND created_at < %s", (start, end)
        )
        deleted_rows = deleted.rowcount or 0
    return {
        "segment_start": start.isoformat(),
        "segment_end": end.isoformat(),
        "rows": row_count,
        "deleted": deleted_rows,
        "bytes": len(payload),
        "oss_key": key,
    }


async def archive_cold_segments(
    conn: DictConnection, storage: Any, *, key_prefix: str, cfg: dict[str, Any] | None = None
) -> dict[str, Any]:
    """把冷数据分时间段归档到 OSS；返回本轮统计。storage=None 时跳过（OSS 未启用）。"""
    cfg = cfg or await read_archive_settings(conn)
    result: dict[str, Any] = {
        "enabled": cfg["enabled"],
        "storage_ready": storage is not None,
        "segments": [],
        "errors": [],
    }
    if not cfg["enabled"] or storage is None:
        return result

    cur = await conn.execute("SELECT min(created_at) AS oldest FROM model_call_logs")
    oldest = (await cur.fetchone())["oldest"]
    if oldest is None:
        return result

    now = datetime.now(UTC)
    cutoff = now - timedelta(days=cfg["cold_after_days"])
    for start, end in _segments(oldest, cutoff, cfg["segment_days"]):
        cur = await conn.execute(
            """SELECT 1 FROM call_log_archive_manifest
               WHERE segment_start = %s AND segment_end = %s""",
            (start, end),
        )
        if await cur.fetchone() is not None:
            continue
        try:
            archived = await _archive_one(conn, storage, key_prefix, start, end)
            if archived.get("skipped") != "empty":
                result["segments"].append(archived)
        except Exception as exc:  # noqa: BLE001 - 单段失败不影响其他段
            logger.warning("归档时间段 %s ~ %s 失败：%s", start, end, exc)
            result["errors"].append({"segment_start": start.isoformat(), "error": str(exc)[:200]})
    return result


async def restore_segment(
    conn: DictConnection, storage: Any, manifest: dict[str, Any]
) -> dict[str, Any]:
    """把单个归档段恢复回 hypertable。先删同段再 COPY，保证重复恢复幂等。"""
    start, end = manifest["segment_start"], manifest["segment_end"]
    data = await storage.get(key=manifest["oss_key"])
    csv_bytes = gzip.decompress(data)
    async with conn.transaction():
        await conn.execute(
            "DELETE FROM model_call_logs WHERE created_at >= %s AND created_at < %s", (start, end)
        )
        async with conn.cursor() as cur, cur.copy(COPY_IN_SQL) as copy:
            await copy.write(csv_bytes)
        await conn.execute(
            """UPDATE call_log_archive_manifest
               SET state = 'RESTORED', restored_at = now(), restore_count = restore_count + 1
               WHERE id = %s""",
            (manifest["id"],),
        )
    return {
        "segment_start": start.isoformat() if isinstance(start, datetime) else str(start),
        "segment_end": end.isoformat() if isinstance(end, datetime) else str(end),
        "rows": manifest["row_count"],
    }


async def ensure_restored_for_window(
    conn: DictConnection,
    storage: Any,
    *,
    time_from: datetime | None,
    time_to: datetime | None,
    enabled: bool,
    auto_restore: bool,
) -> list[dict[str, Any]]:
    """查询前调用：命中时间范围的 ARCHIVED 段自动恢复。无时间范围时不恢复（避免全量拉回）。"""
    if storage is None or not enabled or not auto_restore:
        return []
    if time_from is None and time_to is None:
        return []
    clauses = ["state = 'ARCHIVED'"]
    params: list[Any] = []
    if time_from is not None:
        clauses.append("segment_end > %s")
        params.append(time_from)
    if time_to is not None:
        clauses.append("segment_start < %s")
        params.append(time_to)
    cur = await conn.execute(
        f"""SELECT {MANIFEST_COLS} FROM call_log_archive_manifest
            WHERE {' AND '.join(clauses)} ORDER BY segment_start LIMIT %s""",
        [*params, MAX_RESTORE_SEGMENTS_PER_QUERY],
    )
    restored: list[dict[str, Any]] = []
    for manifest in await cur.fetchall():
        try:
            restored.append(await restore_segment(conn, storage, manifest))
        except Exception as exc:  # noqa: BLE001 - 恢复失败不阻断查询
            logger.warning("恢复归档段 %s 失败：%s", manifest["oss_key"], exc)
    return restored


async def rearchive_expired_restores(conn: DictConnection, *, restore_ttl_hours: int) -> dict[str, Any]:
    """把恢复后超过保留时长的段重新归档回冷（仅删库内数据，OSS 对象已有）。"""
    cur = await conn.execute(
        f"""SELECT {MANIFEST_COLS} FROM call_log_archive_manifest
            WHERE state = 'RESTORED'
              AND restored_at < now() - make_interval(hours => %s)
            ORDER BY restored_at LIMIT %s""",
        (restore_ttl_hours, MAX_ARCHIVE_SEGMENTS_PER_RUN),
    )
    result: dict[str, Any] = {"rearchived": [], "errors": []}
    for manifest in await cur.fetchall():
        start, end = manifest["segment_start"], manifest["segment_end"]
        try:
            async with conn.transaction():
                deleted = await conn.execute(
                    "DELETE FROM model_call_logs WHERE created_at >= %s AND created_at < %s", (start, end)
                )
                await conn.execute(
                    """UPDATE call_log_archive_manifest
                       SET state = 'ARCHIVED', restored_at = NULL, archive_count = archive_count + 1
                       WHERE id = %s""",
                    (manifest["id"],),
                )
            result["rearchived"].append(
                {"segment_start": start.isoformat(), "deleted": deleted.rowcount or 0}
            )
        except Exception as exc:  # noqa: BLE001 - 单段失败不影响其他段
            logger.warning("重新归档段 %s ~ %s 失败：%s", start, end, exc)
            result["errors"].append({"segment_start": str(start), "error": str(exc)[:200]})
    return result


async def list_archives(conn: DictConnection, *, offset: int = 0, limit: int = 50) -> list[dict[str, Any]]:
    cur = await conn.execute(
        f"""SELECT {MANIFEST_COLS} FROM call_log_archive_manifest
            ORDER BY segment_start DESC LIMIT %s OFFSET %s""",
        (limit, offset),
    )
    return list(await cur.fetchall())


async def count_archives(conn: DictConnection) -> int:
    cur = await conn.execute("SELECT count(*) AS total FROM call_log_archive_manifest")
    return int((await cur.fetchone())["total"])
