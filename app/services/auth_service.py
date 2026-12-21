"""认证服务：UCS 登录 / 刷新 / 菜单代拉 + 首次登录建档 staff。"""

from __future__ import annotations

import json
import logging
from typing import Any

from lunz.core.errors import Forbidden, Unauthenticated, ValidationFailed
from lunz.ucs.client import UcsClient, UcsError
from lunz.ucs.jwt import extract_roles
from psycopg import AsyncConnection

from app.api.deps import WIDGETS_CACHE_TTL_SECONDS, role_mapping, widgets_cache_key
from app.config import get_settings
from app.domain.employee_no import is_valid_employee_no
from app.repositories import staff_repo

logger = logging.getLogger("aigw.auth")

# OAuth 错误码 → 用户可读文案（FAT 实测：客户端未开通 password 授权类型时
# 返回 unauthorized_client，错误密码为 invalid_grant）。
_LOGIN_ERROR_MESSAGES = {
    "invalid_grant": "账号或密码错误",
    "unauthorized_client": "登录服务配置异常，请联系管理员",
}


def _unverified_claims(access_token: str) -> dict:
    """登录刚换回的令牌只拆 payload，不验签。"""
    if not access_token or access_token.count(".") != 2:
        return {}
    try:
        import base64

        payload = access_token.split(".")[1]
        padded = payload + "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded))
        return claims if isinstance(claims, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _roles_from_token(access_token: str) -> list[str]:
    return extract_roles(_unverified_claims(access_token))


def _display_name_from_token(access_token: str) -> str:
    """从 UCS 签发的 JWT 载荷取姓名（name  claim，对齐 CRM /userinfo 口径）。

    令牌刚从身份服务器换回、同响应可信，这里只解码不验签；验签在后续请求鉴权链照常进行。
    """
    if not access_token or access_token.count(".") != 2:
        return ""
    try:
        import jwt as pyjwt

        claims = pyjwt.decode(access_token, options={"verify_signature": False})
    except Exception:  # noqa: BLE001 - 解码失败不阻断登录
        return ""
    value = claims.get("name")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def login_fail_message(exc: UcsError) -> str:
    """按 OAuth 错误码映射用户文案；未识别的码用上游描述，实在没有给兜底。"""
    mapped = _LOGIN_ERROR_MESSAGES.get(exc.error)
    if mapped:
        logger.info("UCS 登录失败 error=%s desc=%s", exc.error, exc.error_message)
        return mapped
    if exc.error_message:
        return exc.error_message
    logger.warning("UCS 登录失败未识别错误码 error=%s body=%s", exc.error, exc.body)
    return "登录失败，请稍后重试"


def validate_employee_no(username: str) -> str:
    username = (username or "").strip().upper()
    if not is_valid_employee_no(username):
        raise ValidationFailed(fields={"username": "工号格式应为 ZR + 8 位数字"})
    return username


async def login(
    conn: AsyncConnection,
    ucs: UcsClient,
    *,
    username: str,
    password: str,
    redis: Any = None,
    menus_authorization_fallback: str = "",
) -> dict[str, Any]:
    """密码登录：转发 UCS，成功后本地建档 / 更新 staff 与绑定。"""
    username = validate_employee_no(username)
    try:
        token_body = await ucs.password_login(username, password)
    except UcsError as exc:
        raise Unauthenticated(login_fail_message(exc)) from exc

    access_token = str(token_body.get("access_token") or "")
    display_name = (
        _display_name_from_token(access_token)
        or str(token_body.get("name") or token_body.get("user_name") or "")
        or username
    )

    # 角色门槛：UCS 角色映射后须命中 required_roles（空配置 = 不限制）
    ucs_roles = _roles_from_token(access_token)
    mapping = role_mapping(get_settings())
    if not mapping.has_required_role(ucs_roles):
        raise Forbidden("未分配本系统角色，无法登录管理台")

    # 建档 / 更新 staff（同事务）；UCS 姓名有变化时同步档案（首次建档可能是工号兜底）
    staff = await staff_repo.find_staff_by_employee_no(conn, username)
    if staff is not None and staff["status"] != "ACTIVE":
        raise Unauthenticated("账号已停用")
    if staff is None:
        staff = await staff_repo.insert_staff(conn, zr_employee_no=username, name=display_name)
    elif display_name != username and staff["name"] != display_name:
        await staff_repo.sync_staff_name(conn, str(staff["id"]), display_name)
        staff["name"] = display_name
    await staff_repo.touch_last_login(conn, str(staff["id"]))

    # UCS 用户 id 绑定（如果令牌返回里有）
    ucs_user_id = str(token_body.get("user_id") or token_body.get("userId") or "")
    if ucs_user_id:
        binding = await staff_repo.find_binding(conn, "UCS", ucs_user_id)
        if binding is None:
            await staff_repo.insert_binding(
                conn, staff_id=str(staff["id"]), provider="UCS", external_id=ucs_user_id, external_login=username
            )
        else:
            await staff_repo.touch_binding_sync(conn, str(binding["id"]), username)

    # 菜单 + widget 缓存（登录时拿到 access_token，代拉菜单）
    menus: Any = None
    widgets: list[str] = []
    menus_ok = False
    if access_token and ucs.menus_url:
        try:
            status, menus = await ucs.fetch_menus(f"Bearer {access_token}")
            if status == 200 and menus is not None:
                from lunz.ucs import authorised_widget_ids

                widgets = sorted(authorised_widget_ids(menus))
                menus_ok = True
                logger.info("UCS 菜单代拉成功 user=%s widgets=%d", username, len(widgets))
                if not widgets:
                    # 权限链排障关键证据：拉到了但提取为空——要么角色未授按钮，要么结构不符
                    logger.warning("UCS 菜单零 widget user=%s body=%s", username, str(menus)[:2000])
            else:
                logger.warning("UCS 菜单代拉非 200 user=%s status=%s body=%s", username, status, str(menus)[:300])
                menus = None
        except Exception as exc:  # noqa: BLE001 - 菜单失败不阻断登录
            logger.warning("UCS 菜单代拉异常 user=%s err=%s", username, exc)
            menus = None
    if redis is not None and menus_ok:
        # 拉取成功即覆写（含空集——权限被回收要及时生效）；拉取失败保留旧缓存
        try:
            await redis.set(widgets_cache_key(username), json.dumps(widgets), ex=WIDGETS_CACHE_TTL_SECONDS)
        except Exception:  # noqa: BLE001,S110 - 缓存失败不影响登录
            logger.debug("widget 缓存写入失败")

    return {
        "access_token": access_token,
        "refresh_token": token_body.get("refresh_token") or "",
        "expires_in": token_body.get("expires_in"),
        "staff": {
            "id": staff["id"],
            "zr_employee_no": staff["zr_employee_no"],
            "name": staff["name"],
            "status": staff["status"],
        },
        "menus": menus,
    }


async def refresh(ucs: UcsClient, *, refresh_token: str) -> dict[str, Any]:
    try:
        body = await ucs.refresh_token(refresh_token)
    except UcsError as exc:
        if exc.error in ("invalid_grant", "unauthorized_client"):
            raise Unauthenticated("登录已过期，请重新登录") from exc
        raise Unauthenticated(exc.error_message or "刷新失败") from exc
    return {
        "access_token": body.get("access_token") or "",
        "refresh_token": body.get("refresh_token") or refresh_token,
        "expires_in": body.get("expires_in"),
    }


async def menus(ucs: UcsClient, *, authorization: str) -> tuple[int, Any]:
    return await ucs.fetch_menus(authorization)
