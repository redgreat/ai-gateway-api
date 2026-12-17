"""API Key 响应模型（永不含哈希）。"""

from __future__ import annotations

from datetime import datetime

from app.api.schemas.common import ApiModel


class ApiKeyListItem(ApiModel):
    """API Key 列表行（v_api_key_list）。"""

    id: str
    name: str
    key_type: str
    owner_type: str
    key_prefix: str
    status: str
    expires_at: datetime | None = None
    rpm_override: int | None = None
    tpm_override: int | None = None
    allowed_ips: list[str] = []
    last_used_at: datetime | None = None
    remark: str | None = None
    version: int
    created_at: datetime
    bound_system_id: str | None = None
    bound_staff_id: str | None = None
    bound_system_code: str | None = None
    bound_system_name: str | None = None
    bound_staff_name: str | None = None


class ApiKey(ApiModel):
    """API Key 详情。"""

    id: str
    name: str
    key_type: str
    owner_type: str
    bound_system_id: str | None = None
    bound_staff_id: str | None = None
    key_prefix: str
    status: str
    expires_at: datetime | None = None
    rpm_override: int | None = None
    tpm_override: int | None = None
    allowed_ips: list[str] = []
    last_used_at: datetime | None = None
    version: int
    remark: str | None = None
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None


class ApiKeyCreated(ApiKey):
    """创建结果：明文只在此响应出现一次。"""

    plaintext: str
