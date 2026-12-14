"""状态机：渠道与模型别名的合法流转。非法流转抛 Conflict。"""

from __future__ import annotations

from lunz.core.errors import Conflict

from app.domain.enums import AliasStatus, ChannelAdminStatus

# 渠道：PENDING_VERIFY -(测连通过)-> ACTIVE <-> DISABLED；ever_activated 后不可回 PENDING
CHANNEL_TRANSITIONS: dict[ChannelAdminStatus, set[ChannelAdminStatus]] = {
    ChannelAdminStatus.PENDING_VERIFY: {ChannelAdminStatus.ACTIVE},
    ChannelAdminStatus.ACTIVE: {ChannelAdminStatus.DISABLED},
    ChannelAdminStatus.DISABLED: {ChannelAdminStatus.ACTIVE},
}

# 别名：DRAFT -(发布)-> PUBLISHED <-> DISABLED；PUBLISHED 可再发布（新修订）
ALIAS_TRANSITIONS: dict[AliasStatus, set[AliasStatus]] = {
    AliasStatus.DRAFT: {AliasStatus.PUBLISHED},
    AliasStatus.PUBLISHED: {AliasStatus.DISABLED},
    AliasStatus.DISABLED: {AliasStatus.PUBLISHED},
}


def check_channel_transition(current: str, target: str) -> None:
    allowed = CHANNEL_TRANSITIONS.get(ChannelAdminStatus(current), set())
    if ChannelAdminStatus(target) not in allowed:
        raise Conflict(f"渠道状态不允许从 {current} 变为 {target}")


def check_alias_transition(current: str, target: str) -> None:
    allowed = ALIAS_TRANSITIONS.get(AliasStatus(current), set())
    if AliasStatus(target) not in allowed:
        raise Conflict(f"模型别名状态不允许从 {current} 变为 {target}")


def channel_deletable(admin_status: str, ever_activated: bool) -> bool:
    """启用过的渠道不可删除（保留审计与日志关联）。"""
    return not ever_activated and admin_status == ChannelAdminStatus.PENDING_VERIFY
