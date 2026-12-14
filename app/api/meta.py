"""健康检查与就绪检查。/ready 失败即 503，不降级。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request):
    """就绪检查：PG / Redis / 快照 / 迁移。任何一项失败返回 503。"""
    state = getattr(request.app.state, "aigw", None)
    checks: dict[str, str] = {}
    ok = True

    if state is None:
        return JSONResponse(status_code=503, content={"status": "starting"})

    # PG
    try:
        async with state.pool.connection() as conn:
            await conn.execute("SELECT 1")
        checks["postgres"] = "ok"
    except Exception:  # noqa: BLE001
        checks["postgres"] = "fail"
        ok = False

    # Redis
    try:
        await state.redis.ping()
        checks["redis"] = "ok"
    except Exception:  # noqa: BLE001
        checks["redis"] = "fail"
        ok = False

    # 快照
    if state.snapshot.loaded.is_set():
        checks["snapshot"] = "ok"
    else:
        checks["snapshot"] = "fail"
        ok = False

    checks["migration"] = state.migration_head or (
        "auto_migrate off" if not state.settings.database.auto_migrate else "unknown"
    )

    payload = {"status": "ready" if ok else "not_ready", "checks": checks, "version": "0.1.0"}
    return JSONResponse(status_code=200 if ok else 503, content=payload)
