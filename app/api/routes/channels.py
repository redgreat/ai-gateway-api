"""渠道管理路由。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import db_conn, get_settings, get_state, require_widget
from app.api.schemas.channels import (
    Channel,
    ChannelDisabled,
    ChannelListItem,
    ChannelModel,
    ChannelModelListItem,
    ChannelTestResult,
    TimeoutConfig,
)
from app.api.schemas.common import Count, Items, Page
from app.domain.enums import Modality, Protocol
from app.services import channels_service

router = APIRouter()


class ChannelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    protocol: Protocol = Protocol.OPENAI_COMPATIBLE
    base_url: str = Field(min_length=8, max_length=512)
    secret: str = Field(min_length=1)
    billing_mode: str | None = None
    timeout_config: TimeoutConfig | None = None
    extra_headers: dict[str, str] | None = None
    remark: str | None = Field(default=None, max_length=500)


class ChannelUpdate(BaseModel):
    version: int
    name: str | None = Field(default=None, max_length=64)
    base_url: str | None = None
    secret: str | None = None
    billing_mode: str | None = None
    timeout_config: TimeoutConfig | None = None
    extra_headers: dict[str, str] | None = None
    remark: str | None = Field(default=None, max_length=500)


class ChannelModelCreate(BaseModel):
    upstream_model: str = Field(min_length=1, max_length=128)
    modality: Modality = Modality.CHAT
    capabilities: dict[str, Any] | None = None
    context_window: int | None = None


class ChannelModelUpdate(BaseModel):
    version: int
    capabilities: dict[str, Any] | None = None
    context_window: int | None = None
    is_enabled: bool | None = None


class VersionBody(BaseModel):
    version: int


def _master_key(request: Request) -> bytes:
    from app.crypto import decode_master_key

    return decode_master_key(get_settings().security.channel_secret_key)


def _validate_base_url(url: str) -> None:
    from lunz.core.errors import ValidationFailed

    if not url.startswith("https://") and not url.startswith("http://"):
        raise ValidationFailed(fields={"base_url": "必须是 http(s) 地址；生产环境要求 https"})


@router.get("", response_model=Page[ChannelListItem])
async def list_channels(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    admin_status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:view")),
):
    rows = await channels_service.list_channels(conn, page=page, size=size, keyword=keyword, admin_status=admin_status)
    return {"page": page, "size": size, "items": rows}


@router.get("/count", response_model=Count)
async def count_channels(
    keyword: str = "",
    admin_status: str = "",
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:view")),
):
    return {"total": await channels_service.count_channels(conn, keyword=keyword, admin_status=admin_status)}


@router.post("", status_code=201, response_model=Channel)
async def create_channel(
    body: ChannelCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:edit")),
):
    _validate_base_url(body.base_url)
    values = body.model_dump()
    if values.get("timeout_config"):
        values["timeout_config"] = {k: v for k, v in values["timeout_config"].items() if v is not None}
    row = await channels_service.create_channel(
        conn,
        values=values,
        master_key=_master_key(request),
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
        client_ip=(request.client.host if request.client and request.client.host.count(".") == 3 else None),
    )
    return row


@router.get("/{channel_id}", response_model=Channel)
async def get_channel(
    channel_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:view")),
):
    return await channels_service.get_channel(conn, channel_id)


@router.put("/{channel_id}", response_model=Channel)
async def update_channel(
    channel_id: str,
    body: ChannelUpdate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:edit")),
):
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    if changes.get("base_url"):
        _validate_base_url(str(changes["base_url"]))
    if isinstance(changes.get("timeout_config"), dict):
        changes["timeout_config"] = {k: v for k, v in changes["timeout_config"].items() if v is not None}
    return await channels_service.update_channel(
        conn,
        channel_id,
        version=body.version,
        changes=changes,
        master_key=_master_key(request),
        operator_id=user.staff_id,
        request_id=request.headers.get("x-request-id", ""),
        client_ip=(request.client.host if request.client and request.client.host.count(".") == 3 else None),
    )


@router.post("/{channel_id}/test", response_model=ChannelTestResult)
async def test_channel(
    channel_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:edit")),
):
    state = get_state(request)
    return await channels_service.test_channel(
        conn,
        channel_id,
        master_key=_master_key(request),
        http_client=state.http_client,
        operator_id=user.staff_id,
    )


@router.post("/{channel_id}/activate", response_model=Channel)
async def activate_channel(
    channel_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:edit")),
):
    return await channels_service.activate_channel(
        conn, channel_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


@router.post("/{channel_id}/disable", response_model=ChannelDisabled)
async def disable_channel(
    channel_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:edit")),
):
    return await channels_service.disable_channel(
        conn, channel_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


@router.delete("/{channel_id}", status_code=204)
async def delete_channel(
    channel_id: str,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:edit")),
):
    await channels_service.delete_channel(
        conn, channel_id, operator_id=user.staff_id, request_id=request.headers.get("x-request-id", "")
    )


# ---- 渠道模型 ----


@router.get("/{channel_id}/models", response_model=Items[ChannelModelListItem])
async def list_channel_models(
    channel_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:view")),
):
    return {"items": await channels_service.list_channel_models(conn, channel_id)}


@router.post("/{channel_id}/models", status_code=201, response_model=ChannelModel)
async def add_channel_model(
    channel_id: str,
    body: ChannelModelCreate,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:edit")),
):
    return await channels_service.add_channel_model(
        conn, channel_id, values=body.model_dump(), operator_id=user.staff_id
    )


@router.put("/channel-models/{model_id}", response_model=ChannelModel)
async def update_channel_model(
    model_id: str,
    body: ChannelModelUpdate,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:edit")),
):
    changes = body.model_dump(exclude={"version"}, exclude_unset=True)
    return await channels_service.update_channel_model(
        conn, model_id, version=body.version, changes=changes, operator_id=user.staff_id
    )


@router.delete("/channel-models/{model_id}", status_code=204)
async def delete_channel_model(
    model_id: str,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("channel:edit")),
):
    await channels_service.delete_channel_model(conn, model_id, operator_id=user.staff_id)
