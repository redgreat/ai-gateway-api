"""FastAPI 依赖：数据库连接、当前用户（UCS JWT + staff 解析 + widget 权限）。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import Depends, Request
from lunz.core.errors import Unauthenticated
from lunz.db.pool import DictConnection
from lunz.ucs.fastapi import CurrentUser, UcsSecurity
from lunz.ucs.jwt import JwksCache, UcsIdentity, UcsTokenVerifier

from app.config import Settings, get_settings
from app.repositories import staff_repo

# ---- 基础 ----


def get_state(request: Request) -> Any:
    return request.app.state.aigw


async def db_conn(request: Request) -> AsyncIterator[DictConnection]:
    """请求级连接：路由 / 服务内所有 SQL 走同一连接，由服务层控制事务。"""
    state = get_state(request)
    async with state.pool.connection() as conn:
        yield conn


def settings_dep() -> Settings:
    return get_settings()


# ---- UCS 认证链 ----

_security_cache: UcsSecurity | None = None


def build_ucs_security(settings: Settings, state: Any) -> UcsSecurity:
    """组装 UCS 安全链：JWKS 验签 + staff_id 解析 + widget 解析（Redis 缓存 5 分钟）。"""
    jwks_client = httpx.AsyncClient(timeout=10.0)
    jwks_cache = JwksCache(jwks_client, settings.ucs.jwks_url, cache_ttl=float(settings.ucs.jwks_cache_ttl))
    verifier = UcsTokenVerifier(jwks_cache, issuer=settings.ucs.issuer or "", leeway=30.0)

    async def staff_id_resolver(identity: UcsIdentity) -> str:
        login = identity.staff_no or identity.username
        if not login:
            return ""
        async with state.pool.connection() as conn:
            row = await staff_repo.find_staff_by_employee_no(conn, login)
            return str(row["id"]) if row else ""

    async def widgets_resolver(identity: UcsIdentity) -> frozenset[str]:
        # 令牌里带 authorities/widgets 直接用
        claims = identity.claims or {}
        for key in ("widgets", "authorities"):
            raw = claims.get(key)
            if isinstance(raw, list) and raw:
                return frozenset(str(item) for item in raw)
        if not settings.ucs.menus_url or not identity.username:
            return frozenset()
        cache_key = widgets_cache_key(identity.username)
        try:
            cached = await state.redis.get(cache_key)
        except Exception:  # noqa: BLE001 - 缓存不可用不阻断
            cached = None
        if cached:
            try:
                return frozenset(json.loads(cached))
            except ValueError:
                pass
        return frozenset()

    return UcsSecurity(verifier, staff_id_resolver=staff_id_resolver, widgets_resolver=widgets_resolver)


def _extract_widget_codes(menu_tree: Any) -> set[str]:
    """从 UCS 菜单 JSON 提取已授权 widget id。

    对齐 CRM `WidgetAuthorisation` 契约：递归 children/Children 与 data/Data 包裹层，
    widgets/Widgets 数组里只收 `authorised` 为 true 的项，标识字段是 id/Id。
    """
    out: set[str] = set()

    def _first(obj: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            if key in obj:
                return obj[key]
        return None

    def _collect(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                _collect(item)
            return
        if not isinstance(node, dict):
            return
        widgets = _first(node, "widgets", "Widgets")
        if isinstance(widgets, list):
            for item in widgets:
                if not isinstance(item, dict):
                    continue
                if _first(item, "authorised", "Authorised") is not True:
                    continue
                wid = _first(item, "id", "Id")
                if isinstance(wid, str) and wid:
                    out.add(wid)
        _collect(_first(node, "children", "Children"))
        data = _first(node, "data", "Data")
        if data is not node:
            _collect(data)

    _collect(menu_tree)
    return out


async def get_security(request: Request) -> UcsSecurity:
    global _security_cache
    if _security_cache is None:
        state = get_state(request)
        _security_cache = build_ucs_security(get_settings(), state)
    return _security_cache


async def current_user(request: Request, security: UcsSecurity = Depends(get_security)) -> CurrentUser:
    user = await security.current_user(request)
    if not user.staff_id:
        raise Unauthenticated("账号未在本系统登记（首次登录后自动建档，请联系管理员启用）")
    return user


def require_widget(*codes: str):
    """widget 权限依赖。使用：user = Depends(require_widget("channel:edit"))"""

    async def dependency(request: Request, security: UcsSecurity = Depends(get_security)) -> CurrentUser:
        dep = security.require_widget(*codes)
        user = await dep(request)
        if not user.staff_id:
            raise Unauthenticated("账号未在本系统登记")
        return user

    return dependency


def widgets_cache_key(username: str) -> str:
    """登录服务写入 / 鉴权读取共用的 widget 缓存键。"""
    return f"aigw:ucs:widgets:{username}"


def reset_security_cache() -> None:
    global _security_cache
    _security_cache = None
