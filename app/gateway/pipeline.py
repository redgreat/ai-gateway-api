"""调用面编排：Key 鉴权 → 来源字段 → 关停 → 限额 → 选路 → 故障转移 → 日志。

sync 流程按最不利路径设计，全链路无数据库查询（快照 + Redis）。
"""

from __future__ import annotations

import random
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import httpx
from lunz.core import new_uuid7

from app.crypto import hash_api_key
from app.domain.enums import Endpoint
from app.domain.rules import kill_lookup_keys, rate_limit_lookup_keys
from app.errors import (
    InvalidApiKey,
    KeyTypeForbidden,
    Killed,
    ModelNotPublished,
    NoAvailableUpstream,
    RateLimitUnavailable,
)
from app.gateway import executor
from app.gateway.breaker import CircuitBreaker
from app.gateway.key_auth import KeyIdentity, authenticate_key
from app.gateway.ratelimit import RateLimiter
from app.gateway.selector import compile_candidates, weighted_pick
from app.gateway.sink import LogSink
from app.gateway.source_fields import SourceFields
from app.runtime.snapshot import SnapshotStore


class RateLimited(Exception):
    def __init__(
        self, layer: str, target_key: str, metric: str, *, window_unit: str = "", action: str = "REJECT"
    ) -> None:
        super().__init__(f"超出限额：{layer} {metric}")
        self.layer = layer
        self.target_key = target_key
        self.metric = metric
        self.window_unit = window_unit
        self.action = action


