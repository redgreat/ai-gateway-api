"""调用面编排：Key 鉴权 → 来源字段 → 关停 → 限额 → 选路 → 故障转移 → 日志。

sync 流程按最不利路径设计，全链路无数据库查询（快照 + Redis）。
"""

from __future__ import annotations

import random
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.crypto import hash_api_key
from app.domain.enums import Endpoint
from app.domain.rules import kill_lookup_keys, rate_limit_lookup_keys
from app.errors import InvalidApiKey, Killed, ModelNotPublished, NoAvailableUpstream
from app.gateway import executor
from app.gateway.breaker import CircuitBreaker
from app.gateway.key_auth import KeyIdentity, authenticate_key, check_system_binding
from app.gateway.ratelimit import RateLimiter
from app.gateway.selector import compile_candidates, weighted_pick
from app.gateway.sink import LogSink
from app.gateway.source_fields import SourceFields
from app.runtime.snapshot import SnapshotStore


class RateLimited(Exception):
    def __init__(self, layer: str, target_key: str, metric: str) -> None:
        super().__init__(f"超出限额：{layer} {metric}")
        self.layer = layer
        self.target_key = target_key
        self.metric = metric


@dataclass
class CallContext:
    request_id: str
    identity: KeyIdentity
    source: SourceFields
    endpoint: Endpoint
    alias: str
    is_stream: bool
    client_ip: str | None
    started: float = field(default_factory=time.perf_counter)
    attempts: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    usage_source: str = "MISSING"
    ttft_ms: int | None = None
    alias_revision_no: int | None = None
    final_channel_id: str | None = None
    final_channel_model_id: str | None = None
    final_upstream_model: str | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)


