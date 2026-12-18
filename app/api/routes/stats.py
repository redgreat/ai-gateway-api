"""概览统计路由：需 dashboard:view 权限（全平台成本与调用汇总）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection

from app.api.deps import db_conn, require_widget
from app.api.schemas.stats import StatsCost, StatsOverview, StatsTrend
from app.repositories import stats_repo

router = APIRouter()

# 桶宽白名单：防止恶意小桶宽撑爆 generate_series
ALLOWED_BUCKET_SECS = (60, 300, 900, 3600)


@router.get("/overview", response_model=StatsOverview)
async def get_overview(
    hours: int = Query(24, ge=1, le=168),
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("dashboard:view")),
):
    return await stats_repo.overview(conn, hours)


@router.get("/trend", response_model=StatsTrend)
async def get_trend(
    hours: int = Query(1, ge=1, le=168),
    bucket_secs: int = Query(300),
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("dashboard:view")),
):
    if bucket_secs not in ALLOWED_BUCKET_SECS:
        bucket_secs = 300
    # 点数上限保护：超过则自动放大桶宽
    while hours * 3600 // bucket_secs > 500 and bucket_secs < 3600:
        bucket_secs = ALLOWED_BUCKET_SECS[ALLOWED_BUCKET_SECS.index(bucket_secs) + 1]
    items = await stats_repo.trend(conn, hours, bucket_secs)
    return {"hours": hours, "bucket_secs": bucket_secs, "items": items}


@router.get("/cost", response_model=StatsCost)
async def get_cost_by_dim(
    hours: int = Query(24, ge=1, le=2160),
    dim: str = Query("system", pattern="^(system|alias|user|key|module)$"),
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("dashboard:view")),
):
    """成本分维度聚合：费用对账/成本来源追踪（req7）。"""
    items = await stats_repo.cost_by_dim(conn, hours, dim)
    return {"hours": hours, "dim": dim, "items": items}
