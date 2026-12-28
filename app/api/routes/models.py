"""模型别名路由：CRUD + 候选线路 + 发布 / 停用 / 回滚。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import db_conn, require_widget
from app.api.schemas.common import Count, Items, Page
from app.api.schemas.models import (
    AliasRevision,
    AliasRoute,
    AliasRouteListItem,
    ModelAlias,
    ModelAliasListItem,
    ModelAliasPublished,
)
from app.domain.enums import Modality
from app.services import models_service

router = APIRouter()


class AliasCreate(BaseModel):
    alias: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")
    display_name: str | None = Field(default=None, max_length=128)
    modality: Modality = Modality.CHAT
    required_capabilities: dict[str, Any] | None = None
    price_policy_id: str | None = Field(default=None, min_length=12, max_length=12)
    remark: str | None = Field(default=None, max_length=500)


class AliasUpdate(BaseModel):
    version: int
    display_name: str | None = None
    required_capabilities: dict[str, Any] | None = None
    price_policy_id: str | None = Field(default=None, min_length=12, max_length=12)
    remark: str | None = Field(default=None, max_length=500)


class RouteCreate(BaseModel):
    channel_model_id: str = Field(min_length=12, max_length=12)
    priority: int = Field(default=0, ge=0, le=1000)
    weight: int = Field(default=100, ge=1, le=1000)


class RouteUpdate(BaseModel):
    version: int
    priority: int | None = Field(default=None, ge=0, le=1000)
    weight: int | None = Field(default=None, ge=1, le=1000)
    is_enabled: bool | None = None


class AliasVersion(BaseModel):
    version: int


class RollbackBody(BaseModel):
    version: int | None = None
    source_revision_id: str = Field(min_length=12, max_length=12)


@router.get("", response_model=Page[ModelAliasListItem])
async def list_aliases(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:view")),
):
    rows = await models_service.list_aliases(conn, page=page, size=size, keyword=keyword, status=status)
    return {"page": page, "size": size, "items": rows}


@router.get("/count", response_model=Count)
async def count_aliases(
    keyword: str = "",
    status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:view")),
):
    return {"total": await models_service.count_aliases(conn, keyword=keyword, status=status)}


@router.post("", status_code=201, response_model=ModelAlias)
async def create_alias(
    body: AliasCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:edit")),
):
    return await models_service.create_alias(
        conn, values=body.model_dump(), operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


@router.get("/{alias_id}", response_model=ModelAlias)
async def get_alias(
    alias_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:view")),
):
    return await models_service.get_alias(conn, alias_id)


@router.put("/{alias_id}", response_model=ModelAlias)
async def update_alias(
    alias_id: str,
    body: AliasUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:edit")),
):
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    return await models_service.update_alias(
        conn,
        alias_id,
        version=body.version,
        changes=changes,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.delete("/{alias_id}", status_code=204)
async def delete_alias(
    alias_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:edit")),
):
    await models_service.delete_alias(
        conn, alias_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


# ---- 候选线路 ----


@router.get("/{alias_id}/routes", response_model=Items[AliasRouteListItem])
async def list_routes(
    alias_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:view")),
):
    return {"items": await models_service.list_routes(conn, alias_id)}


@router.post("/{alias_id}/routes", status_code=201, response_model=AliasRoute)
async def add_route(
    alias_id: str,
    body: RouteCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:edit")),
):
    return await models_service.add_route(
        conn,
        alias_id,
        values=body.model_dump(),
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.put("/routes/{route_id}", response_model=AliasRoute)
async def update_route(
    route_id: str,
    body: RouteUpdate,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:edit")),
):
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    return await models_service.update_route(
        conn, route_id, version=body.version, changes=changes, operator_id=user.staff_id
    )


@router.delete("/routes/{route_id}", status_code=204)
async def delete_route(
    route_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:edit")),
):
    await models_service.delete_route(conn, route_id, operator_id=user.staff_id)


# ---- 发布 / 停用 / 回滚 / 修订 ----


@router.post("/{alias_id}/publish", response_model=ModelAliasPublished)
async def publish_alias(
    alias_id: str,
    request: Request,
    body: AliasVersion | None = None,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:publish")),
):
    return await models_service.publish_alias(
        conn,
        alias_id,
        version=body.version if body else None,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/{alias_id}/disable", response_model=ModelAlias)
async def disable_alias(
    alias_id: str,
    request: Request,
    body: AliasVersion | None = None,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:publish")),
):
    return await models_service.disable_alias(
        conn,
        alias_id,
        version=body.version if body else None,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/{alias_id}/rollback", response_model=ModelAliasPublished)
async def rollback_alias(
    alias_id: str,
    body: RollbackBody,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:publish")),
):
    return await models_service.publish_alias(
        conn,
        alias_id,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
        source_revision_id=body.source_revision_id,
        version=body.version,
    )


@router.get("/{alias_id}/revisions", response_model=Items[AliasRevision])
async def list_revisions(
    alias_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:view")),
):
    return {"items": await models_service.list_revisions(conn, alias_id)}
