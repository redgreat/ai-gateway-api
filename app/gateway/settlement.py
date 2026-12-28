"""请求级结算。重试共享上下文，流断开后仍完成补记和日志入队。"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from lunz.core.timeutil import utcnow

from app.domain.pricing import compute_cost
from app.gateway.context import CallContext
from app.gateway.ratelimit import RateLimiter
from app.gateway.sink import LogSink

logger = logging.getLogger("aigw.settlement")


class Settlement:
    def __init__(self, limiter: RateLimiter, sink: LogSink) -> None:
        self.limiter = limiter
        self.sink = sink
        self._pending: set[asyncio.Task[None]] = set()

    async def finish(
        self,
        ctx: CallContext,
        status: str,
        *,
        http_status: int | None = None,
        error_code: str = "",
        error_message: str = "",
    ) -> None:
        # 首次注册到挂起前没有 await，同一上下文的并发收尾共享结果。
        if ctx.settlement is None:
            task = asyncio.create_task(self._settle(ctx, status, http_status, error_code, error_message))
            ctx.settlement = task
            self._pending.add(task)
            task.add_done_callback(self._pending.discard)
        await asyncio.shield(ctx.settlement)

    async def drain(self) -> None:
        if self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)

    async def _settle(
        self, ctx: CallContext, status: str, http_status: int | None, error_code: str, error_message: str
    ) -> None:
        ctx.record_decision("RESULT", status, count=len(ctx.attempts))
        try:
            self.compute_cost(ctx, status=status)
        except Exception:
            ctx.record_decision("PRICE", "ERROR")
            logger.exception("计价失败 request_id=%s", ctx.request_id)
            ctx.cost_status = "PENDING_REVIEW"
        ctx.record_decision("SETTLE", ctx.cost_status or "NO_USAGE")
        row = self.log_row(
            ctx, status=status, http_status=http_status, error_code=error_code, error_message=error_message
        )
        event = await self.sink.stage(row, ctx.limit_rules if ctx.usage else [])
        if ctx.usage:
            try:
                async with asyncio.timeout(2):
                    await self.limiter.record_post_usage(
                        ctx.limit_rules,
                        tokens=ctx.usage.get("total_tokens", 0),
                        cost=float(ctx.total_cost or 0),
                        event_id=row["ext"]["settlement_id"],
                        occurred_at=row["created_at"].timestamp(),
                    )
                event.usage_done = True
            except Exception as exc:
                ctx.record_decision("USAGE", "ERROR")
                logger.warning("用量补记失败 request_id=%s error=%s", ctx.request_id, type(exc).__name__)
        await self.sink.submit(event)

    def compute_cost(self, ctx: CallContext, *, status: str) -> None:
        """响应后计价（结果写 ctx）。规则（原型 price-policy，行为固定）：

        - 无用量 / 上游失败 / 超时：不计费（NO_USAGE）
        - 模型未绑价格策略或策略无生效版本：NO_POLICY
        - 正常完成：PRICED；流中断 / 客户端中断等按已产出计费并标记 PENDING_REVIEW（待核对）
        计价口径：准入时捕获的版本（改价冻结）+ 请求发生时段（北京时间峰谷）。
        """
        prompt = int(ctx.usage.get("prompt_tokens") or 0)
        completion = int(ctx.usage.get("completion_tokens") or 0)
        if prompt + completion <= 0:
            ctx.cost_status = "NO_USAGE" if status in ("SUCCESS", "CLIENT_ABORTED") else None
            return
        if ctx.pricing is None:
            ctx.cost_status = "NO_POLICY"
            return
        moment = ctx.started_wall
        if moment is None:
            moment = utcnow()
        result = compute_cost(
            ctx.pricing["periods"],
            moment,
            prompt_tokens=prompt,
            completion_tokens=completion,
        )
        if result is None:
            ctx.cost_status = "NO_POLICY"
            return
        ctx.input_cost, ctx.output_cost, ctx.total_cost = result
        # 估算用量（ESTIMATED）与中断都按已产出计费但标记待核对（schema 注释口径：ESTIMATED/MISSING 界面显示待核对）
        if status == "SUCCESS" and ctx.usage_source == "UPSTREAM":
            ctx.cost_status = "PRICED"
        else:
            ctx.cost_status = "PENDING_REVIEW"

    # ---- 日志 ----

    @staticmethod
    def _merged_ext(ctx: CallContext) -> dict[str, Any] | None:
        """ext 列合并：X-GW-Ext-* 留痕 + 网关打标。

        personal_key_system：个人 Key 携带系统来源字段（滥用信号——个人 Key 本应客户端直调，
        带 system 说明可能被接进了系统侧链路）。滥用占比 worker 按此键统计。
        """
        merged = dict(ctx.ext_fields or {})
        if ctx.identity.owner_type == "PERSONAL" and ctx.source.system_code:
            merged["personal_key_system"] = ctx.source.system_code

        if ctx.identity.owner_type == "PERSONAL":
            if ctx.reported_user and ctx.reported_user != ctx.source.user_login:
                merged["reported_user"] = ctx.reported_user
            if ctx.source.module:
                merged["reported_module"] = ctx.source.module
        if ctx.alert_hits:
            merged["limit_alert"] = ctx.alert_hits
        merged["decision_trace"] = ctx.decision_trace
        return merged

    def log_row(
        self,
        ctx: CallContext,
        *,
        status: str,
        http_status: int | None = None,
        error_code: str = "",
        error_message: str = "",
        reject_layer: str = "",
    ) -> dict[str, Any]:
        finished = utcnow()
        latency_ms = int((time.perf_counter() - ctx.started) * 1000)
        return {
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
            "ext": self._merged_ext(ctx),
            "endpoint": ctx.endpoint.value,
            "is_stream": ctx.is_stream,
            "system_code": ctx.source.system_code or None,
            "module": ctx.source.module,
            "user_login": ctx.source.user_login,
            "user_name": ctx.source.user_name,
            # §5.4：未传字段记 source_missing，不以空串冒充归属
            "source_missing": [f for f, v in (("module", ctx.source.module), ("user", ctx.source.user_login)) if not v]
            or None,
            "trace_id": ctx.source.trace_id,
            "is_retry": ctx.is_retry or None,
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
            "price_version_id": (ctx.pricing or {}).get("price_version_id")
            if ctx.cost_status in ("PRICED", "PENDING_REVIEW")
            else None,
            "input_cost": ctx.input_cost,
            "output_cost": ctx.output_cost,
            "total_cost": ctx.total_cost,
            "cost_status": ctx.cost_status,
            "latency_ms": latency_ms,
            "ttft_ms": ctx.ttft_ms,
        }
