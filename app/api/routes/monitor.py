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
from app.api.schemas.monitor import MonitorSnapshot
from app.config import get_settings

router = APIRouter()

_PROCESS = psutil.Process(os.getpid())
# cpu_percent 首次调用总是 0，启动时预热一次让后续读数有意义
_PROCESS.cpu_percent()
psutil.cpu_percent()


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


def _snapshot_info(state: Any) -> dict[str, Any]:
    snap = getattr(state, "snapshot", None)
    if snap is None:
        return {"loaded": False}
    return dict(snap.stats())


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
            "percent": disk.percent,
        }
    except OSError:
        disk_info = {}

    pg, redis = await _ping_pg(state), await _ping_redis(state)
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
        "snapshot": _snapshot_info(state),
        "runtime": {
            "role": os.environ.get("AIGW_ROLE", "api"),
            "log_level": settings.logging.level,
        },
    }
