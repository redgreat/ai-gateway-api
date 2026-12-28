"""身份、关停、来源契约与配额。试算和实际调用共用快照匹配。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from lunz.core.errors import ApiError, BadRequest, Forbidden

from app.domain.enums import Endpoint
from app.domain.rules import kill_lookup_keys, rate_limit_lookup_keys
from app.errors import (
    InvalidApiKey,
    KeyTypeForbidden,
    Killed,
    ModelNotPublished,
    RateLimitUnavailable,
    SdkVersionTooOld,
    SourceFieldRequired,
)
from app.gateway.context import CallContext
from app.gateway.key_auth import KeyIdentity, authenticate_key
from app.gateway.ratelimit import RateLimiter
from app.gateway.source_fields import (
    SourceFields,
    enforce_application_contract,
    enforce_employee_no_format,
    extract_ext_fields,
    extract_header_attachments,
    extract_source_fields,
    sdk_version_below,
)
from app.runtime.snapshot import SnapshotStore, SnapshotView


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


def _check_system_contract(snapshot: SnapshotView, source: SourceFields) -> dict[str, Any]:
    """系统契约：登记且 ACTIVE；声明了 min_sdk_version 时上报版本必须达标（426）。"""
    system = snapshot.system(source.system_code)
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


def match_policies(
    snapshot: SnapshotView,
    *,
    alias: str = "",
    system_code: str = "",
    module: str | None = None,
    user: str | None = None,
    key_prefix: str = "",
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    fields = dict(alias=alias, system_code=system_code, module=module, user=user, key_prefix=key_prefix)
    return snapshot.kill_match(kill_lookup_keys(**fields)), snapshot.rules_for(rate_limit_lookup_keys(**fields))


class PolicyEngine:
    def __init__(self, snapshot: SnapshotStore, limiter: RateLimiter, pepper: str) -> None:
        self.snapshot = snapshot
        self.limiter = limiter
        self.pepper = pepper

    def resolve_context(
        self,
        *,
        request_id: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        endpoint: Endpoint,
        client_ip: str | None,
        started: float,
        request_start_wall: datetime,
    ) -> tuple[CallContext, dict[str, Any]]:
        # 1. 来源字段提取：格式/长度校验（必填校验待 Key 类型与系统契约明确后分支进行）
        source = extract_source_fields(headers)
        # X-GW-Ext-* 扩展字段与 X-GW-Attachments 附件元数据头（留痕性质，超限静默丢弃）
        ext_fields = extract_ext_fields(headers)
        header_attachments = extract_header_attachments(headers)
        # 2. Key 鉴权 + 别名解析（同步快照）
        alias = str(payload.get("model") or "")
        if not alias:
            raise BadRequest("model 不能为空")
        reported_user = source.user_login
        snapshot = self.snapshot.current
        identity, alias_row = self.precheck(
            snapshot=snapshot,
            authorization=headers.get("authorization"),
            source=source,
            alias=alias,
            client_ip=client_ip,
        )
        ctx = CallContext(
            request_id=request_id,
            identity=identity,
            snapshot=snapshot,
            source=source,
            endpoint=endpoint,
            alias=alias,
            is_stream=bool(payload.get("stream")),
            client_ip=client_ip,
            started=started,
            ext_fields=ext_fields,
            attachments=header_attachments or [],
            started_wall=request_start_wall,
            alias_revision_no=int(alias_row["revision"]["revision_no"]),
            reported_user=reported_user if identity.owner_type == "PERSONAL" else None,
        )
        ctx.record_decision("IDENTITY", "PASS", generation=snapshot.generation, config_version=snapshot.version)
        return ctx, alias_row

    async def admit(self, ctx: CallContext, alias_row: dict[str, Any], payload: dict[str, Any]) -> None:
        """在首次异步操作前冻结规则和价格，重试时沿用本次准入结果。"""
        source, identity = ctx.source, ctx.identity
        kill, rules = match_policies(
            ctx.snapshot,
            alias=ctx.alias,
            system_code=source.system_code,
            module=source.module,
            user=source.user_login,
            key_prefix=identity.key_prefix,
        )
        if kill:
            ctx.record_decision("KILL", "REJECT", layer=kill["hit_layer"])
            raise Killed(str(kill.get("reason") or ""), layer=kill["hit_layer"])
        ctx.record_decision("KILL", "PASS")
        # 3. 个人 Key 归属已覆写为绑定员工，其余 Key 校验系统契约
        if identity.owner_type != "PERSONAL":
            try:
                if not source.system_code:
                    raise SourceFieldRequired(["system（系统编码）"])
                if not source.sdk_version:
                    raise SourceFieldRequired(["sdk_version（SDK 版本）"])
                # 系统契约：登记/启用/SDK 最低版本
                system = _check_system_contract(ctx.snapshot, source)
                # 必传字段：按该系统契约字典多选补验 module/user/user_name/trace_id
                enforce_application_contract(source, system.get("required_fields"))
                # 工号格式：系统设置开关（快照预解析，热生效）；user 已统一小写，规则大小写不敏感
                enforce_employee_no_format(source, required=ctx.snapshot.user_employee_no_required)
            except ApiError:
                ctx.record_decision("CONTRACT", "REJECT")
                raise
            ctx.record_decision("CONTRACT", "PASS")

        ctx.limit_rules = rules
        ctx.pricing = ctx.snapshot.pricing_for_alias(alias_row)
        await self.check_limits(ctx, est_tokens=estimate_request_tokens(payload))
        await self.mark_trace_retry(ctx)

    def precheck(
        self,
        *,
        snapshot: SnapshotView,
        authorization: str | None,
        source: SourceFields,
        alias: str,
        client_ip: str | None = None,
    ) -> tuple[KeyIdentity, dict[str, Any]]:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise InvalidApiKey()
        plaintext = authorization[7:].strip()
        identity = authenticate_key(snapshot, plaintext, pepper=self.pepper, client_ip=client_ip)
        if identity.key_type == "INTERNAL_SERVICE":
            # 内部服务 Key 为二期 MCP 专用，禁止调用模型
            raise KeyTypeForbidden("内部服务 Key 不允许调用模型（仅用于内部服务/MCP 接入）")
        if identity.owner_type == "PERSONAL":
            self.apply_personal_source(snapshot, source, identity)

        alias_row = snapshot.alias(alias)
        if alias_row is None:
            raise ModelNotPublished(f"模型 {alias} 未发布或不存在")

        return identity, alias_row

    @staticmethod
    def apply_personal_source(snapshot: SnapshotView, source: SourceFields, identity: KeyIdentity) -> None:
        """个人 Key：上报来源字段仅留痕不采信，归属一律覆写为绑定员工（req2-U07）。

        user_login 采用员工工号（= UCS 登录名）——与对接系统上报的同一登录名合并计数，
        实现路由策略 USER 层「人」的全局限额。个人 Key 携带系统来源字段时在日志中打标。
        """
        staff = snapshot.staff(identity.bound_staff_id)
        if staff is not None:
            # 与提取层同口径：登录名统一小写（工号大写存储，归一后与系统上报同键合并计数）
            source.user_login = staff["zr_employee_no"].lower()
            source.user_name = staff["name"]

    async def check_limits(self, ctx: CallContext, *, est_tokens: int = 0) -> None:
        """限额判定：快照规则（req6）。

        est_tokens：本次请求 token 粗估（max_tokens + 输入估算），用于 token 类准入预检（§5.6.4）。
        """
        rules = [r for r in ctx.limit_rules if r.get("action") != "ALERT"]
        alerts = [r for r in ctx.limit_rules if r.get("action") == "ALERT"]
        stage = "ALERT"
        try:
            if alerts:
                await self._check_alert_rules(ctx, alerts)
                if not ctx.alert_hits:
                    ctx.record_decision(stage, "PASS")
            # 先做只读预检，避免因 Token 或费用超限而白扣请求次数。
            for stage, metrics in (("TOKEN", ("TPM", "TOKENS")), ("COST", ("COST",)), ("REQUEST", ("RPM", "REQUESTS"))):
                applicable = [r for r in rules if r["metric"] in metrics]
                if not applicable:
                    continue
                if stage == "REQUEST":
                    allowed, hit = await self.limiter.check_and_consume(applicable)
                else:
                    exceeded, hit = await self.limiter.usage_exceeded(
                        applicable, metrics=metrics, est=est_tokens if stage == "TOKEN" else 0
                    )
                    allowed = not exceeded
                if allowed:
                    ctx.record_decision(stage, "PASS", count=len(applicable))
                    continue
                if hit is None:
                    raise RateLimitUnavailable()
                action = str(hit.get("action") or "REJECT")
                ctx.record_decision(
                    stage,
                    "REJECT",
                    layer=hit["layer"],
                    metric=hit["metric"],
                    window_unit=hit["window_unit"],
                    threshold=float(hit["threshold"]),
                    usage=hit["usage"],
                    action=action,
                    **({"estimate": est_tokens} if stage == "TOKEN" else {}),
                )
                raise RateLimited(
                    hit["layer"], hit["target_key"], hit["metric"], window_unit=hit["window_unit"], action=action
                )
        except RateLimited:
            raise
        except Exception as exc:
            # Redis 故障：限额判定不可用，显式 503 不放行（技术文档 §5.6「不静默降级」）
            ctx.record_decision(stage, "ERROR")
            raise RateLimitUnavailable() from exc

    async def _check_alert_rules(self, ctx: CallContext, rules: list[dict[str, Any]]) -> None:
        """ALERT 规则：计数照记（用量展示/试算需要），超限只记告警日志不拒绝。

        命中详情记入 ctx.alert_hits → 日志 ext.limit_alert（预警扫描「用量告警触达」指标数据源）。
        """

        for hit in await self.limiter.alert_hits(rules):
            ctx.record_decision(
                "ALERT",
                "WARN",
                usage=hit["usage"],
                layer=hit["layer"],
                metric=hit["metric"],
                window_unit=hit["window_unit"],
                threshold=float(hit["threshold"]),
            )
            ctx.alert_hits.append(
                {
                    "layer": hit["layer"],
                    "target_key": hit["target_key"],
                    "metric": hit["metric"],
                    # 快照规则阈值为 NUMERIC 列，读出是 Decimal——须转 float，
                    # 否则 ext 走 JSONB 时 json.dumps 抛 TypeError，整条日志入库失败
                    "threshold": float(hit["threshold"]),
                    "window_unit": hit["window_unit"],
                }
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
