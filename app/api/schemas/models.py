"""模型别名、候选路由、发布修订响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.api.schemas.common import ApiModel


class RevisionCandidate(ApiModel):
    """发布修订中的候选快照。"""

    channel_model_id: str
    channel_id: str
    upstream_model: str
    priority: int
    weight: int


class ModelAliasListItem(ApiModel):
    """模型别名列表行（v_model_alias_list）。"""

    id: str
    alias: str
    display_name: str | None = None
    modality: str
    status: str
    remark: str | None = None
    version: int
    current_revision_id: str | None = None
    published_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    route_count: int
    latest_revision_no: int | None = None
    price_policy_id: str | None = None
    price_policy_name: str | None = None


class ModelAlias(ApiModel):
    """模型别名详情。"""

    id: str
    alias: str
    display_name: str | None = None
    modality: str
    required_capabilities: dict[str, Any]
    status: str
    current_revision_id: str | None = None
    published_at: datetime | None = None
    price_policy_id: str | None = None
    version: int
    remark: str | None = None
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None


class AliasRevision(ApiModel):
    """别名发布修订。"""

    id: str
    alias_id: str
    revision_no: int
    candidates: list[RevisionCandidate]
    source_revision_id: str | None = None
    published_by_id: str | None = None
    published_at: datetime
    created_at: datetime


class ModelAliasPublished(ModelAlias):
    """发布/回滚结果：别名 + 本次修订。"""

    revision: AliasRevision


class AliasRouteListItem(ApiModel):
    """别名候选路由列表行（v_alias_route_list）。"""

    id: str
    alias_id: str
    channel_model_id: str
    priority: int
    weight: int
    is_enabled: bool
    version: int
    upstream_model: str | None = None
    modality: str | None = None
    channel_id: str | None = None
    channel_name: str | None = None
    channel_status: str | None = None


class AliasRoute(ApiModel):
    """别名候选路由。"""

    id: str
    alias_id: str
    channel_model_id: str
    priority: int
    weight: int
    is_enabled: bool
    version: int
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None
