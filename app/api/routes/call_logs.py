"""模型调用日志查询路由：keyset 分页。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection

from app.api.deps import db_conn, require_widget
from app.repositories import call_logs_repo

router = APIRouter()


@router.get("")
async def query_logs(
    size: int = Query(50, ge=1, le=200),
    cursor_created_at: datetime | None = None,
    cursor_id: int | None = None,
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
    rows = await call_logs_repo.query_logs(
        conn,
        limit=size + 1,
        cursor_created_at=cursor_created_at,
        cursor_id=cursor_id,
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
    has_more = len(rows) > size
    items = rows[:size]
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = {"cursor_created_at": last["created_at"].isoformat(), "cursor_id": last["id"]}
    return {"items": items, "has_more": has_more, "next_cursor": next_cursor}


@router.get("/{request_id}")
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
