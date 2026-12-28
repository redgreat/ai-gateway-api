"""单次逻辑调用共享的上下文，包含全部上游尝试与唯一结算任务。"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.domain.enums import Endpoint
from app.gateway.key_auth import KeyIdentity
from app.gateway.source_fields import SourceFields
from app.runtime.snapshot import SnapshotView


@dataclass
class CallContext:
    request_id: str
    identity: KeyIdentity
    source: SourceFields
    endpoint: Endpoint
    alias: str
    is_stream: bool
    client_ip: str | None
    snapshot: SnapshotView = field(repr=False)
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
    started_wall: datetime | None = None  # 请求发生的墙钟时刻（计价时段归属），invoke 创建 ctx 时注入
    cost_status: str | None = None
    input_cost: Decimal | None = None
    output_cost: Decimal | None = None
    total_cost: Decimal | None = None
    settlement: asyncio.Task[None] | None = field(default=None, init=False, repr=False)

    decision_trace: list[dict[str, Any]] = field(default_factory=list)

    def record_decision(self, stage: str, result: str, **details: str | int | float) -> None:
        """只记录网关生成的决策摘要，不写入请求体、密钥或上游响应。"""
        self.decision_trace.append({"stage": stage, "result": result, **details})

    capacity_error: str | None = None

    def stream_status(self) -> str:
        if self.capacity_error:
            return "GATEWAY_ERROR"
        if not self.attempts:
            return "UPSTREAM_ERROR"
        match self.attempts[-1]["status"]:
            case "SUCCESS":
                return "SUCCESS"
            case "ABORTED":
                return "CLIENT_ABORTED"
            case _:
                return "UPSTREAM_ERROR"
