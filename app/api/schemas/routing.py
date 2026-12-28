"""路由策略（限额规则、关停、试算）响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.api.schemas.common import ApiModel


class RoutingRuleListItem(ApiModel):
    """限额规则列表行（v_routing_rule_list）。"""

    id: str
    layer: str
    target: dict[str, Any]
    target_key: str
    metric: str
    window_unit: str
    threshold: float
    action: str
    is_enabled: bool
    remark: str | None = None
    version: int
    created_at: datetime
    updated_at: datetime
    created_by_name: str | None = None


class RoutingRule(ApiModel):
    """限额规则详情。"""

    id: str
    layer: str
    target: dict[str, Any]
    target_key: str
    metric: str
    window_unit: str
    threshold: float
    action: str
    is_enabled: bool
    version: int
    remark: str | None = None
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None


class RoutingKillListItem(ApiModel):
    """关停列表行（v_routing_kill_list）。"""

    id: str
    layer: str
    target: dict[str, Any]
    target_key: str
    reason: str
    status: str
    expires_at: datetime | None = None
    lifted_at: datetime | None = None
    created_at: datetime
    created_by_name: str | None = None
    lifted_by_name: str | None = None


class RoutingKill(ApiModel):
    """关停详情。"""

    id: str
    layer: str
    target: dict[str, Any]
    target_key: str
    reason: str
    status: str
    expires_at: datetime | None = None
    lifted_at: datetime | None = None
    lifted_by_id: str | None = None
    created_at: datetime
    created_by_id: str | None = None


class TrialRule(ApiModel):
    """试算命中的单条规则。"""

    layer: str
    target_key: str
    threshold: float
    action: str
    usage: float
    is_default: bool


class TrialItem(ApiModel):
    """试算结果：同一 (metric, window_unit) 一组，effective 为强制规则中最严的一条。"""

    metric: str
    window_unit: str
    rules: list[TrialRule]
    effective: TrialRule | None = None
    blocked_by: list[TrialRule]


class TrialKill(ApiModel):
    layer: str
    target_key: str
    reason: str


class TrialDecision(ApiModel):
    items: list[TrialItem]
    kill: TrialKill | None


class RuleUsage(ApiModel):
    """批量规则当前用量：规则 id -> 用量。"""

    usage: dict[str, float]
