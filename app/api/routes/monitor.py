"""系统监控路由：/api/v1/admin/monitor/system——进程/主机/依赖单页快照。

无参数无查询，一次返回全部指标；页面端按秒轮询。只读，挂 `setting:view`。
"""

from __future__ import annotations

import os
import platform
import sys
import time
from typing import Any

import psutil
from fastapi import APIRouter, Depends, Request

from app.api.deps import get_state, require_widget
from app.api.schemas.monitor import MonitorSnapshot, StorageUsage
from app.config import Settings, get_settings
from app.repositories.settings_repo import find_by_key

router = APIRouter()

_PROCESS = psutil.Process(os.getpid())
# cpu_percent 首次调用总是 0，启动时预热一次让后续读数有意义
_PROCESS.cpu_percent()
psutil.cpu_percent()

# 监控页 5s 轮询，但存储统计涉及 pg_class 递归 + 近 7 天 count，做 30s 本地缓存。
# 按 DSN 分键，避免测试/多实例不同库串数据。
_STORAGE_CACHE_TTL = 30.0
_storage_cache: dict[str, Any] = {}


async def _ping_pg(state: Any) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        async with state.pool.connection() as conn:
            cur = await conn.execute("SELECT 1")
            await cur.fetchone()
        return {"ok": True, "latency_ms": round((time.perf_counter() - started) * 1000, 1)}
    except Exception as exc:  # noqa: BLE001 - 监控端点不因依赖故障 500
        return {"ok": False, "error": str(exc)[:120]}


async def _ping_redis(state: Any) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        await state.redis.ping()
        return {"ok": True, "latency_ms": round((time.perf_counter() - started) * 1000, 1)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:120]}


async def _snapshot_info(state: Any) -> dict[str, Any]:
    snap = getattr(state, "snapshot", None)
    if snap is None:
        return {"loaded": False}
    peers = getattr(state, "snapshot_peers", None)
    versions = await peers.report() if peers else None
    return {**snap.stats(), "active_versions": versions}


async def _storage_usage(state: Any, disk_free_bytes: int | None) -> StorageUsage:
    """存储资源统计：占用、近 7 天写入量与按容量预估可支撑天数（只读，失败降级）。"""
    try:
        async with state.pool.connection() as conn:
            # 容量上限：显式设置优先（适合托管库），否则退回应用主机磁盘剩余空间
            row = await find_by_key(conn, "storage.capacity_gb")
            raw_capacity = row["setting_value"] if row else 0
            try:
                capacity_gb = max(0.0, float(raw_capacity if raw_capacity is not None else 0))
            except (TypeError, ValueError):
                capacity_gb = 0.0
            if capacity_gb > 0:
                capacity_bytes: int | None = int(capacity_gb * 1024**3)
                capacity_source = "系统设置 storage.capacity_gb"
            else:
                capacity_bytes = disk_free_bytes
                capacity_source = "应用主机磁盘剩余空间"

            # 父表 + 所有分区/hypertable chunk 的实际占用与估算行数（reltuples 未 ANALYZE 时为 -1，归零）
            cur = await conn.execute(
                """
                WITH RECURSIVE rels AS (
                    SELECT c.oid, GREATEST(c.reltuples, 0)::bigint AS tuples
                    FROM pg_class c
                    WHERE c.oid = 'model_call_logs'::regclass
                    UNION ALL
                    SELECT c.oid, GREATEST(c.reltuples, 0)::bigint
                    FROM pg_class c
                    JOIN pg_inherits i ON i.inhrelid = c.oid
                    JOIN rels r ON r.oid = i.inhparent
                )
                SELECT COALESCE(sum(pg_total_relation_size(oid)), 0)::bigint AS bytes,
                       COALESCE(sum(tuples), 0)::bigint AS rows
                FROM rels
                """
            )
            table = await cur.fetchone()
            table_bytes = int(table["bytes"])
            table_rows = int(table["rows"])
            # 新建库/未 ANALYZE 时 reltuples 为 -1，小表直接精确计数（大表避免全表扫描）
            if table_rows == 0 and table_bytes < 1024**3:
                cur = await conn.execute("SELECT count(*)::bigint AS n FROM model_call_logs")
                table_rows = int((await cur.fetchone())["n"])

            cur = await conn.execute(
                """SELECT count(*)::bigint AS n FROM model_call_logs
                   WHERE created_at >= now() - make_interval(days => 7)"""
            )
            recent_rows = int((await cur.fetchone())["n"])

            cur = await conn.execute(
                """SELECT COALESCE(sum(file_bytes), 0)::bigint AS bytes,
                          COALESCE(sum(row_count), 0)::bigint AS rows
                   FROM call_log_archive_manifest"""
            )
            archived = await cur.fetchone()
    except Exception as exc:  # noqa: BLE001 - 监控端点不因统计失败 500
        return StorageUsage(available=False, error=str(exc)[:120])

    avg_row_bytes = table_bytes / table_rows if table_rows else 0.0
    daily_rows = recent_rows / 7
    daily_bytes = daily_rows * avg_row_bytes
    used_percent = (table_bytes / capacity_bytes * 100) if capacity_bytes else None
    # 剩余空间 / 日均写入字节：已占用部分不再重复计入可支撑时长
    remaining_bytes = (capacity_bytes - table_bytes) if capacity_bytes is not None else None
    estimated_days = (
        max(0.0, remaining_bytes / daily_bytes)
        if remaining_bytes is not None and remaining_bytes > 0 and daily_bytes > 0
        else (0.0 if remaining_bytes is not None and daily_bytes > 0 else None)
    )
    return StorageUsage(
        available=True,
        log_table_bytes=table_bytes,
        log_table_rows=table_rows,
        recent_days=7,
        recent_rows=recent_rows,
        daily_rows=round(daily_rows, 1),
        daily_bytes=round(daily_bytes, 1),
        avg_row_bytes=round(avg_row_bytes, 1),
        capacity_bytes=capacity_bytes,
        capacity_source=capacity_source,
        used_percent=round(used_percent, 1) if used_percent is not None else None,
        estimated_days=round(estimated_days, 1) if estimated_days is not None else None,
        archived_bytes=int(archived["bytes"]),
        archived_rows=int(archived["rows"]),
    )


