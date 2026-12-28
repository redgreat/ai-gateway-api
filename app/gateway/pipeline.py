"""调用面编排：Key 鉴权 → 来源字段 → 关停 → 限额 → 选路 → 故障转移 → 日志。

sync 流程按最不利路径设计，全链路无数据库查询（快照 + Redis）。
"""

from __future__ import annotations

import asyncio
import json
import random
from collections.abc import AsyncGenerator
from contextlib import aclosing, asynccontextmanager, nullcontext
from typing import Any

import httpx
from lunz.core import new_uuid7

from app.crypto import hash_api_key
from app.errors import NoAvailableUpstream
from app.gateway import executor
from app.gateway.breaker import CircuitBreaker
from app.gateway.context import CallContext
from app.gateway.policies import PolicyEngine
from app.gateway.ratelimit import RateLimiter
from app.gateway.selector import compile_candidates, weighted_pick
from app.gateway.settlement import Settlement
from app.gateway.sink import LogSink
from app.runtime.snapshot import SnapshotStore, SnapshotView


class GatewayPipeline:
    """应用级共享编排器，调用状态保存在各自的 CallContext 中。"""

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
        channel_limit: int = 180,
        pool_timeout: float = 0.25,
    ) -> None:
        self.snapshot = snapshot
        self.limiter = limiter
        self.breaker = breaker
        self.http_client = http_client
        self.max_retries = max_retries
        self.channel_limit = channel_limit
        self.pool_timeout = pool_timeout
        self._inflight: dict[str, int] = {}

        self.policies = PolicyEngine(snapshot, limiter, pepper)
        self.settlement = Settlement(limiter, sink)

    async def select_targets(self, ctx: CallContext, alias_row: dict[str, Any]) -> list[executor.UpstreamTarget]:
        try:
            targets = await self.build_targets(ctx.snapshot, alias_row)
        except asyncio.CancelledError:
            await self.settlement.finish(ctx, "CLIENT_ABORTED")
            raise
        except Exception:
            ctx.record_decision("ROUTE", "ERROR")
            await self.settlement.finish(ctx, "UPSTREAM_ERROR")
            raise
        ctx.record_decision("ROUTE", "PASS" if targets else "ERROR", count=len(targets))
        if not targets:
            exc = NoAvailableUpstream()
            await self.settlement.finish(ctx, "UPSTREAM_ERROR", error_code=exc.code, error_message=exc.message)
            raise exc
        return targets

    async def execute(
        self, ctx: CallContext, targets: list[executor.UpstreamTarget], payload: dict[str, Any]
    ) -> tuple[int, dict[str, Any] | None]:
        """所有候选共用一次结算，只有最终结果影响调用状态。"""
        try:
            status, body = await self.invoke_non_stream(ctx, targets, payload)
        except asyncio.CancelledError:
            await self.settlement.finish(ctx, "CLIENT_ABORTED")
            raise
        except Exception:
            await self.settlement.finish(ctx, "UPSTREAM_ERROR")
            raise
        if ctx.capacity_error:
            exc = NoAvailableUpstream(ctx.capacity_error)
            await self.settlement.finish(
                ctx, "GATEWAY_ERROR", http_status=503, error_code=exc.code, error_message=exc.message
            )
            raise exc
        if not ctx.attempts:
            exc = NoAvailableUpstream()
            await self.settlement.finish(ctx, "UPSTREAM_ERROR", error_code=exc.code, error_message=exc.message)
            raise exc
        if status == 200 and body is not None:
            await self.settlement.finish(ctx, "SUCCESS", http_status=status)
        else:
            error = body.get("error") if isinstance(body, dict) else None
            message = str(error.get("message") or "")[:500] if isinstance(error, dict) else ""
            await self.settlement.finish(ctx, "UPSTREAM_ERROR", http_status=status, error_message=message)
        return status, body

    # ---- 候选与目标 ----

    async def build_targets(self, snapshot: SnapshotView, alias_row: dict[str, Any]) -> list[executor.UpstreamTarget]:
        revision = alias_row["revision"]
        candidates = compile_candidates(revision.get("candidates") or [])

        eligible = []
        dimensions = []
        for candidate in candidates:
            channel = snapshot.channel(candidate.channel_id)
            model = snapshot.channel_model(candidate.channel_model_id)
            if not channel or channel["admin_status"] != "ACTIVE" or not channel.get("_secret"):
                continue
            if not model or not model.get("is_enabled"):
                continue
            eligible.append(candidate)
            dimensions.extend((f"ch:{candidate.channel_id}", f"cm:{candidate.channel_model_id}"))
        ready = await self.breaker.available_targets(dimensions)
        available = [
            candidate
            for candidate in eligible
            if f"ch:{candidate.channel_id}" in ready and f"cm:{candidate.channel_model_id}" in ready
        ]
        if not available:
            return []

        ordered = weighted_pick(available, rng=random.Random())  # noqa: S311 - 加权选路非加密用途
        targets: list[executor.UpstreamTarget] = []
        for candidate in ordered:
            channel = snapshot.channel(candidate.channel_id)
            model = snapshot.channel_model(candidate.channel_model_id)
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
                    timeout_pool=self.pool_timeout,
                    timeout_connect=float((timeout_config or {}).get("connect_ms", 10000)) / 1000,
                    timeout_read=float((timeout_config or {}).get("idle_ms", 120000)) / 1000,
                )
            )
        return targets

    @asynccontextmanager
    async def _attempt(self, ctx: CallContext, target: executor.UpstreamTarget) -> AsyncGenerator[str | None]:
        """进程内按渠道隔离。先占并发名额再申请试探权，流结束或取消时一并释放。"""
        channel = target.channel_id
        dimensions = self._dimensions(target)
        if channel:
            active = self._inflight.get(channel, 0)
            if active >= self.channel_limit:
                ctx.record_decision("CAPACITY", "SKIP", channel=channel, limit=self.channel_limit)
                if not ctx.attempts:
                    ctx.capacity_error = "候选渠道并发已满，请稍后重试"
                yield None
                return
            self._inflight[channel] = active + 1
        try:
            probe = self.breaker.attempt(dimensions) if dimensions else nullcontext("1")
            async with probe as owner:
                if owner:
                    ctx.capacity_error = None
                else:
                    ctx.record_decision("PROBE", "SKIP")
                yield owner
        finally:
            if channel:
                self._inflight[channel] -= 1
                if not self._inflight[channel]:
                    del self._inflight[channel]

    @staticmethod
    def _pool_timeout(ctx: CallContext, result: executor.CallResult) -> None:
        ctx.capacity_error = "网关连接池繁忙，请稍后重试"
        ctx.record_decision("POOL", "ERROR", wait_ms=result.latency_ms)

    async def invoke_non_stream(
        self,
        ctx: CallContext,
        targets: list[executor.UpstreamTarget],
        payload: dict[str, Any],
    ) -> tuple[int, dict[str, Any] | None]:
        """非流式：故障转移循环。返回 (http_status, body)。"""
        last_result: executor.CallResult | None = None
        attempts = 0
        for target in targets:
            if attempts > self.max_retries:
                break
            async with self._attempt(ctx, target) as owner:
                if not owner:
                    continue
                attempts += 1
                result = await executor.call_non_stream(self.http_client, target, ctx.endpoint.value, payload)
                if result.error_type == "pool":
                    self._pool_timeout(ctx, result)
                    return 503, None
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
                    await self._record_success(target, owner)
                    ctx.final_channel_id = self._channel_id_for(target)
                    ctx.final_channel_model_id = cm_id
                    ctx.final_upstream_model = target.upstream_model
                    ctx.usage = result.usage
                    ctx.usage_source = result.usage_source
                    return result.http_status, result.body
                await self._record_failure(target, result, owner)
                last_result = result
                if not result.retriable:
                    return result.http_status or 502, result.body
        # 全部失败
        if last_result is None:
            return 503, None
        return (last_result.http_status or 502), last_result.body

    async def invoke_stream(
        self,
        ctx: CallContext,
        targets: list[executor.UpstreamTarget],
        payload: dict[str, Any],
    ) -> AsyncGenerator[bytes]:
        """流式：首字节前可故障转移；首字节后失败即终止流（注入错误帧后结束）。"""
        attempts = 0
        for target in targets:
            if attempts > self.max_retries:
                break
            async with self._attempt(ctx, target) as owner:
                if not owner:
                    continue
                attempts += 1
                result, stream = await executor.call_stream(self.http_client, target, ctx.endpoint.value, payload)
                cm_id = self._candidate_id_for(target, ctx)
                if stream is None:
                    if result.error_type == "pool":
                        self._pool_timeout(ctx, result)
                        yield self._error_frame(ctx.capacity_error or "网关连接池繁忙")
                        return
                    ctx.attempts.append(
                        {
                            "channel_model_id": cm_id,
                            "status": "FAILED",
                            "http_status": result.http_status or None,
                            "latency_ms": result.latency_ms,
                            "error_code": result.error_type or "http",
                        }
                    )
                    await self._record_failure(target, result, owner)
                    if not result.retriable:
                        yield self._error_frame(result.error_message or f"HTTP {result.http_status}")
                        return
                    continue
                # 已连上：开始转发，首字节后不可再转移
                ctx.final_channel_id = self._channel_id_for(target)
                ctx.final_channel_model_id = cm_id
                ctx.final_upstream_model = target.upstream_model
                done_frame: bytes | None = None
                try:
                    try:
                        async with aclosing(stream):
                            async for chunk in stream:
                                if chunk.is_done:
                                    done_frame = chunk.data
                                else:
                                    yield chunk.data
                    finally:
                        # 执行器关闭后才有完整用量，正常、断流和取消都要交给结算。
                        ctx.usage = result.usage
                        ctx.usage_source = result.usage_source
                        ctx.ttft_ms = result.ttft_ms
                except (httpx.HTTPError, ConnectionError, OSError) as exc:
                    ctx.attempts.append(
                        {
                            "channel_model_id": cm_id,
                            "status": "FAILED",
                            "latency_ms": result.latency_ms,
                            "error_code": "midstream",
                        }
                    )
                    result.error_type = "midstream"
                    await self._record_failure(target, result, owner)
                    yield self._error_frame(f"上游流中断：{type(exc).__name__}")
                    return
                except (GeneratorExit, asyncio.CancelledError):
                    ctx.attempts.append(
                        {"channel_model_id": cm_id, "status": "ABORTED", "latency_ms": result.latency_ms}
                    )
                    raise
                ctx.attempts.append({"channel_model_id": cm_id, "status": "SUCCESS", "latency_ms": result.latency_ms})
                await self._record_success(target, owner)
                if done_frame is not None:
                    yield done_frame
                return
        yield self._error_frame(ctx.capacity_error or "无可用上游（全部失败或熔断）")

    # ---- 内部 ----

    def _error_frame(self, message: str) -> bytes:
        payload = {"error": {"code": "UPSTREAM_ERROR", "message": message[:300]}}
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\ndata: [DONE]\n\n".encode()

    def _channel_id_for(self, target: executor.UpstreamTarget) -> str | None:
        return target.channel_id or None

    def _candidate_id_for(self, target: executor.UpstreamTarget, ctx: CallContext) -> str | None:
        return target.channel_model_id or None

    @staticmethod
    def _dimensions(target: executor.UpstreamTarget) -> list[str]:
        dimensions = []
        if target.channel_id:
            dimensions.append(f"ch:{target.channel_id}")
        if target.channel_model_id:
            dimensions.append(f"cm:{target.channel_model_id}")
        return dimensions

    async def _record_success(self, target: executor.UpstreamTarget, owner: str) -> None:
        if dimensions := self._dimensions(target):
            await self.breaker.feedback(dimensions, owner, success=True)

    async def _record_failure(self, target: executor.UpstreamTarget, result: executor.CallResult, owner: str) -> None:
        # 仅上游超时、连接错误、断流和 5xx 计入熔断，网关本地拥堵不计入。
        counts = result.error_type in ("timeout", "connect", "midstream") or result.http_status >= 500
        if counts and (dimensions := self._dimensions(target)):
            await self.breaker.feedback(dimensions, owner, success=False)


def new_request_id() -> str:
    return str(new_uuid7())


def pepper_hash(plaintext: str, pepper: str) -> str:
    return hash_api_key(plaintext, pepper)
