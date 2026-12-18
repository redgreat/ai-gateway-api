"""账号、当前用户、操作日志响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import IPvAnyAddress

from app.api.schemas.common import ApiModel


class StaffListItem(ApiModel):
    """账号列表行（v_staff_list）。"""

    id: str
    zr_employee_no: str
    name: str
    department: str | None = None
    status: str
    last_login_at: datetime | None = None
    version: int
    created_at: datetime
    ucs_login: str | None = None
    ucs_synced_at: datetime | None = None


class Staff(ApiModel):
    """账号详情。"""

    id: str
    zr_employee_no: str
    name: str
    department: str | None = None
    status: str
    last_login_at: datetime | None = None
    version: int
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None


class Me(ApiModel):
    """当前登录用户。"""

    staff_id: str
    username: str | None = None
    display_name: str | None = None
    roles: list[str]
    widgets: list[str]


class OperationLog(ApiModel):
    """后台操作日志。"""

    id: str
    staff_id: str
    action: str
    resource_type: str | None = None
    resource_id: str | None = None
    before_data: dict[str, Any] | None = None
    after_data: dict[str, Any] | None = None
    request_id: str | None = None
    client_ip: IPvAnyAddress | None = None
    created_at: datetime