async def _storage_usage_cached(state: Any, settings: Settings, disk_free_bytes: int | None) -> StorageUsage:
    key = settings.database.dsn
    cached = _storage_cache.get(key)
    now = time.monotonic()
    if cached and now - cached[0] < _STORAGE_CACHE_TTL:
        return cached[1]
    value = await _storage_usage(state, disk_free_bytes)
    _storage_cache[key] = (now, value)
    return value


@router.get("/system", dependencies=[Depends(require_widget("setting:view"))], response_model=MonitorSnapshot)
async def system_snapshot(request: Request) -> dict[str, Any]:
    state = get_state(request)
    settings = get_settings()

    mem = _PROCESS.memory_info()
    virt = psutil.virtual_memory()
    try:
        disk = psutil.disk_usage(os.getcwd())
        disk_info: dict[str, Any] = {
            "total_bytes": disk.total,
            "used_bytes": disk.used,
            "free_bytes": disk.free,
            "percent": disk.percent,
        }
    except OSError:
        disk_info = {}

    pg, redis = await _ping_pg(state), await _ping_redis(state)
    storage = await _storage_usage_cached(state, settings, disk_info.get("free_bytes"))
    now = time.time()

    return {
        "time_unix": round(now, 3),
        "process": {
            "pid": _PROCESS.pid,
            "cpu_percent": _PROCESS.cpu_percent(),
            "rss_bytes": mem.rss,
            "vms_bytes": mem.vms,
            "threads": _PROCESS.num_threads(),
            "uptime_seconds": round(now - _PROCESS.create_time(), 1),
            "python": platform.python_version(),
            "executable": sys.executable.split("\\")[-1].split("/")[-1],
        },
        "host": {
            "cpu_percent": psutil.cpu_percent(),
            "cpu_count_logical": psutil.cpu_count(logical=True),
            "cpu_count_physical": psutil.cpu_count(logical=False),
            "mem_total_bytes": virt.total,
            "mem_used_bytes": virt.used,
            "mem_percent": virt.percent,
            "boot_time_unix": psutil.boot_time(),
            "platform": f"{platform.system()} {platform.release()}",
            "disk": disk_info,
        },
        "dependencies": {
            "postgres": pg,
            "redis": redis,
        },
        "snapshot": await _snapshot_info(state),
        "runtime": {
            "role": os.environ.get("AIGW_ROLE", "api"),
            "log_level": settings.logging.level,
        },
        "storage": storage,
    }
