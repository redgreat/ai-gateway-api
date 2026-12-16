"""登录、刷新、UCS 元信息响应模型。"""

from __future__ import annotations

from typing import Any

from app.api.schemas.common import ApiModel


class StaffBrief(ApiModel):
    """登录返回的本地账号摘要。"""

    id: str
    zr_employee_no: str
    name: str
    status: str


class TokenPair(ApiModel):
    """刷新令牌结果。"""

    access_token: str
    refresh_token: str
    expires_in: int | None = None


class LoginResult(TokenPair):
    """登录结果。menus 为 UCS 菜单树原样透传（结构以 UCS 为准）。"""

    staff: StaffBrief
    menus: Any = None


class UcsMeta(ApiModel):
    """UCS 应用元信息。"""

    application_id: str
