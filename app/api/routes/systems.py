"""系统对接路由。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import db_conn, require_widget
from app.api.schemas.common import Count, Items, Page
from app.api.schemas.systems import RequiredFields, System, SystemListItem, SystemModule, SystemUser
from app.domain.enums import AccessMode
from app.services import systems_service

router = APIRouter()


class SystemCreate(BaseModel):
    system_code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,31}$")
    name: str = Field(min_length=1, max_length=64)
    owner_staff_id: str | None = Field(default=None, min_length=12, max_length=12)
    access_mode: AccessMode = AccessMode.SDK_PYTHON
    min_sdk_version: str | None = None
    required_fields: RequiredFields = RequiredFields()
    remark: str | None = Field(default=None, max_length=500)


class SystemUpdate(BaseModel):
    version: int
    name: str | None = Field(default=None, max_length=64)
    owner_staff_id: str | None = None
    access_mode: AccessMode | None = None
    min_sdk_version: str | None = None
    required_fields: RequiredFields | None = None
    remark: str | None = Field(default=None, max_length=500)


class StatusBody(BaseModel):
    version: int


@router.get("", response_model=Page[SystemListItem])
async def list_systems(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:view")),
):
    rows = await systems_service.list_systems(conn, page=page, size=size, keyword=keyword)
    return {"page": page, "size": size, "items": rows}


@router.get("/count", response_model=Count)
async def count_systems(
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:view")),
):
    # 大表 count 昂贵，总数懒查：前端翻页交互或点总数按钮时才调
    return {"total": await systems_service.count_systems(conn, keyword=keyword)}


@router.post("", status_code=201, response_model=System)
async def create_system(
    body: SystemCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:edit")),
):
    values = body.model_dump()
    values["required_fields"] = dict(values["required_fields"])
    return await systems_service.create_system(
        conn, values=values, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


@router.get("/modules", response_model=Items[SystemModule])
async def list_modules(
    system_code: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:view")),
):
    return {"items": await systems_service.list_modules(conn, system_code)}


class ModuleNameUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=64)


@router.patch("/modules/{module_id}", response_model=SystemModule)
async def update_module_name(
    module_id: str,
    body: ModuleNameUpdate,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:edit")),
):
    return await systems_service.update_module_name(conn, module_id, (body.display_name or "").strip() or None)


@router.get("/users", response_model=Items[SystemUser])
async def list_users(
    system_code: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:view")),
):
    return {"items": await systems_service.list_users(conn, system_code)}


@router.get("/{system_id}", response_model=System)
async def get_system(
    system_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:view")),
):
    return await systems_service.get_system(conn, system_id)


@router.put("/{system_id}", response_model=System)
async def update_system(
    system_id: str,
    body: SystemUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:edit")),
):
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    if isinstance(changes.get("required_fields"), dict):
        changes["required_fields"] = dict(changes["required_fields"])
    return await systems_service.update_system(
        conn,
        system_id,
        version=body.version,
        changes=changes,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/{system_id}/enable", response_model=System)
async def enable_system(
    system_id: str,
    body: StatusBody,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:edit")),
):
    return await systems_service.set_status(
        conn,
        system_id,
        status="ACTIVE",
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/{system_id}/disable", response_model=System)
async def disable_system(
    system_id: str,
    body: StatusBody,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:edit")),
):
    return await systems_service.set_status(
        conn,
        system_id,
        status="DISABLED",
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.delete("/{system_id}", status_code=204)
async def delete_system(
    system_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("system:edit")),
):
    await systems_service.delete_system(
        conn, system_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )
