"""调用面路由：POST /v1/chat/completions、POST /v1/embeddings、GET /v1/models。

OpenAI 兼容；来源字段走 X-GW-* 头；错误响应遵循网关错误契约。
"""

from __future__ import annotations

import ipaddress
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from lunz.core import context
from lunz.core.errors import ApiError, Forbidden

from app.domain.enums import Endpoint
from app.errors import InvalidApiKey, NoAvailableUpstream
from app.gateway.pipeline import CallContext, GatewayPipeline, RateLimited, new_request_id
from app.gateway.source_fields import extract_source_fields

router = APIRouter()


def _valid_ip(value: str | None) -> str | None:
    if not value:
        return None
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        return None


def _pipeline(request: Request) -> GatewayPipeline:
    return request.app.state.aigw.pipeline


def _error_response(exc: ApiError, request_id: str) -> JSONResponse:
    body = exc.to_body(request_id=request_id)
    return JSONResponse(status_code=exc.status_code, content=body, headers={"X-Request-Id": request_id})


def _check_system_contract(pipeline: GatewayPipeline, source) -> None:
    """系统登记校验：存在且 ACTIVE；SDK 版本契约。"""
    system = pipeline.snapshot.system(source.system_code)
    if system is None:
        raise Forbidden(f"系统 {source.system_code} 未登记")
    if system["status"] != "ACTIVE":
        raise Forbidden(f"系统 {source.system_code} 已停用")


async def _rewrite_attachments(request: Request, pipeline: GatewayPipeline, payload: dict[str, Any]) -> None:
    """OSS 启用且消息内含 data URI 时：上传 + 改写 + 记录元数据（暂存 payload 供 ctx 拾取）。"""
    state = request.app.state.aigw
    if state.oss_storage is None:
        return
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return
    settings = state.settings
    max_mb = pipeline.snapshot.setting("invoke.attachment_max_mb", 20)
    allowed = pipeline.snapshot.setting("invoke.attachment_allowed_prefixes", ["image/", "audio/"])
    if not isinstance(allowed, list):
        allowed = ["image/", "audio/"]
    from app.gateway.attachments import rewrite_attachments

    _, metas = await rewrite_attachments(
        messages,
        storage=state.oss_storage,
        key_prefix=settings.oss.normalized_key_prefix(),
        signed_url_ttl=settings.oss.signed_url_ttl,
        max_bytes=int(max_mb) * 1024 * 1024,
        allowed_prefixes=[str(p) for p in allowed],
    )
    if metas:
        payload["_gw_attachments"] = metas


def _extract_alias(payload: dict[str, Any]) -> str:
    return str(payload.get("model") or "")


