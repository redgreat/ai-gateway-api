"""概览统计响应模型。"""

from __future__ import annotations

from app.api.schemas.common import ApiModel


class StatsOverview(ApiModel):
    """时间窗内调用概览。"""

    hours: int = 0
    total: int = 0
    success: int = 0
    failed: int = 0
    rejected: int = 0
    success_rate: float | None = None
    total_tokens: int = 0
    avg_latency_ms: float | None = None
    total_cost: float = 0.0
    cost_pending_review: int = 0


class TrendBucket(ApiModel):
    """趋势桶。"""

    bucket: str
    total: int
    success: int
    failed: int
    rejected: int
    total_tokens: int


class StatsTrend(ApiModel):
    """调用量趋势。"""

    hours: int
    bucket_secs: int
    items: list[TrendBucket]


class CostRow(ApiModel):
    """成本分维度聚合行。"""

    dim_value: str | None = None
    calls: int
    success_calls: int
    total_tokens: int
    input_cost: float
    output_cost: float
    total_cost: float
    pending_review: int


class StatsCost(ApiModel):
    """成本分维度聚合。"""

    hours: int
    dim: str
    items: list[CostRow]
