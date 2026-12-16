"""模型调用日志查询路由：offset 分页 + 总数懒查。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection

from app.api.deps import db_conn, require_widget
from app.api.schemas.call_logs import CallLog
from app.api.schemas.common import Count, Page
from app.repositories import call_logs_repo

router = APIRouter()


def _log_filters(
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
    time_from: datetime | None = None,
    time_to: datetime | None = None,
) -> dict[str, Any]:
    return {
        "system_code": system_code,
        "module": module,
        "user_login": user_login,
        "api_key_id": api_key_id,
        "alias": alias,
        "status": status,
        "request_id": request_id,
        "trace_id": trace_id,
        "channel_id": channel_id,
        "cost_status": cost_status,
        "usage_source": usage_source,
        "time_from": time_from,
        "time_to": time_to,
    }


@router.get("", response_model=Page[CallLog])
async def query_logs(
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=1, le=200),
    system_code: str = "",
    module: str = "",
    user_login: str = "",
    api_key_id: str = "",
    alias: str = "",
    status: str = "",
    request_id: str = "",
    trace_id: str = "",
    channel_id: str = "",
    cost_status: str = Query("", pattern="^(PRICED|NO_POLICY|NO_USAGE|PENDING_REVIEW)?$"),
    usage_source: str = Query("", pattern="^(UPSTREAM|ESTIMATED|MISSING)?$"),
    time_from: datetime | None = None,
    time_to: datetime | None = None,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    # offset 分页，与其他列表页统一。大表不带 count——总数走 /count 懒查
    filters = _log_filters(
        system_code=system_code,
        module=module,
        user_login=user_login,
        api_key_id=api_key_id,
        alias=alias,
        status=status,
        request_id=request_id,
        trace_id=trace_id,
        channel_id=channel_id,
        cost_status=cost_status,
        usage_source=usage_source,
        time_from=time_from,
        time_to=time_to,
    )
    rows = await call_logs_repo.query_logs(conn, offset=(page - 1) * size, limit=size, **filters)
    return {"page": page, "size": size, "items": rows}


@router.get("/count", response_model=Count)
async def count_logs(
    system_code: str = "",
    module: str = "",
    user_login: str = "",
    api_key_id: str = "",
    alias: str = "",
    status: str = "",
    request_id: str = "",
    trace_id: str = "",
    channel_id: str = "",
    cost_status: str = Query("", pattern="^(PRICED|NO_POLICY|NO_USAGE|PENDING_REVIEW)?$"),
    usage_source: str = Query("", pattern="^(UPSTREAM|ESTIMATED|MISSING)?$"),
    time_from: datetime | None = None,
    time_to: datetime | None = None,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    # 日志大表 count 昂贵，懒查：前端翻页交互或点总数按钮时才调
    filters = _log_filters(
        system_code=system_code,
        module=module,
        user_login=user_login,
        api_key_id=api_key_id,
        alias=alias,
        status=status,
        request_id=request_id,
        trace_id=trace_id,
        channel_id=channel_id,
        cost_status=cost_status,
        usage_source=usage_source,
        time_from=time_from,
        time_to=time_to,
    )
    return {"total": await call_logs_repo.count_logs(conn, **filters)}


@router.get("/{request_id}", response_model=CallLog)
async def get_log_by_request_id(
    request_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("log:view")),
):
    row = await call_logs_repo.find_by_request_id(conn, request_id)
    if row is None:
        from lunz.core.errors import NotFound

        raise NotFound(f"调用日志 {request_id} 不存在")
    return row
