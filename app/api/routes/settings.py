"""系统设置路由：sys_settings 运行期业务参数维护。

配置分层纪律：
- config.yml：部署硬性配置（数据库/Redis/UCS/密钥/OSS），改动需重启；
- sys_settings：运行期可热调业务参数，本接口维护，快照 30s 内热生效；
- 两者键禁止重叠。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from lunz.ucs.fastapi import CurrentUser
from psycopg import AsyncConnection
from pydantic import BaseModel, Field

from app.api.deps import db_conn, require_widget
from app.api.schemas.settings import Setting, SettingList
from app.crypto import decode_master_key
from app.services import settings_service

router = APIRouter()


class SettingPut(BaseModel):
    value: str = Field(max_length=4000)


class SettingCreate(BaseModel):
    setting_key: str = Field(pattern=r"^[a-z][a-z0-9_.]{1,63}$")
    value: str = Field(default="", max_length=4000)
    value_type: str = Field(pattern="^(string|number|boolean|json)$")
    setting_name: str = Field(min_length=1, max_length=128)
    is_secret: bool = False
    remark: str | None = Field(default=None, max_length=500)


def _master_key(request: Request) -> bytes:
    return decode_master_key(request.app.state.aigw.settings.security.channel_secret_key)


@router.get("", response_model=SettingList)
async def list_settings(
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:view")),
):
    items = await settings_service.list_settings(conn)
    return {"total": len(items), "items": items}


@router.post("", status_code=201, response_model=Setting)
async def create_setting(
    body: SettingCreate,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:edit")),
):
    row = await settings_service.create_setting(
        conn,
        setting_key=body.setting_key,
        raw_value=body.value,
        value_type=body.value_type,
        setting_name=body.setting_name,
        is_secret=body.is_secret,
        remark=body.remark,
        operator_id=user.staff_id,
        master_key=_master_key(request),
        request_id=request.headers.get("x-request-id", ""),
    )
    return row


@router.put("/{setting_key}", response_model=Setting)
async def put_setting(
    setting_key: str,
    body: SettingPut,
    request: Request,
    conn: AsyncConnection = Depends(db_conn),
    user: CurrentUser = Depends(require_widget("setting:edit")),
):
    row = await settings_service.put_setting(
        conn,
        setting_key=setting_key,
        raw_value=body.value,
        operator_id=user.staff_id,
        master_key=_master_key(request),
        request_id=request.headers.get("x-request-id", ""),
    )
    return row
