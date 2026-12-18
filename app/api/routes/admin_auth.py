"""管理台会话：/api/v1/admin/me（当前用户 + widget 权限）+ 操作日志查询。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection

from app.api.deps import current_user, db_conn
from app.api.schemas.common import Count, Page
from app.api.schemas.staff import Me, OperationLog
from app.services import admin_logs_service

router = APIRouter()


@router.get("/me", response_model=Me)
async def me(user: CurrentUser = Depends(current_user)):
    # 优先返回映射后的本系统角色；未配置 role_map 时回落 UCS 原始角色
    roles = list(user.system_roles) if user.system_roles else list(user.identity.roles)
    return {
        "staff_id": user.staff_id,
        "username": user.identity.username,
        "display_name": user.identity.display_name,
        "roles": roles,
        "widgets": sorted(user.widgets),
    }


@router.get("/operation-logs", response_model=Page[OperationLog])
async def operation_logs(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    resource_type: str = "",
    resource_id: str = "",
    staff_id: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(current_user),
):
    rows = await admin_logs_service.list_operation_logs(
        conn, page=page, size=size, resource_type=resource_type, resource_id=resource_id, staff_id=staff_id
    )
    return {"page": page, "size": size, "items": rows}


@router.get("/operation-logs/count", response_model=Count)
async def count_operation_logs(
    resource_type: str = "",
    resource_id: str = "",
    staff_id: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(current_user),
):
    return {
        "total": await admin_logs_service.count_operation_logs(
            conn, resource_type=resource_type, resource_id=resource_id, staff_id=staff_id
        )
    }
