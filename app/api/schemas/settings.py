"""系统设置响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.api.schemas.common import ApiModel


class Setting(ApiModel):
    """系统设置项。密文项 setting_value 只回显 __configured__ 或空串。"""

    id: str
    setting_key: str
    setting_value: Any
    value_type: str
    setting_name: str
    is_secret: bool
    remark: str | None = None
    version: int
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None
    configured: bool | None = None


class SettingList(ApiModel):
    """系统设置列表。"""

    total: int
    items: list[Setting]
