"""调用面路由：POST /v1/chat/completions、POST /v1/embeddings、GET /v1/models。

OpenAI 兼容；来源字段走 X-GW-* 头；错误响应遵循网关错误契约。
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from lunz.core import context
from lunz.core.errors import ApiError, BadRequest, Forbidden
from lunz.core.timeutil import utcnow

from app.domain.enums import Endpoint
from app.errors import InvalidApiKey, NoAvailableUpstream, SdkVersionTooOld, SourceFieldRequired
from app.gateway.attachments import DEFAULT_ALLOWED_PREFIXES, scan_attachments, stage_attachments
from app.gateway.key_auth import authenticate_key
from app.gateway.pipeline import CallContext, GatewayPipeline, RateLimited, estimate_request_tokens, new_request_id
from app.gateway.source_fields import (
    enforce_application_contract,
    enforce_employee_no_format,
    extract_ext_fields,
    extract_header_attachments,
    extract_source_fields,
    sdk_version_below,
)

logger = logging.getLogger("aigw.invoke")

router = APIRouter()

# fire-and-forget 后台任务的强引用集（防 GC 提前回收）
_background_tasks: set = set()


def _spawn_background(coro) -> None:
    task = asyncio.ensure_future(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def _finalize_call(
    ctx: CallContext, pipeline: GatewayPipeline, final_status: str, *, http_status: int | None = None
) -> None:
    """响应后收尾：计价 + token/成本补记 + 日志。Redis 故障只告警——限额偏松可接受，响应成功不可推翻。"""
    # 计价先于日志：成本列随行入库；失败/无用量不计费、流中断按已产出计费待核对（行为固定）
    pipeline.compute_cost(ctx, status=final_status)
    try:
        if ctx.usage:
            await pipeline.limiter.record_post_usage(
                ctx.limit_rules,
                tokens=ctx.usage.get("total_tokens", 0),
                cost=float(ctx.total_cost) if ctx.total_cost is not None else 0.0,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("用量补记失败（限额将偏松）：%s", type(exc).__name__)
    pipeline.emit_log(ctx, status=final_status, http_status=http_status)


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


def _check_system_contract(pipeline: GatewayPipeline, source) -> dict[str, Any]:
    """系统契约：登记且 ACTIVE；声明了 min_sdk_version 时上报版本必须达标（426）。"""
    system = pipeline.snapshot.system(source.system_code)
    if system is None:
        raise Forbidden(f"系统 {source.system_code} 未登记")
    if system["status"] != "ACTIVE":
        raise Forbidden(f"系统 {source.system_code} 已停用")
    min_sdk = system.get("min_sdk_version")
    if min_sdk and sdk_version_below(source.sdk_version, str(min_sdk)):
        raise SdkVersionTooOld(
            f"系统 {source.system_code} 要求 SDK >= {min_sdk}，当前上报 {source.sdk_version or '（未上报）'}",
        )
    return system


async def _stage_attachments(request: Request, pipeline: GatewayPipeline, payload: dict[str, Any]) -> None:
    """多模态附件：校验 + 摘要键 + Redis 暂存（异步归档 OSS）。

    data URI **原样透传**上游（不等 IO）；OSS 未启用时只做校验与元数据（联调环境归档降级）。
    元数据暂存 payload 供 ctx 拾取入日志。
    """
    state = request.app.state.aigw
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return
    settings = state.settings
    max_mb = pipeline.snapshot.setting("invoke.attachment_max_mb", 20)
    allowed = pipeline.snapshot.setting("invoke.attachment_allowed_prefixes", DEFAULT_ALLOWED_PREFIXES)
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
    payload["_gw_attachments"] = rows


def _extract_alias(payload: dict[str, Any]) -> str:
    return str(payload.get("model") or "")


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

    headers = {k.lower(): v for k, v in request.headers.items()}

    try:
        # 1. 来源字段提取：格式/长度校验（必填校验待 Key 类型与系统契约明确后分支进行）
        source = extract_source_fields(headers)
        # X-GW-Ext-* 扩展字段与 X-GW-Attachments 附件元数据头（留痕性质，超限静默丢弃）
        ext_fields = extract_ext_fields(headers)
        header_attachments = extract_header_attachments(headers)
        # 2. Key 鉴权 + 关停 + 别名解析（同步快照）
        alias = _extract_alias(payload)
        if not alias:
            raise BadRequest("model 不能为空")
        client_ip = _valid_ip(request.client.host if request.client else None)
        reported_user = source.user_login
        identity, alias_row = pipeline.precheck(
            authorization=headers.get("authorization"),
            source=source,
            alias=alias,
            endpoint=endpoint,
            client_ip=client_ip,
        )
        # 3. 个人 Key 归属已覆写为绑定员工，其余 Key 校验系统契约
        if identity.owner_type != "PERSONAL":
            if not source.system_code:
                raise SourceFieldRequired(["system（系统编码）"])
            if not source.sdk_version:
                raise SourceFieldRequired(["sdk_version（SDK 版本）"])
            # 系统契约：登记/启用/SDK 最低版本
            system = _check_system_contract(pipeline, source)
            # 必传字段：按该系统契约字典多选补验 module/user/user_name/trace_id
            enforce_application_contract(source, system.get("required_fields"))
            # 工号格式：系统设置开关（快照预解析，热生效）；user 已统一小写，规则大小写不敏感
            enforce_employee_no_format(source, required=pipeline.snapshot.user_employee_no_required)

        ctx = CallContext(
            request_id=request_id,
            identity=identity,
            source=source,
            endpoint=endpoint,
            alias=alias,
            is_stream=bool(payload.get("stream")),
            client_ip=client_ip,
            started=started,
            alias_revision_no=int(alias_row["revision"]["revision_no"]),
            reported_user=reported_user if identity.owner_type == "PERSONAL" else None,
        )
        # 计价上下文准入时捕获：改价后历史请求仍按发生时版本口径（版本冻结）
        ctx.pricing = pipeline.snapshot.pricing_for_alias(alias_row)
        ctx.started_wall = request_start_wall
        # 5. 限额（规则挂 ctx，供响应后 token 补记；token 类准入按估算预检）+ trace 重试标记
        await pipeline.check_limits(ctx, est_tokens=estimate_request_tokens(payload))
        await pipeline.mark_trace_retry(ctx)
        # 6. 多模态附件：校验 + 暂存（异步归档 OSS），data URI 原样透传上游
        if endpoint == Endpoint.CHAT_COMPLETIONS:
            await _stage_attachments(request, pipeline, payload)
    except ApiError as exc:
        # 拒绝也写日志（异步 sink）
        _emit_reject_log(
            request,
            request_id,
            endpoint,
            started,
            exc,
            payload,
            headers,
            layer=getattr(exc, "layer", ""),
        )
        return _error_response(exc, request_id)
    except RateLimited as exc:
        code = "MODEL_CIRCUIT_OPEN" if exc.action == "CIRCUIT_BREAK" else "RATE_LIMITED"
        _emit_reject_log(
            request,
            request_id,
            endpoint,
            started,
            exc,
            payload,
            headers,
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

    data_uri_metas = payload.pop("_gw_attachments", [])
    ctx.attachments = [*data_uri_metas, *(header_attachments or [])] or []
    ctx.ext_fields = ext_fields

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
                # 客户端断开时此处处于 GeneratorExit 上下文，await 会 RuntimeError——
                # 收尾（补记+日志）改 fire-and-forget 后台任务，断开/正常路径行为一致
                final_status = (
                    "SUCCESS"
                    if ctx.usage or any(a.get("status") == "SUCCESS" for a in ctx.attempts)
                    else "UPSTREAM_ERROR"
                )
                if any(a.get("status") == "ABORTED" for a in ctx.attempts):
                    final_status = "CLIENT_ABORTED"
                _spawn_background(_finalize_call(ctx, pipeline, final_status))

        return StreamingResponse(
            stream_body(),
            media_type="text/event-stream",
            headers={**response_headers, "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # 非流式
    http_status, body = await pipeline.invoke_non_stream(ctx, targets, payload)
    if http_status == 200 and body is not None:
        await _finalize_call(ctx, pipeline, "SUCCESS", http_status=200)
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

        identity = getattr(request.state, "gw_identity", None)

        # 限流类拒绝在 ext 落指标明细（费用/流量可区分，预警扫描数据源）
        ext = None
        metric = getattr(exc, "metric", "")
        if metric:
            ext = {
                "limit_metric": metric,
                "limit_action": getattr(exc, "action", ""),
                "limit_window": getattr(exc, "window_unit", ""),
            }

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
                "ext": ext,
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
