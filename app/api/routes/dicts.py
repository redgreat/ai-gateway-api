"""字典管理路由。公开下拉源 /api/v1/admin/dict-items/enabled 供前端各表单使用。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import current_user, db_conn, require_widget
from app.api.schemas.common import Count, Items, Page
from app.api.schemas.dicts import DictItem, DictOption, DictType, DictTypeListItem
from app.services import dict_service

router = APIRouter()


class TypeCreate(BaseModel):
    type_code: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    type_name: str = Field(min_length=1, max_length=64)
    remark: str | None = Field(default=None, max_length=500)


class TypeUpdate(BaseModel):
    version: int
    type_name: str = Field(min_length=1, max_length=64)
    status: str = Field(pattern="^(ACTIVE|DISABLED)$")
    remark: str | None = Field(default=None, max_length=500)


class ItemCreate(BaseModel):
    item_value: str = Field(min_length=1, max_length=64)
    item_label: str = Field(min_length=1, max_length=64)
    sort: int = 0
    remark: str | None = Field(default=None, max_length=500)


class ItemUpdate(BaseModel):
    version: int
    item_label: str = Field(min_length=1, max_length=64)
    sort: int = 0
    status: str = Field(pattern="^(ACTIVE|DISABLED)$")
    remark: str | None = Field(default=None, max_length=500)


@router.get("/dict-types", response_model=Page[DictTypeListItem])
async def list_types(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:view")),
):
    rows = await dict_service.list_types(conn, page=page, size=size, keyword=keyword)
    return {"page": page, "size": size, "items": rows}


@router.get("/dict-types/count", response_model=Count)
async def count_types(
    keyword: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:view")),
):
    return {"total": await dict_service.count_types(conn, keyword=keyword)}


@router.post("/dict-types", status_code=201, response_model=DictType)
async def create_type(
    body: TypeCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:edit")),
):
    return await dict_service.create_type(
        conn, values=body.model_dump(), operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


@router.put("/dict-types/{type_code}", response_model=DictType)
async def update_type(
    type_code: str,
    body: TypeUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:edit")),
):
    values = body.model_dump(exclude={"version"})
    return await dict_service.update_type(
        conn,
        type_code,
        values=values,
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.get("/dict-types/{type_code}/items", response_model=Items[DictItem])
async def list_items(
    type_code: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:view")),
):
    return {"items": await dict_service.list_items(conn, type_code)}


@router.get("/dict-items/enabled", response_model=Items[DictOption])
async def list_enabled(
    type_code: str = Query(..., min_length=1),
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(current_user),
):
    """启用字典项（下拉数据源）。各页面表单公用，登录即可读——枚举值非敏感数据。"""
    return {"items": await dict_service.list_enabled_items(conn, type_code)}


@router.post("/dict-types/{type_code}/items", status_code=201, response_model=DictItem)
async def create_item(
    type_code: str,
    body: ItemCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:edit")),
):
    return await dict_service.create_item(
        conn,
        type_code,
        values=body.model_dump(),
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.put("/dict-items/{item_id}", response_model=DictItem)
async def update_item(
    item_id: str,
    body: ItemUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:edit")),
):
    values = body.model_dump(exclude={"version"})
    return await dict_service.update_item(
        conn,
        item_id,
        values=values,
        version=body.version,
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
    )


@router.delete("/dict-items/{item_id}", status_code=204)
async def delete_item(
    item_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:edit")),
):
    await dict_service.delete_item(
        conn, item_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )
