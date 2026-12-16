"""价格策略路由：CRUD + 发布 / 停用 + 已发布选项。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import db_conn, require_widget
from app.api.schemas.common import Count, Items, Page
from app.api.schemas.pricing import PriceOption, PricePolicyDetail, PricePolicyListItem
from app.services import pricing_service

router = APIRouter()


class PolicyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    periods: list[dict[str, Any]]
    remark: str | None = Field(default=None, max_length=500)


class PolicyUpdate(BaseModel):
    version: int
    name: str | None = Field(default=None, min_length=1, max_length=64)
    periods: list[dict[str, Any]] | None = None
    remark: str | None = Field(default=None, max_length=500)


class VersionBody(BaseModel):
    version: int


@router.get("", response_model=Page[PricePolicyListItem])
async def list_policies(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("price:view")),
):
    rows = await pricing_service.list_policies(conn, page=page, size=size, keyword=keyword, status=status)
    return {"page": page, "size": size, "items": rows}


@router.get("/count", response_model=Count)
async def count_policies(
    keyword: str = "",
    status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("price:view")),
):
    return {"total": await pricing_service.count_policies(conn, keyword=keyword, status=status)}


@router.get("/options", response_model=Items[PriceOption])
async def published_options(
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("model:view")),
):
    """模型页下拉：已发布策略。"""
    return {"items": await pricing_service.list_published_options(conn)}


@router.post("", status_code=201, response_model=PricePolicyDetail)
async def create_policy(
    body: PolicyCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("price:edit")),
):
    return await pricing_service.create_policy(
        conn, values=body.model_dump(), operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


@router.get("/{policy_id}", response_model=PricePolicyDetail)
async def get_policy(
    policy_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("price:view")),
):
    return await pricing_service.get_policy(conn, policy_id)


@router.put("/{policy_id}", response_model=PricePolicyDetail)
async def update_policy(
    policy_id: str,
    body: PolicyUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("price:edit")),
):
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    return await pricing_service.update_policy(
        conn,
        policy_id,
        version=body.version,
        changes=changes,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/{policy_id}/publish", response_model=PricePolicyDetail)
async def publish_policy(
    policy_id: str,
    body: VersionBody,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("price:edit")),
):
    return await pricing_service.publish_policy(
        conn,
        policy_id,
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.post("/{policy_id}/disable", response_model=PricePolicyDetail)
async def disable_policy(
    policy_id: str,
    body: VersionBody,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("price:edit")),
):
    return await pricing_service.disable_policy(
        conn,
        policy_id,
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.delete("/{policy_id}", status_code=204)
async def delete_policy(
    policy_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("price:edit")),
):
    await pricing_service.delete_policy(
        conn, policy_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )
