"""价格策略领域逻辑：时段网格校验、命中解析、成本计算。

时段网格结构（price_policy_versions.periods）：
    [{"day_type": "ALL|WORKDAY|WEEKEND", "start_min": 0, "end_min": 480,
      "input_price": 10.0, "output_price": 30.0}]

- start/end：北京时间自午夜起分钟数，左闭右开；end_min 必须大于 start_min，全日为 0-1440
- 每个日类型独立校验：无重叠、无空档覆盖 [0, 1440)
- 命中解析：WORKDAY（周一至周五）/ WEEKEND（周六周日）优先于 ALL（兜底）
- 单价单位：元 / 百万 Token；HOLIDAY 需节假日日历，本期不支持（结构预留）
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from lunz.core.errors import ValidationFailed

CN_TZ = ZoneInfo("Asia/Shanghai")
DAY_TYPES = ("ALL", "WORKDAY", "WEEKEND")
FULL_DAY = 1440


def validate_periods(periods: Any) -> list[dict[str, Any]]:
    """校验并规范化时段网格。非法抛 ValidationFailed（fields 指明行号）。"""
    if not isinstance(periods, list) or not periods:
        raise ValidationFailed(fields={"periods": "时段网格不能为空"})
    by_type: dict[str, list[dict[str, Any]]] = {}
    out: list[dict[str, Any]] = []
    for index, raw in enumerate(periods):
        where = f"periods[{index}]"
        if not isinstance(raw, dict):
            raise ValidationFailed(fields={where: "必须是对象"})
        day_type = str(raw.get("day_type") or "")
        if day_type not in DAY_TYPES:
            raise ValidationFailed(fields={where: f"day_type 必须是 {'/'.join(DAY_TYPES)}"})
        try:
            start_min = int(raw["start_min"])
            end_min = int(raw["end_min"])
            input_price = Decimal(str(raw["input_price"]))
            output_price = Decimal(str(raw["output_price"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationFailed(fields={where: "start_min/end_min/input_price/output_price 必填且为数字"}) from exc
        if not (0 <= start_min < end_min <= FULL_DAY):
            raise ValidationFailed(fields={where: "须满足 0 <= start_min < end_min <= 1440"})
        if input_price < 0 or output_price < 0:
            raise ValidationFailed(fields={where: "单价不能为负"})
        row = {
            "day_type": day_type,
            "start_min": start_min,
            "end_min": end_min,
            "input_price": float(input_price),
            "output_price": float(output_price),
        }
        by_type.setdefault(day_type, []).append(row)
        out.append(row)

    for day_type, rows in by_type.items():
        rows.sort(key=lambda item: item["start_min"])
        cursor = 0
        for row in rows:
            if row["start_min"] != cursor:
                raise ValidationFailed(
                    fields={"periods": f"{day_type} 时段须无重叠无空档覆盖 0:00-24:00（{cursor} 分钟后断开）"}
                )
            cursor = row["end_min"]
        if cursor != FULL_DAY:
            raise ValidationFailed(fields={"periods": f"{day_type} 时段未覆盖到 24:00"})
    # 按 start_min 排序输出，便于阅读与快照使用
    return sorted(out, key=lambda item: (item["day_type"], item["start_min"]))


def day_type_of(moment: datetime) -> str:
    """北京时间日类型：周一~周五 WORKDAY，周六日 WEEKEND。"""
    return "WORKDAY" if moment.weekday() < 5 else "WEEKEND"


def resolve_period(periods: list[dict[str, Any]], moment: datetime) -> dict[str, Any] | None:
    """命中当时刻的时段行：工作日/周末优先，ALL 兜底。"""
    local = moment.astimezone(CN_TZ)
    minute = local.hour * 60 + local.minute
    preferred = day_type_of(local)
    fallback: dict[str, Any] | None = None
    for row in periods:
        if not (row["start_min"] <= minute < row["end_min"]):
            continue
        if row["day_type"] == preferred:
            return row
        if row["day_type"] == "ALL":
            fallback = row
    return fallback


def compute_cost(
    periods: list[dict[str, Any]],
    moment: datetime,
    *,
    prompt_tokens: int,
    completion_tokens: int,
) -> tuple[Decimal, Decimal, Decimal] | None:
    """按命中时段单价折算成本（元/百万Token）。返回 (input_cost, output_cost, total)；无命中 None。"""
    row = resolve_period(periods, moment)
    if row is None:
        return None
    million = Decimal(1_000_000)
    input_cost = (Decimal(prompt_tokens) / million * Decimal(str(row["input_price"]))).quantize(Decimal("0.00000001"))
    output_cost = (Decimal(completion_tokens) / million * Decimal(str(row["output_price"]))).quantize(
        Decimal("0.00000001")
    )
    return input_cost, output_cost, input_cost + output_cost
