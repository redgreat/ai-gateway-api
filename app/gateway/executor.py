"""上游执行器：OpenAI 兼容协议直连透传；其他协议经 LiteLLM 适配（一期只实现 OpenAI 兼容）。

流式：首 token 计时、usage 捕获（stream_options.include_usage）、客户端断连检测。
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.gateway.tokens import estimate_usage, extract_completion_text

CHAT_PATH = "/v1/chat/completions"
EMBEDDINGS_PATH = "/v1/embeddings"


@dataclass
class UpstreamTarget:
    base_url: str
    secret: str
    upstream_model: str
    channel_id: str = ""
    channel_model_id: str = ""
    protocol: str = "OPENAI_COMPATIBLE"
    extra_headers: dict[str, str] = field(default_factory=dict)
    timeout_connect: float = 10.0
    timeout_read: float = 180.0


@dataclass
class CallResult:
    http_status: int
    body: dict[str, Any] | None = None
    error_type: str = ""  # timeout / connect / http / aborted
    error_message: str = ""
    latency_ms: int = 0
    ttft_ms: int | None = None
    usage: dict[str, int] = field(default_factory=dict)
    usage_source: str = "MISSING"
    retriable: bool = False  # 可故障转移到下一候选


def endpoint_path(endpoint: str) -> str:
    return CHAT_PATH if endpoint == "chat.completions" else EMBEDDINGS_PATH


def upstream_url(base_url: str, path: str) -> str:
    """Join a versioned OpenAI path to a root URL or an already versioned base."""
    base_url = base_url.rstrip("/")
    if base_url.endswith("/v1"):
        path = path.removeprefix("/v1")
    return base_url + path


def build_headers(target: UpstreamTarget) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {target.secret}",
        "Content-Type": "application/json",
    }
    for key, value in (target.extra_headers or {}).items():
        if key.lower() not in ("authorization", "content-type"):
            headers[key] = value
    return headers


def rewrite_model(payload: dict[str, Any], upstream_model: str) -> dict[str, Any]:
    out = dict(payload)
    out["model"] = upstream_model
    return out


def classify_error(exc: Exception) -> tuple[str, bool]:
    """异常分类与是否可转移。超时 / 连接错误可转移；其他不可。"""
    if isinstance(exc, httpx.TimeoutException):
        return "timeout", True
    if isinstance(exc, (httpx.ConnectError, httpx.NetworkError)):
        return "connect", True
    return "client", False


def http_retriable(status: int) -> bool:
    return status in (408, 429, 500, 502, 503, 504)


async def call_non_stream(
    client: httpx.AsyncClient,
    target: UpstreamTarget,
    endpoint: str,
    payload: dict[str, Any],
) -> CallResult:
    """非流式调用。client 由调用方管理（长生命周期）。"""
    url = upstream_url(target.base_url, endpoint_path(endpoint))
    started = time.perf_counter()
    try:
        response = await client.post(
            url,
            json=rewrite_model(payload, target.upstream_model),
            headers=build_headers(target),
            timeout=httpx.Timeout(target.timeout_read, connect=target.timeout_connect),
        )
    except Exception as exc:  # noqa: BLE001 - 分类在 classify_error
        latency = int((time.perf_counter() - started) * 1000)
        error_type, retriable = classify_error(exc)
        return CallResult(
            http_status=0,
            error_type=error_type,
            error_message=f"{type(exc).__name__}: {exc}"[:500],
            latency_ms=latency,
            retriable=retriable,
        )
    latency = int((time.perf_counter() - started) * 1000)
    try:
        body = response.json()
    except ValueError:
        body = None
    usage: dict[str, int] = {}
    usage_source = "MISSING"
    if response.status_code == 200 and isinstance(body, dict):
        raw_usage = body.get("usage")
        if isinstance(raw_usage, dict) and raw_usage.get("total_tokens") is not None:
            usage = {
                "prompt_tokens": int(raw_usage.get("prompt_tokens") or 0),
                "completion_tokens": int(raw_usage.get("completion_tokens") or 0),
                "total_tokens": int(raw_usage.get("total_tokens") or 0),
                "cached_tokens": int((raw_usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0),
            }
            usage_source = "UPSTREAM"
    if response.status_code == 200 and not usage:
        # 上游未返回 usage：按请求 + 响应正文估算（账仍以上游为准，此处兜底防费用漏记）
        usage = estimate_usage(payload, extract_completion_text(body))
        usage_source = "ESTIMATED"
    return CallResult(
        http_status=response.status_code,
        body=body,
        latency_ms=latency,
        usage=usage,
        usage_source=usage_source,
        retriable=http_retriable(response.status_code),
        error_message="" if response.status_code == 200 else _extract_error(body, response),
    )


def _extract_error(body: Any, response: httpx.Response) -> str:
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or "")[:500]
        if isinstance(error, str):
            return error[:500]
    return f"HTTP {response.status_code}"


@dataclass
class StreamChunk:
    data: bytes
    is_first: bool = False
    is_done: bool = False


async def call_stream(
    client: httpx.AsyncClient,
    target: UpstreamTarget,
    endpoint: str,
    payload: dict[str, Any],
) -> tuple[CallResult, AsyncIterator[StreamChunk] | None]:
    """流式调用。返回 (初始结果, chunk 迭代器)。

    初始结果包含连接与首响应状态；若上游非 2xx，迭代器为 None，body 已读。
    迭代中产出 SSE 原始帧；usage 在结束时汇总进 result.usage。
    """
    url = upstream_url(target.base_url, endpoint_path(endpoint))
    started = time.perf_counter()
    request_payload = rewrite_model(payload, target.upstream_model)
    # 要求上游在流末尾返回 usage（OpenAI 规范）
    stream_options = dict(request_payload.get("stream_options") or {})
    stream_options["include_usage"] = True
    request_payload["stream_options"] = stream_options

    try:
        request = client.build_request(
            "POST",
            url,
            json=request_payload,
            headers=build_headers(target),
            timeout=httpx.Timeout(target.timeout_read, connect=target.timeout_connect),
        )
        response = await client.send(request, stream=True)
    except Exception as exc:  # noqa: BLE001
        latency = int((time.perf_counter() - started) * 1000)
        error_type, retriable = classify_error(exc)
        return (
            CallResult(
                http_status=0,
                error_type=error_type,
                error_message=f"{type(exc).__name__}: {exc}"[:500],
                latency_ms=latency,
                retriable=retriable,
            ),
            None,
        )

    if response.status_code != 200:
        body_bytes = await response.aread()
        await response.aclose()
        latency = int((time.perf_counter() - started) * 1000)
        try:
            body = json.loads(body_bytes)
        except ValueError:
            body = None
        return (
            CallResult(
                http_status=response.status_code,
                body=body,
                latency_ms=latency,
                retriable=http_retriable(response.status_code),
                error_message=_extract_error(body, response),
            ),
            None,
        )

    result = CallResult(http_status=200)

    async def iterate() -> AsyncIterator[StreamChunk]:
        first = True
        usage_seen: dict[str, int] = {}
        content_parts: list[str] = []
        produced = False
        try:
            async for line in response.aiter_lines():
                stripped = line.strip()
                if first and line.startswith("data:"):
                    result.ttft_ms = int((time.perf_counter() - started) * 1000)
                    first = False
                if line.startswith("data:") and stripped != "data: [DONE]":
                    produced = True
                    try:
                        chunk_obj = json.loads(line[5:].strip())
                    except ValueError:
                        chunk_obj = None
                    if isinstance(chunk_obj, dict):
                        chunk_usage = chunk_obj.get("usage")
                        if isinstance(chunk_usage, dict) and chunk_usage.get("total_tokens") is not None:
                            usage_seen = {
                                "prompt_tokens": int(chunk_usage.get("prompt_tokens") or 0),
                                "completion_tokens": int(chunk_usage.get("completion_tokens") or 0),
                                "total_tokens": int(chunk_usage.get("total_tokens") or 0),
                                "cached_tokens": int(
                                    (chunk_usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
                                ),
                            }
                        # 累积增量正文供缺 usage 时估算（断流按已产出结算的口径）
                        for choice in chunk_obj.get("choices") or []:
                            if isinstance(choice, dict):
                                delta = choice.get("delta") or {}
                                if isinstance(delta, dict) and isinstance(delta.get("content"), str):
                                    content_parts.append(delta["content"])
                if stripped:
                    yield StreamChunk(
                        data=(line + "\n\n").encode(), is_first=result.ttft_ms is not None and first is False,
                        is_done=stripped == "data: [DONE]",
                    )
                if stripped == "data: [DONE]":
                    break
        finally:
            result.latency_ms = int((time.perf_counter() - started) * 1000)
            if usage_seen:
                result.usage = usage_seen
                result.usage_source = "UPSTREAM"
            elif produced:
                # 上游未报 usage（含客户端中断）：按已产出正文估算，标记 ESTIMATED 待核对
                try:
                    result.usage = estimate_usage(payload, "".join(content_parts))
                    result.usage_source = "ESTIMATED"
                except Exception:  # noqa: BLE001 - 估算失败不得影响流收尾
                    logging.getLogger("aigw.executor").warning("usage 估算失败", exc_info=True)
            await response.aclose()

    return result, iterate()
