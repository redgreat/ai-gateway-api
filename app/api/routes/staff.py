"""账号管理路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel

from app.api.deps import db_conn, get_settings, get_state, require_widget
from app.api.schemas.common import Count, Page
from app.api.schemas.staff import Staff, StaffListItem
from app.services import staff_service

router = APIRouter()


class StatusBody(BaseModel):
    version: int


@router.get("", response_model=Page[StaffListItem])
async def list_staff(
    request: Request,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("staff:view")),
):
    state = get_state(request)
    rows = await staff_service.list_staff(
        conn,
        page=page,
        size=size,
        keyword=keyword,
        http_client=state.http_client,
        settings=get_settings(),
    )
    return {"page": page, "size": size, "items": rows}


@router.get("/count", response_model=Count)
async def count_staff(
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("staff:view")),
):
    # 大表 count 昂贵，总数懒查：前端翻页交互或点总数按钮时才调
    return {"total": await staff_service.count_staff(conn, keyword=keyword)}


@router.get("/{staff_id}", response_model=Staff)
async def get_staff(
    staff_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("staff:view")),
):
    state = get_state(request)
    return await staff_service.get_staff(
        conn,
        staff_id,
        http_client=state.http_client,
        settings=get_settings(),
    )


@router.post("/{staff_id}/enable", response_model=Staff)
async def enable_staff(
    staff_id: str,
    body: StatusBody,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("staff:edit")),
):
    return await staff_service.set_status(
        conn,
        staff_id,
        status="ACTIVE",
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/{staff_id}/disable", response_model=Staff)
async def disable_staff(
    staff_id: str,
    body: StatusBody,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("staff:edit")),
):
    return await staff_service.set_status(
        conn,
        staff_id,
        status="DISABLED",
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )
