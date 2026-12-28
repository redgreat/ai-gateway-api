"""调用面路由：POST /v1/chat/completions、POST /v1/embeddings、GET /v1/models。

OpenAI 兼容；来源字段走 X-GW-* 头；错误响应遵循网关错误契约。
"""

from __future__ import annotations

import asyncio
import ipaddress
import time
from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from lunz.core import context
from lunz.core.errors import ApiError, BadRequest
from lunz.core.timeutil import utcnow
from starlette.types import Send

from app.domain.enums import Endpoint
from app.errors import InvalidApiKey, NoAvailableUpstream
from app.gateway.attachments import DEFAULT_ALLOWED_PREFIXES, scan_attachments, stage_attachments
from app.gateway.context import CallContext
from app.gateway.key_auth import authenticate_key
from app.gateway.pipeline import GatewayPipeline, new_request_id
from app.gateway.policies import RateLimited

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


async def _stage_attachments(
    request: Request, pipeline: GatewayPipeline, ctx: CallContext, payload: dict[str, Any]
) -> None:
    """多模态附件：校验 + 摘要键 + Redis 暂存（异步归档 OSS）。

    data URI **原样透传**上游（不等 IO）；OSS 未启用时只做校验与元数据（联调环境归档降级）。
    元数据只写入本次调用上下文。
    """
    state = request.app.state.aigw
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return
    settings = state.settings
    max_mb = ctx.snapshot.setting("invoke.attachment_max_mb", 20)
    allowed = ctx.snapshot.setting("invoke.attachment_allowed_prefixes", DEFAULT_ALLOWED_PREFIXES)
    if not isinstance(allowed, list):
        allowed = DEFAULT_ALLOWED_PREFIXES
    metas = scan_attachments(
        messages,
        max_bytes=int(max_mb) * 1024 * 1024,
        allowed_prefixes=[str(p) for p in allowed],
    )
    if not metas:
        return
    if state.oss_storage is not None:
        rows = await stage_attachments(
            pipeline.limiter.redis,
            metas,
            key_prefix=settings.oss.normalized_key_prefix(),
            bucket=settings.oss.bucket,
        )
    else:
        # OSS 未启用：只校验与留痕（不含 oss_key / oss_url——对象不会上传，避免悬空引用误导）
        rows = [{k: v for k, v in meta.items() if not k.startswith("_")} for meta in metas]
    ctx.attachments = [*rows, *ctx.attachments]


class GatewayStreamResponse(StreamingResponse):
    """即使 ASGI 发送中断，也显式关闭上游迭代器并等待结算。"""

    def __init__(self, stream: AsyncGenerator[bytes], pipeline: GatewayPipeline, ctx: CallContext) -> None:
        super().__init__(
            stream,
            media_type="text/event-stream",
            headers={"X-Request-Id": ctx.request_id, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
        self.stream = stream
        self.pipeline = pipeline
        self.ctx = ctx

    async def stream_response(self, send: Send) -> None:
        disconnected = False
        try:
            async with aclosing(self.stream):
                await super().stream_response(send)
        except (asyncio.CancelledError, OSError):
            disconnected = True
            raise
        finally:
            status = self.ctx.stream_status()
            if disconnected and not self.ctx.attempts:
                status = "CLIENT_ABORTED"
            await self.pipeline.settlement.finish(self.ctx, status)


async def _invoke(request: Request, endpoint: Endpoint) -> Any:
    pipeline = _pipeline(request)
    request_id = context.get_request_id() or new_request_id()
    started = time.perf_counter()

    request_start_wall = utcnow()  # 墙钟时刻：计价时段归属（北京时间峰谷按请求发生时）

    try:
        payload = await request.json()
    except Exception:  # noqa: BLE001
        exc = BadRequest("请求体不是合法 JSON")
        return _error_response(exc, request_id)

    if not isinstance(payload, dict):
        return _error_response(BadRequest("请求体必须是 JSON 对象"), request_id)
    headers = {k.lower(): v for k, v in request.headers.items()}

    ctx = None
    try:
        payload.pop("_gw_attachments", None)
        ctx, alias_row = pipeline.policies.resolve_context(
            request_id=request_id,
            headers=headers,
            payload=payload,
            endpoint=endpoint,
            client_ip=_valid_ip(request.client.host if request.client else None),
            started=started,
            request_start_wall=request_start_wall,
        )
        await pipeline.policies.admit(ctx, alias_row, payload)
        if endpoint == Endpoint.CHAT_COMPLETIONS:
            try:
                await _stage_attachments(request, pipeline, ctx, payload)
            except ApiError:
                ctx.record_decision("ATTACHMENT", "REJECT")
                raise
    except ApiError as exc:
        # 拒绝也写日志（异步 sink）
        await _emit_reject_log(
            request,
            request_id,
            endpoint,
            started,
            exc,
            payload,
            headers,
            ctx=ctx,
            layer=getattr(exc, "layer", ""),
        )
        return _error_response(exc, request_id)
    except RateLimited as exc:
        code = "MODEL_CIRCUIT_OPEN" if exc.action == "CIRCUIT_BREAK" else "RATE_LIMITED"
        await _emit_reject_log(
            request,
            request_id,
            endpoint,
            started,
            exc,
            payload,
            headers,
            ctx=ctx,
            layer=exc.layer,
            error_code=code,
        )
        body = {
            "error": {
                "code": code,
                "message": str(exc),
                "details": {"layer": exc.layer, "metric": exc.metric, "window": exc.window_unit, "action": exc.action},
                "request_id": request_id,
            }
        }
        retry_after = {"MINUTE": 60, "HOUR": 3600}.get(exc.window_unit, 60)
        return JSONResponse(
            status_code=429,
            content=body,
            headers={"X-Request-Id": request_id, "Retry-After": str(retry_after)},
        )

    try:
        targets = await pipeline.select_targets(ctx, alias_row)
        if ctx.is_stream and endpoint == Endpoint.CHAT_COMPLETIONS:
            return GatewayStreamResponse(pipeline.invoke_stream(ctx, targets, payload), pipeline, ctx)
        http_status, body = await pipeline.execute(ctx, targets, payload)
    except NoAvailableUpstream as exc:
        return _error_response(exc, request_id)

    response_headers = {"X-Request-Id": request_id}
    if body is not None:
        return JSONResponse(status_code=http_status, content=body, headers=response_headers)
    return JSONResponse(
        status_code=http_status,
        content={
            "error": {
                "code": "UPSTREAM_ERROR",
                "message": "上游错误",
                "details": {},
                "request_id": request_id,
            }
        },
        headers=response_headers,
    )


async def _emit_reject_log(
    request: Request,
    request_id: str,
    endpoint: Endpoint,
    started: float,
    exc: Exception,
    payload: dict[str, Any],
    headers: dict[str, str],
    *,
    ctx: CallContext | None,
    layer: str = "",
    error_code: str = "",
) -> None:
    """拒绝日志：尽力而为，缺身份时记最少字段。"""
    try:
        state = request.app.state.aigw

        system_code = headers.get("x-gw-system") or None
        module = headers.get("x-gw-module") or None
        user_login = headers.get("x-gw-user") or None

        status = "REJECTED_AUTH"
        error_code = error_code or getattr(exc, "code", "UNKNOWN")
        if error_code in ("SOURCE_FIELD_REQUIRED", "BAD_REQUEST") or "来源字段" in str(exc):
            status = "REJECTED_SOURCE"
        elif error_code == "KILLED":
            status = "REJECTED_KILL"
        elif error_code in ("RATE_LIMITED", "MODEL_CIRCUIT_OPEN"):
            status = "REJECTED_LIMIT"

        identity = ctx.identity if ctx else None
        if ctx:
            system_code = ctx.source.system_code or None
            module = ctx.source.module
            user_login = ctx.source.user_login

        # 限流类拒绝在 ext 落指标明细（费用/流量可区分，预警扫描数据源）
        ext = None
        metric = getattr(exc, "metric", "")
        if metric:
            ext = {
                "limit_metric": metric,
                "limit_action": getattr(exc, "action", ""),
                "limit_window": getattr(exc, "window_unit", ""),
            }

        trace = ctx.decision_trace if ctx else [{"stage": "IDENTITY", "result": "REJECT"}]
        ext = {**(ext or {}), "decision_trace": trace}
        event = await state.sink.stage(
            {
                "created_at": utcnow(),
                "finished_at": utcnow(),
                "request_id": request_id,
                "api_key_id": getattr(identity, "key_id", None),
                "key_prefix": identity.key_prefix
                if identity
                else (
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
                "ext": ext,
                "latency_ms": int((time.perf_counter() - started) * 1000),
            },
            [],
        )
        await state.sink.submit(event)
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
    settings = request.app.state.aigw.settings
    snapshot = pipeline.snapshot.current
    try:
        authenticate_key(snapshot, authorization[7:].strip(), pepper=settings.security.api_key_pepper)
    except ApiError as exc:
        return _error_response(exc, new_request_id())
    data = [
        {"id": alias, "object": "model", "created": 0, "owned_by": "ai-gateway"}
        for alias in snapshot.published_aliases()
    ]
    return {"object": "list", "data": data}
