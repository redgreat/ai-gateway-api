"""UCS 代理路由：角色/用户/组织接口代发（对齐 CRM UcsProxyController 设计）。

用户中心角色管理接口在 uc-users-api 上，按用户令牌鉴权——本路由把当前登录令牌原样带过去，
上游状态码与响应体原样返回。路径白名单限制在角色/用户/组织命名空间，拒绝穿越。

读操作（GET 与分页查询 POST）要 `staff:view`；写操作要 `staff:edit`。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from lunz.core.errors import Unauthenticated, ValidationFailed

from app.api.deps import get_security, get_state, require_widget
from app.api.schemas.auth import UcsMeta
from app.config import get_settings

logger = logging.getLogger("aigw.ucsproxy")

router = APIRouter()

# 允许转发的路径前缀（rest 形式，不带 /api/ 前缀）；对齐 CRM 白名单
_ALLOWED_PREFIXES = ("v1/user/roles", "v1/user/users", "v1/organization/")
# 这些 POST 是分页查询（UCS 用 POST 传 filter），按只读对待
_READONLY_POST_MARKERS = ("/paging", "/paging/count")


def _ucs_api_base(menus_url: str) -> str:
    """从 menus_url 截出 UCS API 根（含 /api），截不到返回空串。"""
    marker = "/api/"
    at = menus_url.find(marker)
    if at < 0:
        return ""
    return menus_url[: at + len(marker) - 1]


def _ucs_application_id(menus_url: str) -> str:
    """menus_url 末尾路径段即应用注册 ID（…/menus/applications/{uuid}）。"""
    return menus_url.rstrip("/").rsplit("/", 1)[-1] if menus_url else ""


@router.get("/ucs-meta", dependencies=[Depends(require_widget("staff:view"))], response_model=UcsMeta)
async def ucs_meta() -> dict[str, str]:
    """前端角色管理页需要应用注册 ID 拼角色列表路径。非敏感（CRM 同样公开在 window.configs）。"""
    settings = get_settings()
    return {"application_id": _ucs_application_id(settings.ucs.menus_url or "")}


def _is_readonly(method: str, rest: str) -> bool:
    if method in ("GET", "HEAD"):
        return True
    return method == "POST" and any(marker in rest for marker in _READONLY_POST_MARKERS)


def _validate_rest(rest: str) -> str:
    rest = (rest or "").strip("/")
    if not rest or ".." in rest or "\\" in rest:
        raise ValidationFailed(fields={"path": "非法的用户中心路径"})
    if not any(rest.startswith(prefix) for prefix in _ALLOWED_PREFIXES):
        raise ValidationFailed(fields={"path": "不支持的用户中心路径"})
    return rest


@router.api_route("/ucs/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def ucs_proxy(rest: str, request: Request, security: Any = Depends(get_security)) -> Response:
    widget = "staff:view" if _is_readonly(request.method, rest) else "staff:edit"
    dep = security.require_widget(widget)
    user = await dep(request)
    if not user.staff_id:
        raise Unauthenticated("账号未在本系统登记")

    settings = get_settings()
    base = _ucs_api_base(settings.ucs.menus_url or "")
    if not base:
        return JSONResponse(
            status_code=503, content={"error": {"code": "DEPENDENCY_UNAVAILABLE", "message": "未配置用户中心地址"}}
        )
    # 令牌校验已过必然带 authorization 头；转发原样令牌给上游（CRM 同口径）
    authorization = request.headers.get("authorization", "")

    rest = _validate_rest(rest)
    url = f"{base}/{rest}"
    query = request.url.query
    if query:
        url = f"{url}?{query}"

    state = get_state(request)
    headers = {
        "authorization": authorization,
        "accept": "application/json",
    }
    content_type = request.headers.get("content-type")
    if content_type:
        headers["content-type"] = content_type
    body = await request.body()

    try:
        upstream = await state.http_client.request(
            request.method,
            url,
            content=body or None,
            headers=headers,
            timeout=30.0,
        )
    except httpx.HTTPError as exc:
        logger.warning("UCS 代发失败 path=%s err=%s", rest, exc)
        return JSONResponse(
            status_code=502, content={"error": {"code": "DEPENDENCY_UNAVAILABLE", "message": "用户中心暂不可用"}}
        )

    if upstream.status_code >= 400:
        logger.warning("UCS 代发上游拒绝 status=%s path=%s", upstream.status_code, rest)
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        media_type=upstream.headers.get("content-type", "application/json"),
    )
