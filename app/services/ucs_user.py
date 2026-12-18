"""用户中心用户详情：部门（departmentName）等资料拉取。

接口与 CRM `fetchStaffProfile` 同款：GET {base}/v1/user/users/{ucs_user_id}。
应用令牌（client_credentials）即可调用（fat 实测）；拉取失败返回 None，不阻断业务。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger("aigw.ucs_user")


def users_api_base(menus_url: str) -> str:
    """从 menus_url 截出 UCS API 根（含 /api），截不到返回空串。"""
    marker = "/api/"
    at = menus_url.find(marker)
    return menus_url[: at + len(marker) - 1] if at >= 0 else ""


async def fetch_user_detail(
    client: httpx.AsyncClient, *, base: str, ucs_user_id: str, authorization: str
) -> dict[str, Any] | None:
    """拉取用户中心用户详情；非 200 / 异常一律返回 None。"""
    if not base or not ucs_user_id or not authorization:
        return None
    try:
        resp = await client.get(
            f"{base}/v1/user/users/{ucs_user_id}",
            headers={"Authorization": authorization, "accept": "application/json"},
            timeout=10.0,
        )
        if resp.status_code != 200:
            logger.warning("用户中心用户详情非 200 status=%s", resp.status_code)
            return None
        data = resp.json()
        # 兼容 {data: {...}} 包裹
        if isinstance(data, dict) and isinstance(data.get("data"), dict):
            data = data["data"]
        return data if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001 - 拉取失败不阻断登录/列表
        logger.warning("用户中心用户详情拉取失败 err=%s", exc)
        return None
