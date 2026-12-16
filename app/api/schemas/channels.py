"""渠道与上游模型响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.api.schemas.common import ApiModel


class TimeoutConfig(ApiModel):
    """渠道超时配置（毫秒）。"""

    connect_ms: int | None = None
    first_token_ms: int | None = None
    idle_ms: int | None = None


class ChannelListItem(ApiModel):
    """渠道列表行（v_channel_list）。"""

    id: str
    name: str
    protocol: str
    base_url: str
    admin_status: str
    ever_activated: bool
    billing_mode: str | None = None
    timeout_config: TimeoutConfig | None = None
    extra_headers: dict[str, str] | None = None
    remark: str | None = None
    version: int
    last_test_at: datetime | None = None
    last_test_ok: bool | None = None
    last_test_error: str | None = None
    balance_snapshot: float | None = None
    balance_synced_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    model_count: int
    enabled_model_count: int


class Channel(ApiModel):
    """渠道详情（不含密钥密文）。"""

    id: str
    name: str
    protocol: str
    base_url: str
    secret_key_version: int
    secret_fingerprint: str
    admin_status: str
    ever_activated: bool
    billing_mode: str | None = None
    timeout_config: TimeoutConfig | None = None
    extra_headers: dict[str, str] | None = None
    last_test_at: datetime | None = None
    last_test_ok: bool | None = None
    last_test_error: str | None = None
    balance_snapshot: float | None = None
    balance_synced_at: datetime | None = None
    version: int
    remark: str | None = None
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None


class ChannelDisabled(Channel):
    """停用渠道结果：附带仍被已发布别名引用的数量。"""

    active_alias_references: int


class ChannelTestResult(ApiModel):
    """测连结果。"""

    ok: bool
    latency_ms: int | None = None
    error: str | None = None
    tested_at: float


class ChannelModelListItem(ApiModel):
    """渠道下上游模型列表行（v_channel_model_list）。"""

    id: str
    channel_id: str
    upstream_model: str
    modality: str
    capabilities: dict[str, Any]
    context_window: int | None = None
    is_enabled: bool
    version: int
    created_at: datetime
    channel_name: str | None = None
    channel_status: str | None = None


class ChannelModel(ApiModel):
    """上游模型详情。"""

    id: str
    channel_id: str
    upstream_model: str
    modality: str
    capabilities: dict[str, Any]
    context_window: int | None = None
    is_enabled: bool
    version: int
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None