async def _invoke(request: Request, endpoint: Endpoint) -> Any:
    pipeline = _pipeline(request)
    request_id = context.get_request_id() or new_request_id()
    started = time.perf_counter()

    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        from lunz.core.errors import BadRequest

        exc = BadRequest("请求体不是合法 JSON")
        return _error_response(exc, request_id)

    headers = {k.lower(): v for k, v in request.headers.items()}

    try:
        # 1. 来源字段提取（先验格式；系统契约在后面查快照后细化）
        source = extract_source_fields(headers)
        # 2. Key 鉴权 + 系统绑定 + 关停 + 别名解析（同步快照）
        alias = _extract_alias(payload)
        if not alias:
            from lunz.core.errors import BadRequest

            raise BadRequest("model 不能为空")
        identity, alias_row = pipeline.precheck(
            authorization=headers.get("authorization"),
            source=source,
            alias=alias,
            endpoint=endpoint,
        )
        # 3. 系统契约 + SDK 版本
        _check_system_contract(pipeline, source)
        # 4. 限额
        await pipeline.check_limits(identity, source, alias)
        # 5. 多模态附件：data URI 上传 OSS 并改写为签名 URL（未启用 OSS 则透传）
        if endpoint == Endpoint.CHAT_COMPLETIONS:
            await _rewrite_attachments(request, pipeline, payload)
    except ApiError as exc:
        # 拒绝也写日志（异步 sink）
        _emit_reject_log(request, request_id, endpoint, started, exc, payload, headers)
        return _error_response(exc, request_id)
    except RateLimited as exc:
        _emit_reject_log(request, request_id, endpoint, started, exc, payload, headers, layer=exc.layer)
        body = {
            "error": {
                "code": "RATE_LIMITED",
                "message": str(exc),
                "details": {"layer": exc.layer},
                "request_id": request_id,
            }
        }
        return JSONResponse(status_code=429, content=body, headers={"X-Request-Id": request_id})

    ctx = CallContext(
        request_id=request_id,
        identity=identity,
        source=source,
        endpoint=endpoint,
        alias=alias,
        is_stream=bool(payload.get("stream")),
        client_ip=_valid_ip(request.client.host if request.client else None),
        started=started,
        alias_revision_no=int(alias_row["revision"]["revision_no"]),
    )
    ctx.attachments = payload.pop("_gw_attachments", [])

    targets = await pipeline.build_targets(alias_row)
    if not targets:
        exc = NoAvailableUpstream()
        pipeline.emit_log(ctx, status="UPSTREAM_ERROR", error_code="NO_AVAILABLE_UPSTREAM", error_message=exc.message)
        return _error_response(exc, request_id)

    response_headers = {"X-Request-Id": request_id}

    if ctx.is_stream and endpoint == Endpoint.CHAT_COMPLETIONS:

        async def stream_body():
            try:
                async for chunk in pipeline.invoke_stream(ctx, targets, payload):
                    yield chunk
            finally:
                if ctx.usage:
                    await pipeline.limiter.record_tokens(
                        getattr(pipeline, "_limit_rules", []), ctx.usage.get("total_tokens", 0)
                    )
                final_status = (
                    "SUCCESS"
                    if ctx.usage or any(a.get("status") == "SUCCESS" for a in ctx.attempts)
                    else "UPSTREAM_ERROR"
                )
                if any(a.get("status") == "ABORTED" for a in ctx.attempts):
                    final_status = "CLIENT_ABORTED"
                pipeline.emit_log(ctx, status=final_status)

        return StreamingResponse(
            stream_body(),
            media_type="text/event-stream",
            headers={**response_headers, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # 非流式
    http_status, body = await pipeline.invoke_non_stream(ctx, targets, payload)
    if http_status == 200 and body is not None:
        if ctx.usage:
            await pipeline.limiter.record_tokens(
                getattr(pipeline, "_limit_rules", []), ctx.usage.get("total_tokens", 0)
            )
        pipeline.emit_log(ctx, status="SUCCESS", http_status=200)
        return JSONResponse(status_code=200, content=body, headers=response_headers)

    error_message = ""
    if isinstance(body, dict):
        error_message = str((body.get("error") or {}).get("message") or "")[:500]
    pipeline.emit_log(ctx, status="UPSTREAM_ERROR", http_status=http_status, error_message=error_message)
    if body is not None:
        return JSONResponse(status_code=http_status, content=body, headers=response_headers)
    return JSONResponse(
        status_code=http_status,
        content={
            "error": {
                "code": "UPSTREAM_ERROR",
                "message": error_message or "上游错误",
                "details": {},
                "request_id": request_id,
            }
        },
        headers=response_headers,
    )


def _emit_reject_log(
    request: Request,
    request_id: str,
    endpoint: Endpoint,
    started: float,
    exc: Exception,
    payload: dict[str, Any],
    headers: dict[str, str],
    *,
    layer: str = "",
) -> None:
    """拒绝日志：尽力而为，缺身份时记最少字段。"""
    try:
        state = request.app.state.aigw

        system_code = headers.get("x-gw-system") or None
        module = headers.get("x-gw-module") or None
        user_login = headers.get("x-gw-user") or None

        status = "REJECTED_AUTH"
        error_code = getattr(exc, "code", "UNKNOWN")
        if error_code in ("SOURCE_FIELD_REQUIRED", "BAD_REQUEST") or "来源字段" in str(exc):
            status = "REJECTED_SOURCE"
        elif error_code == "KILLED":
            status = "REJECTED_KILL"
        elif error_code == "RATE_LIMITED":
            status = "REJECTED_LIMIT"

        identity = getattr(request.state, "gw_identity", None)
        from lunz.core.timeutil import utcnow

        state.sink.enqueue(
            {
                "created_at": utcnow(),
                "finished_at": utcnow(),
                "request_id": request_id,
                "api_key_id": getattr(identity, "key_id", None),
                "key_prefix": (
                    headers.get("authorization", "")[7:19]
                    if headers.get("authorization", "").lower().startswith("bearer ")
                    else None
                ),
                "alias": str(payload.get("model") or "") or None,
                "endpoint": endpoint.value,
                "is_stream": bool(payload.get("stream")),
                "system_code": system_code,
                "module": module,
                "user_login": user_login,
                "trace_id": headers.get("x-gw-trace-id") or None,
                "sdk_version": headers.get("x-gw-sdk-version") or None,
                "client_ip": _valid_ip(request.client.host if request.client else None),
                "status": status,
                "error_code": error_code,
                "error_message": str(exc)[:500],
                "reject_layer": layer or None,
                "latency_ms": int((time.perf_counter() - started) * 1000),
            }
        )
    except Exception:  # noqa: BLE001,S110 - 日志失败不影响响应
        pass


@router.post("/chat/completions")
async def chat_completions(request: Request):
    return await _invoke(request, Endpoint.CHAT_COMPLETIONS)


@router.post("/embeddings")
async def embeddings(request: Request):
    return await _invoke(request, Endpoint.EMBEDDINGS)


@router.get("/models")
async def list_models(request: Request):
    """已发布别名清单（OpenAI 兼容形态）。"""
    pipeline = _pipeline(request)
    headers = {k.lower(): v for k, v in request.headers.items()}
    authorization = headers.get("authorization", "")
    if not authorization.lower().startswith("bearer "):
        return _error_response(InvalidApiKey(), new_request_id())
    from app.gateway.key_auth import authenticate_key

    settings = request.app.state.aigw.settings
    try:
        authenticate_key(pipeline.snapshot, authorization[7:].strip(), pepper=settings.security.api_key_pepper)
    except ApiError as exc:
        return _error_response(exc, new_request_id())
    data = [
        {"id": alias, "object": "model", "created": 0, "owned_by": "ai-gateway"}
        for alias in pipeline.snapshot.published_aliases()
    ]
    return {"object": "list", "data": data}