def _apply_key_overrides(rules: list[dict[str, Any]], identity: KeyIdentity) -> list[dict[str, Any]]:
    """Key 上的 rpm/tpm_override 编译为虚拟规则（req6「Key 上的单独设置只覆盖该 Key」）。

    语义：覆盖**网关默认限额**——同 (metric, MINUTE) 组合下剔除 GLOBAL_DEFAULT 命中，
    Key 规则作为独立一层并入取最严集合（系统/模块/人员等治理层规则不受 Key 覆盖影响）。
    """
    overrides = [
        ("RPM", identity.rpm_override),
        ("TPM", identity.tpm_override),
    ]
    out = list(rules)
    for metric, value in overrides:
        if not value:
            continue
        out = [
            r
            for r in out
            if not (r["metric"] == metric and r["window_unit"] == "MINUTE" and r["layer"] == "GLOBAL_DEFAULT")
        ]
        out.append(
            {
                "layer": "API",
                "target_key": f"API:{identity.key_prefix}",
                "metric": metric,
                "window_unit": "MINUTE",
                "threshold": float(value),
                "action": "REJECT",
            }
        )
    return out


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
    ext_fields: dict[str, str] | None = None  # X-GW-Ext-* 扩展字段（留痕日志 ext 列）
    alert_hits: list[dict[str, Any]] = field(default_factory=list)  # ALERT 动作限额命中（放行但落标）
    reported_user: str | None = None  # 个人 Key 上报的登录名，仅用于日志
    # 本次请求命中的限流规则（请求级状态，必须挂 ctx——pipeline 是单例，挂实例会被并发请求互相污染）
    limit_rules: list[dict[str, Any]] = field(default_factory=list)
    is_retry: bool = False
    # 计价：准入时从快照捕获的计价上下文 {price_version_id, periods}（改价版本冻结——按请求发生时版本计价）
    pricing: dict[str, Any] | None = None
    started_wall: Any = None  # 请求发生的墙钟时刻（计价时段归属），invoke 创建 ctx 时注入
    cost_status: str | None = None
    input_cost: Any = None
    output_cost: Any = None
    total_cost: Any = None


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
        client_ip: str | None = None,
    ) -> tuple[KeyIdentity, dict[str, Any]]:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise InvalidApiKey()
        plaintext = authorization[7:].strip()
        identity = authenticate_key(self.snapshot, plaintext, pepper=self.pepper, client_ip=client_ip)
        if identity.key_type == "INTERNAL_SERVICE":
            # 内部服务 Key 为二期 MCP 专用，禁止调用模型
            raise KeyTypeForbidden("内部服务 Key 不允许调用模型（仅用于内部服务/MCP 接入）")
        if identity.owner_type == "PERSONAL":
            self.apply_personal_source(source, identity)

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

    def apply_personal_source(self, source: SourceFields, identity: KeyIdentity) -> None:
        """个人 Key：上报来源字段仅留痕不采信，归属一律覆写为绑定员工（req2-U07）。

        user_login 采用员工工号（= UCS 登录名）——与对接系统上报的同一登录名合并计数，
        实现路由策略 USER 层「人」的全局限额。个人 Key 携带系统来源字段时在日志中打标。
        """
        staff = self.snapshot.staff(identity.bound_staff_id)
        if staff is not None:
            # 与提取层同口径：登录名统一小写（工号大写存储，归一后与系统上报同键合并计数）
            source.user_login = staff["zr_employee_no"].lower()
            source.user_name = staff["name"]

    async def check_limits(self, ctx: CallContext, *, est_tokens: int = 0) -> None:
        """限额判定：快照规则 + Key 级 rpm/tpm_override 覆盖（req6）。

        override 语义为「覆盖」：同指标同窗口替换快照命中规则（Key 自身定额优先于层级规则）。
        est_tokens：本次请求 token 粗估（max_tokens + 输入估算），用于 token 类准入预检（§5.6.4）。
        """
        identity = ctx.identity
        source = ctx.source
        lookup = rate_limit_lookup_keys(
            alias=ctx.alias,
            system_code=source.system_code,
            module=source.module,
            user=source.user_login,
            key_prefix=identity.key_prefix,
        )
        rules = self.snapshot.rules_for(lookup)
        rules = _apply_key_overrides(rules, identity)
        # 动作分组（req6）：ALERT 告警放行——计数照记、超限只记录不拒绝；REJECT/CIRCUIT_BREAK 强制
        enforce_rules = [r for r in rules if (r.get("action") or "REJECT") != "ALERT"]
        alert_rules = [r for r in rules if (r.get("action") or "REJECT") == "ALERT"]
        rules = enforce_rules

        def _raise(hit: dict[str, Any]) -> None:
            raise RateLimited(
                str(hit["layer"]),
                str(hit["target_key"]),
                str(hit["metric"]),
                window_unit=str(hit.get("window_unit") or ""),
                action=str(hit.get("action") or "REJECT"),
            )

        try:
            if alert_rules:
                await self._check_alert_rules(ctx, alert_rules)
            allowed, hit = await self.limiter.check_and_consume(rules)
            if not allowed and hit is not None:
                _raise(hit)
            exceeded, hit = await self.limiter.token_usage_exceeded(rules, est_tokens=est_tokens)
            if exceeded and hit is not None:
                _raise(hit)
            # COST：费用在请求结束后累加、达到阈值后的下一个请求被拒（req6），准入只查当前不带估算
            exceeded, hit = await self.limiter.usage_exceeded(rules, metrics=("COST",), est=0)
            if exceeded and hit is not None:
                _raise(hit)
        except RateLimited:
            raise
        except Exception as exc:
            # Redis 故障：限额判定不可用，显式 503 不放行（技术文档 §5.6「不静默降级」）
            raise RateLimitUnavailable() from exc
        ctx.limit_rules = rules

    async def _check_alert_rules(self, ctx: CallContext, rules: list[dict[str, Any]]) -> None:
        """ALERT 规则：计数照记（用量展示/试算需要），超限只记告警日志不拒绝。

        命中详情记入 ctx.alert_hits → 日志 ext.limit_alert（预警扫描「用量告警触达」指标数据源）。
        """
        import logging

        log = logging.getLogger("aigw.ratelimit.alert")

        def _mark(hit: dict[str, Any]) -> None:
            ctx.alert_hits.append(
                {
                    "layer": hit["layer"],
                    "target_key": hit["target_key"],
                    "metric": hit["metric"],
                    "threshold": hit["threshold"],
                    "window_unit": hit["window_unit"],
                }
            )

        allowed, hit = await self.limiter.check_and_consume(rules)
        if not allowed and hit is not None:
            _mark(hit)
            log.warning(
                "限流告警规则超限（放行）：%s %s %s>=%s/%s",
                hit["layer"],
                hit["target_key"],
                hit["metric"],
                hit["threshold"],
                hit["window_unit"],
            )
        exceeded, hit = await self.limiter.usage_exceeded(rules, metrics=("TPM", "TOKENS", "COST"), est=0)
        if exceeded and hit is not None:
            _mark(hit)
            log.warning(
                "用量告警规则超限（放行）：%s %s %s>=%s/%s",
                hit["layer"],
                hit["target_key"],
                hit["metric"],
                hit["threshold"],
                hit["window_unit"],
            )

    async def mark_trace_retry(self, ctx: CallContext) -> None:
        """同 trace_id 非首次标记 is_retry（§5.4：SET NX TTL 10 分钟，只标记不拦截）。故障静默。"""
        trace_id = ctx.source.trace_id
        if not trace_id:
            return
        key = f"{self.limiter.prefix}trace:{ctx.source.system_code}:{trace_id}"
        try:
            first = await self.limiter.redis.set(key, "1", nx=True, ex=600)
            ctx.is_retry = not bool(first)
        except Exception:  # noqa: BLE001,S110 - 标记类信息，Redis 故障不阻塞调用
            pass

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

    # ---- 计价 ----

    def compute_cost(self, ctx: CallContext, *, status: str) -> None:
        """响应后计价（结果写 ctx）。规则（原型 price-policy，行为固定）：

        - 无用量 / 上游失败 / 超时：不计费（NO_USAGE）
        - 模型未绑价格策略或策略无生效版本：NO_POLICY
        - 正常完成：PRICED；流中断 / 客户端中断等按已产出计费并标记 PENDING_REVIEW（待核对）
        计价口径：准入时捕获的版本（改价冻结）+ 请求发生时段（北京时间峰谷）。
        """
        from app.domain.pricing import compute_cost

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
            from lunz.core.timeutil import utcnow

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
        return merged or None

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
                "ext": self._merged_ext(ctx),
                "endpoint": ctx.endpoint.value,
                "is_stream": ctx.is_stream,
                "system_code": ctx.source.system_code or None,
                "module": ctx.source.module,
                "user_login": ctx.source.user_login,
                "user_name": ctx.source.user_name,
                # §5.4：未传字段记 source_missing，不以空串冒充归属
                "source_missing": [
                    f for f, v in (("module", ctx.source.module), ("user", ctx.source.user_login)) if not v
                ]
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


def estimate_request_tokens(payload: dict[str, Any]) -> int:
    """token 类限流准入预检的粗估：max_tokens（输出上限）+ 输入文本字符 / 4。

    只用于「当前用量 + 估算 > 阈值则拒」的预检，不是精确计费；无 max_tokens 时输出侧按 0。
    """
    try:
        max_out = int(payload.get("max_tokens") or payload.get("max_completion_tokens") or 0)
    except (TypeError, ValueError):
        max_out = 0
    input_chars = 0
    messages = payload.get("messages")
    if isinstance(messages, list):
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if isinstance(content, str):
                input_chars += len(content)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        input_chars += len(part["text"])
    return max_out + input_chars // 4


def new_request_id() -> str:
    return str(new_uuid7())


def pepper_hash(plaintext: str, pepper: str) -> str:
    return hash_api_key(plaintext, pepper)