class GatewayPipeline:
    """一次调用 = 一个 pipeline 实例方法。依赖全部来自 lifespan 组装。"""

    def __init__(
        self,
        *,
        snapshot: SnapshotStore,
        limiter: RateLimiter,
        breaker: CircuitBreaker,
        sink: LogSink,
        http_client: httpx.AsyncClient,
        pepper: str,
        max_retries: int = 2,
    ) -> None:
        self.snapshot = snapshot
        self.limiter = limiter
        self.breaker = breaker
        self.sink = sink
        self.http_client = http_client
        self.pepper = pepper
        self.max_retries = max_retries

    # ---- 前置校验（同步、无 IO） ----

    def precheck(
        self,
        *,
        authorization: str | None,
        source: SourceFields,
        alias: str,
        endpoint: Endpoint,
    ) -> tuple[KeyIdentity, dict[str, Any]]:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise InvalidApiKey()
        plaintext = authorization[7:].strip()
        identity = authenticate_key(self.snapshot, plaintext, pepper=self.pepper)
        check_system_binding(identity, source.system_code)

        # 系统状态与 SDK 版本契约在路由层已查快照校验；此处查别名
        alias_row = self.snapshot.alias(alias)
        if alias_row is None:
            raise ModelNotPublished(f"模型 {alias} 未发布或不存在")

        lookup = kill_lookup_keys(
            alias=alias,
            system_code=source.system_code,
            module=source.module,
            user=source.user_login,
            key_prefix=identity.key_prefix,
        )
        kill_hit = self.snapshot.kill_match(lookup)
        if kill_hit is not None:
            raise Killed(str(kill_hit.get("reason") or ""), layer=str(kill_hit.get("hit_layer") or ""))
        return identity, alias_row

    async def check_limits(self, identity: KeyIdentity, source: SourceFields, alias: str) -> None:
        lookup = rate_limit_lookup_keys(
            alias=alias,
            system_code=source.system_code,
            module=source.module,
            user=source.user_login,
            key_prefix=identity.key_prefix,
        )
        rules = self.snapshot.rules_for(lookup)
        allowed, hit = await self.limiter.check_and_consume(rules)
        if not allowed and hit is not None:
            raise RateLimited(str(hit["layer"]), str(hit["target_key"]), str(hit["metric"]))
        exceeded, hit = await self.limiter.token_usage_exceeded(rules)
        if exceeded and hit is not None:
            raise RateLimited(str(hit["layer"]), str(hit["target_key"]), str(hit["metric"]))
        self._limit_rules = rules

    # ---- 候选与目标 ----

    async def build_targets(self, alias_row: dict[str, Any]) -> list[executor.UpstreamTarget]:
        revision = alias_row["revision"]
        candidates = compile_candidates(revision.get("candidates") or [])

        async def channel_ok(channel_id: str) -> bool:
            row = self.snapshot.channel(channel_id)
            if row is None or row["admin_status"] != "ACTIVE" or not row.get("_secret"):
                return False
            return await self.breaker.is_available(f"ch:{channel_id}")

        async def model_ok(model_id: str) -> bool:
            row = self.snapshot.channel_model(model_id)
            if row is None or not row.get("is_enabled"):
                return False
            return await self.breaker.is_available(f"cm:{model_id}")

        # async 过滤（熔断查询要 IO）
        available = []
        for candidate in candidates:
            if await channel_ok(candidate.channel_id) and await model_ok(candidate.channel_model_id):
                available.append(candidate)
        if not available:
            return []

        ordered = weighted_pick(available, rng=random.Random())  # noqa: S311 - 加权选路非加密用途
        targets: list[executor.UpstreamTarget] = []
        for candidate in ordered:
            channel = self.snapshot.channel(candidate.channel_id)
            model = self.snapshot.channel_model(candidate.channel_model_id)
            if channel is None or model is None:
                continue
            timeout_config = channel.get("timeout_config") or {}
            targets.append(
                executor.UpstreamTarget(
                    base_url=str(channel["base_url"]),
                    secret=str(channel["_secret"]),
                    upstream_model=str(model["upstream_model"]),
                    channel_id=candidate.channel_id,
                    channel_model_id=candidate.channel_model_id,
                    protocol=str(channel["protocol"]),
                    extra_headers=dict(channel.get("extra_headers") or {}),
                    timeout_connect=float((timeout_config or {}).get("connect_ms", 10000)) / 1000,
                    timeout_read=float((timeout_config or {}).get("idle_ms", 120000)) / 1000,
                )
            )
        return targets

    # ---- 日志 ----

    def emit_log(
        self,
        ctx: CallContext,
        *,
        status: str,
        http_status: int | None = None,
        error_code: str = "",
        error_message: str = "",
        reject_layer: str = "",
    ) -> None:
        from lunz.core.timeutil import utcnow

        finished = utcnow()
        latency_ms = int((time.perf_counter() - ctx.started) * 1000)
        self.sink.enqueue(
            {
                "created_at": finished,
                "finished_at": finished,
                "request_id": ctx.request_id,
                "api_key_id": ctx.identity.key_id,
                "key_prefix": ctx.identity.key_prefix,
                "alias": ctx.alias,
                "alias_revision_no": ctx.alias_revision_no,
                "channel_id": ctx.final_channel_id,
                "channel_model_id": ctx.final_channel_model_id,
                "upstream_model": ctx.final_upstream_model,
                "attempts": ctx.attempts or None,
                "attachments": ctx.attachments or None,
                "endpoint": ctx.endpoint.value,
                "is_stream": ctx.is_stream,
                "system_code": ctx.source.system_code or None,
                "module": ctx.source.module,
                "user_login": ctx.source.user_login,
                "trace_id": ctx.source.trace_id,
                "sdk_version": ctx.source.sdk_version,
                "client_ip": ctx.client_ip,
                "status": status,
                "http_status": http_status,
                "error_code": error_code or None,
                "error_message": error_message[:2000] if error_message else None,
                "reject_layer": reject_layer or None,
                "prompt_tokens": ctx.usage.get("prompt_tokens"),
                "completion_tokens": ctx.usage.get("completion_tokens"),
                "cached_tokens": ctx.usage.get("cached_tokens"),
                "total_tokens": ctx.usage.get("total_tokens"),
                "usage_source": ctx.usage_source if ctx.usage else None,
                "latency_ms": latency_ms,
                "ttft_ms": ctx.ttft_ms,
            }
        )

    # ---- 主流程 ----

    async def invoke_non_stream(
        self,
        ctx: CallContext,
        targets: list[executor.UpstreamTarget],
        payload: dict[str, Any],
    ) -> tuple[int, dict[str, Any] | None]:
        """非流式：故障转移循环。返回 (http_status, body)。"""
        last_result: executor.CallResult | None = None
        for index, target in enumerate(targets):
            if index >= self.max_retries + 1:
                break
            result = await executor.call_non_stream(self.http_client, target, ctx.endpoint.value, payload)
            cm_id = self._candidate_id_for(target, ctx)
            ctx.attempts.append(
                {
                    "channel_model_id": cm_id,
                    "status": "SUCCESS" if result.http_status == 200 else "FAILED",
                    "http_status": result.http_status or None,
                    "latency_ms": result.latency_ms,
                    "error_code": result.error_type or None,
                }
            )
            if result.http_status == 200 and result.body is not None:
                await self._record_success(target, cm_id)
                ctx.final_channel_id = self._channel_id_for(target)
                ctx.final_channel_model_id = cm_id
                ctx.final_upstream_model = target.upstream_model
                ctx.usage = result.usage
                ctx.usage_source = result.usage_source
                return result.http_status, result.body
            await self._record_failure(target, cm_id, result)
            last_result = result
            if not result.retriable:
                return result.http_status or 502, result.body
        # 全部失败
        if last_result is None:
            raise NoAvailableUpstream()
        return (last_result.http_status or 502), last_result.body

    async def invoke_stream(
        self,
        ctx: CallContext,
        targets: list[executor.UpstreamTarget],
        payload: dict[str, Any],
    ) -> AsyncIterator[bytes]:
        """流式：首字节前可故障转移；首字节后失败即终止流（注入错误帧后结束）。"""
        for index, target in enumerate(targets):
            if index >= self.max_retries + 1:
                break
            result, stream = await executor.call_stream(self.http_client, target, ctx.endpoint.value, payload)
            cm_id = self._candidate_id_for(target, ctx)
            if stream is None:
                ctx.attempts.append(
                    {
                        "channel_model_id": cm_id,
                        "status": "FAILED",
                        "http_status": result.http_status or None,
                        "latency_ms": result.latency_ms,
                        "error_code": result.error_type or "http",
                    }
                )
                await self._record_failure(target, cm_id, result)
                if not result.retriable:
                    yield self._error_frame(result.error_message or f"HTTP {result.http_status}")
                    return
                continue
            # 已连上：开始转发，首字节后不可再转移
            ctx.final_channel_id = self._channel_id_for(target)
            ctx.final_channel_model_id = cm_id
            ctx.final_upstream_model = target.upstream_model
            aborted = False
            try:
                async for chunk in stream:
                    yield chunk.data
            except (httpx.HTTPError, ConnectionError, OSError) as exc:
                ctx.attempts.append(
                    {
                        "channel_model_id": cm_id,
                        "status": "FAILED",
                        "latency_ms": result.latency_ms,
                        "error_code": "midstream",
                    }
                )
                await self._record_failure(target, cm_id, result)
                yield self._error_frame(f"上游流中断：{type(exc).__name__}")
                return
            except GeneratorExit:
                aborted = True
                raise
            finally:
                if aborted:
                    ctx.attempts.append(
                        {"channel_model_id": cm_id, "status": "ABORTED", "latency_ms": result.latency_ms}
                    )
            ctx.attempts.append({"channel_model_id": cm_id, "status": "SUCCESS", "latency_ms": result.latency_ms})
            await self._record_success(target, cm_id)
            ctx.usage = result.usage
            ctx.usage_source = result.usage_source
            ctx.ttft_ms = result.ttft_ms
            return
        yield self._error_frame("无可用上游（全部失败或熔断）")

    # ---- 内部 ----

    def _error_frame(self, message: str) -> bytes:
        payload = {"error": {"code": "UPSTREAM_ERROR", "message": message[:300]}}
        return f"data: {__import__('json').dumps(payload, ensure_ascii=False)}\n\ndata: [DONE]\n\n".encode()

    def _channel_id_for(self, target: executor.UpstreamTarget) -> str | None:
        return target.channel_id or None

    def _candidate_id_for(self, target: executor.UpstreamTarget, ctx: CallContext) -> str | None:
        return target.channel_model_id or None

    async def _record_success(self, target: executor.UpstreamTarget, cm_id: str | None) -> None:
        channel_id = self._channel_id_for(target)
        if channel_id:
            await self.breaker.record_success(f"ch:{channel_id}")
        if cm_id:
            await self.breaker.record_success(f"cm:{cm_id}")

    async def _record_failure(
        self, target: executor.UpstreamTarget, cm_id: str | None, result: executor.CallResult
    ) -> None:
        # 只把上游本身的问题计入熔断：超时 / 连接 / 5xx；4xx 是请求方问题不计
        counts = result.error_type in ("timeout", "connect") or result.http_status >= 500
        if not counts:
            return
        channel_id = self._channel_id_for(target)
        if channel_id:
            await self.breaker.record_failure(f"ch:{channel_id}")
        if cm_id:
            await self.breaker.record_failure(f"cm:{cm_id}")


def new_request_id() -> str:
    return str(uuid.uuid4())


def pepper_hash(plaintext: str, pepper: str) -> str:
    return hash_api_key(plaintext, pepper)
