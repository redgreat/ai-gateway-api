"""价格策略响应模型。"""

from __future__ import annotations

from datetime import datetime

from app.api.schemas.common import ApiModel


class PricePeriod(ApiModel):
    """计价时段。"""

    day_type: str
    start_min: int
    end_min: int
    input_price: float
    output_price: float


class PricePolicyListItem(ApiModel):
    """价格策略列表行（v_price_policy_list）。"""

    id: str
    name: str
    status: str
    current_version_id: str | None = None
    remark: str | None = None
    version: int
    created_at: datetime
    updated_at: datetime
    current_version_no: int | None = None
    model_count: int
    created_by_name: str | None = None


class PricePolicy(ApiModel):
    """价格策略主记录。"""

    id: str
    name: str
    status: str
    current_version_id: str | None = None
    remark: str | None = None
    version: int
    created_at: datetime
    created_by_id: str | None = None
    updated_at: datetime
    updated_by_id: str | None = None


class PricePolicyVersion(ApiModel):
    """价格策略版本（时段网格）。"""

    id: str
    policy_id: str
    version_no: int
    periods: list[PricePeriod]
    created_at: datetime
    created_by_id: str | None = None


class PricePolicyDetail(PricePolicy):
    """价格策略详情：主记录 + 当前时段 + 版本列表。"""

    periods: list[PricePeriod]
    current_version_no: int | None = None
    versions: list[PricePolicyVersion]
    model_count: int | None = None


class PriceOption(ApiModel):
    """已发布策略下拉项。"""

    id: str
    name: str
