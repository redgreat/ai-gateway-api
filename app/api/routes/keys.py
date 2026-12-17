"""API Key 管理路由。"""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import db_conn, get_settings, require_widget
from app.api.schemas.common import Count, Page
from app.api.schemas.keys import ApiKey, ApiKeyCreated, ApiKeyListItem
from app.domain.enums import KeyType, OwnerType
from app.services import keys_service

router = APIRouter()


class KeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    key_type: KeyType = KeyType.MODEL
    owner_type: OwnerType = OwnerType.SYSTEM
    bound_staff_id: str | None = Field(default=None, min_length=12, max_length=12)
    expires_at: datetime | None = None
    rpm_override: int | None = Field(default=None, ge=1)
    tpm_override: int | None = Field(default=None, ge=1)
    allowed_ips: list[str] | None = Field(default=None, max_length=64)
    remark: str | None = Field(default=None, max_length=500)


class KeyUpdate(BaseModel):
    # key_type 不在其列：类型签发后不可改（U01 口径）
    version: int
    name: str | None = Field(default=None, max_length=64)
    expires_at: datetime | None = None
    rpm_override: int | None = Field(default=None, ge=1)
    tpm_override: int | None = Field(default=None, ge=1)
    allowed_ips: list[str] | None = Field(default=None, max_length=64)
    remark: str | None = Field(default=None, max_length=500)


class StatusBody(BaseModel):
    version: int


@router.get("", response_model=Page[ApiKeyListItem])
async def list_keys(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    key_type: str = "",
    status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("apikey:view")),
):
    rows = await keys_service.list_keys(conn, page=page, size=size, keyword=keyword, key_type=key_type, status=status)
    return {"page": page, "size": size, "items": rows}


@router.get("/count", response_model=Count)
async def count_keys(
    keyword: str = "",
    key_type: str = "",
    status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("apikey:view")),
):
    return {"total": await keys_service.count_keys(conn, keyword=keyword, key_type=key_type, status=status)}


@router.post("", status_code=201, response_model=ApiKeyCreated)
async def create_key(
    body: KeyCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("apikey:edit")),
):
    settings = get_settings()
    result = await keys_service.create_key(
        conn,
        values=body.model_dump(),
        pepper=settings.security.api_key_pepper,
        key_prefix=settings.security.key_prefix,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )
    # plaintext 只在创建响应出现一次
    return result


@router.get("/{key_id}/copy-config")
async def copy_config(
    key_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("apikey:view")),
):
    """复制配置片段：按 Key 类型/所属渲染 sys_settings 模板，Key 位置为占位符（明文仅签发时刻可见）。"""
    return await keys_service.render_copy_config(conn, key_id)


@router.get("/{key_id}", response_model=ApiKey)
async def get_key(
    key_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("apikey:view")),
):
    return await keys_service.get_key(conn, key_id)


@router.put("/{key_id}", response_model=ApiKey)
async def update_key(
    key_id: str,
    body: KeyUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("apikey:edit")),
):
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    return await keys_service.update_key(
        conn,
        key_id,
        version=body.version,
        changes=changes,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/{key_id}/enable", response_model=ApiKey)
async def enable_key(
    key_id: str,
    body: StatusBody,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("apikey:edit")),
):
    return await keys_service.set_status(
        conn,
        key_id,
        status="ACTIVE",
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/{key_id}/disable", response_model=ApiKey)
async def disable_key(
    key_id: str,
    body: StatusBody,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("apikey:edit")),
):
    return await keys_service.set_status(
        conn,
        key_id,
        status="DISABLED",
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.delete("/{key_id}", status_code=204)
async def delete_key(
    key_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("apikey:edit")),
):
    await keys_service.delete_key(
        conn, key_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )
