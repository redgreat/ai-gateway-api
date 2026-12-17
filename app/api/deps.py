"""FastAPI 依赖：数据库连接、当前用户（UCS JWT + staff 解析 + widget 权限）。"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import Depends, Request
from fastapi.security.utils import get_authorization_scheme_param
from lunz.core.errors import Forbidden, Unauthenticated
from lunz.db.pool import DictConnection
from lunz.ucs import RoleMapping, authorised_widget_ids
from lunz.ucs.client import UcsClient
from lunz.ucs.fastapi import CurrentUser, UcsSecurity
from lunz.ucs.jwt import JwksCache, UcsIdentity, UcsTokenVerifier

from app.config import Settings, get_settings
from app.repositories import staff_repo

logger = logging.getLogger("aigw.auth")

# widget 缓存 TTL：对齐 PRD「约 30 秒」撤权生效窗口
WIDGETS_CACHE_TTL_SECONDS = 30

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


def role_mapping(settings: Settings | None = None) -> RoleMapping:
    """UCS 角色 → 本系统角色；required_roles 控制管理台登录门槛。"""
    cfg = settings or get_settings()
    # role_map 配置为 UCS 角色码 -> 本系统角色码；值非 str 的项忽略（兼容错误 YAML）
    mapping = {str(k): str(v) for k, v in (cfg.ucs.role_map or {}).items() if isinstance(v, str) and v}
    return RoleMapping(mapping=mapping, required=tuple(cfg.ucs.required_roles or ()))


# ---- UCS 认证链 ----


def build_ucs_security(settings: Settings, state: Any) -> Callable[[str], UcsSecurity]:
    """组装 UCS 安全链：JWKS 验签 + staff_id 解析 + widget 解析（Redis 短缓存）。"""
    jwks_cache = JwksCache(state.http_client, settings.ucs.jwks_url, cache_ttl=float(settings.ucs.jwks_cache_ttl))
    verifier = UcsTokenVerifier(jwks_cache, issuer=settings.ucs.issuer or "", leeway=30.0)

    async def staff_id_resolver(identity: UcsIdentity) -> str:
        login = identity.staff_no or identity.username
        if not login:
            return ""
        async with state.pool.connection() as conn:
            row = await staff_repo.find_staff_by_employee_no(conn, login)
            if row is None:
                return ""
            if row["status"] != "ACTIVE":
                raise Unauthenticated("账号已停用")
            return str(row["id"])

    async def widgets_resolver(identity: UcsIdentity, access_token: str) -> frozenset[str]:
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
        # 缓存 miss：用当前 access_token 代拉菜单（PRD：不因缓存空集误拒）
        if not access_token:
            return frozenset()
        try:
            ucs = UcsClient(
                state.http_client,
                token_endpoint=settings.ucs.token_url,
                menus_url=settings.ucs.menus_url,
                client_id=settings.ucs.client_id,
                client_secret=settings.ucs.client_secret,
                scopes=settings.ucs.scopes,
            )
            status, menus = await ucs.fetch_menus(f"Bearer {access_token}")
            if status != 200 or menus is None:
                logger.warning("widget 代拉非 200 user=%s status=%s", identity.username, status)
                return frozenset()
            widgets = frozenset(authorised_widget_ids(menus))
            try:
                await state.redis.set(cache_key, json.dumps(sorted(widgets)), ex=WIDGETS_CACHE_TTL_SECONDS)
            except Exception:  # noqa: BLE001,S110
                logger.debug("widget 缓存写入失败")
            return widgets
        except Exception as exc:  # noqa: BLE001
            logger.warning("widget 代拉异常 user=%s err=%s", identity.username, exc)
            return frozenset()

    def security_for_request(token: str) -> UcsSecurity:
        # 已锁定的 UCS 包只传 identity，新版还会传已验证的 token。
        async def resolve_widgets(identity: UcsIdentity, access_token: str = token) -> frozenset[str]:
            return await widgets_resolver(identity, access_token)

        return UcsSecurity(verifier, staff_id_resolver=staff_id_resolver, widgets_resolver=resolve_widgets)

    return security_for_request


async def get_security(request: Request) -> UcsSecurity:
    app_state = request.app.state
    factory = getattr(app_state, "ucs_security_factory", None)
    if factory is None:
        factory = build_ucs_security(get_settings(), get_state(request))
        app_state.ucs_security_factory = factory
    _, token = get_authorization_scheme_param(request.headers.get("authorization"))
    return factory(token)


def _enforce_console_access(user: CurrentUser, settings: Settings | None = None) -> CurrentUser:
    """staff 已解析后：校验 required_roles，并填入映射后的 system_roles。"""
    if not user.staff_id:
        raise Unauthenticated("账号未在本系统登记（首次登录后自动建档，请联系管理员启用）")
    mapping = role_mapping(settings)
    if not mapping.has_required_role(list(user.identity.roles)):
        raise Forbidden("未分配本系统角色，无法访问管理台")
    return CurrentUser(
        identity=user.identity,
        staff_id=user.staff_id,
        widgets=user.widgets,
        system_roles=tuple(mapping.map_roles(list(user.identity.roles))),
    )


async def current_user(request: Request, security: UcsSecurity = Depends(get_security)) -> CurrentUser:
    user = await security.current_user(request)
    return _enforce_console_access(user)


def require_widget(*codes: str):
    """widget 权限依赖。使用：user = Depends(require_widget("channel:edit"))"""

    async def dependency(request: Request, security: UcsSecurity = Depends(get_security)) -> CurrentUser:
        dep = security.require_widget(*codes)
        user = await dep(request)
        return _enforce_console_access(user)

    return dependency


def widgets_cache_key(username: str) -> str:
    """登录服务写入 / 鉴权读取共用的 widget 缓存键。"""
    return f"aigw:ucs:widgets:{username}"
