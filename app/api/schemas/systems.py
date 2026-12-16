"""系统对接响应模型。"""

from __future__ import annotations

from datetime import datetime

from app.api.schemas.common import ApiModel


class RequiredFields(ApiModel):
    """来源字段必填配置。"""

    module: bool = True
    user: bool = True


class SystemListItem(ApiModel):
    """对接系统列表行（v_system_list）。"""

    id: str
    system_code: str
    name: str
    access_mode: str
    min_sdk_version: str | None = None
    required_fields: RequiredFields
    status: str
    remark: str | None = None
    version: int
    created_at: datetime
    updated_at: datetime
    owner_name: str | None = None
    module_count: int
    registered_module_count: int
    unregistered_module_count: int
    key_count: int


class System(ApiModel):
    """对接系统详情。"""

    id: str
    system_code: str
    name: str
    owner_staff_id: str | None = None
    access_mode: str
    min_sdk_version: str | None = None
    required_fields: RequiredFields
    status: str
    version: int
    remark: str | None = None
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None


class SystemModule(ApiModel):
    """系统模块（由调用日志自动发现）。"""

    id: str
    system_code: str
    module: str
    first_seen_at: datetime
    last_seen_at: datetime
    is_registered: bool
    created_at: datetime
