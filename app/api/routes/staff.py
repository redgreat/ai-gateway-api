"""账号管理路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel

from app.api.deps import db_conn, require_widget
from app.services import staff_service

router = APIRouter()


class StatusBody(BaseModel):
    version: int


@router.get("")
async def list_staff(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("staff:view")),
):
    rows, total = await staff_service.list_staff(conn, page=page, size=size, keyword=keyword)
    return {"total": total, "page": page, "size": size, "items": rows}


@router.get("/{staff_id}")
async def get_staff(
    staff_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("staff:view")),
):
    return await staff_service.get_staff(conn, staff_id)


@router.post("/{staff_id}/enable")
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


@router.post("/{staff_id}/disable")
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
