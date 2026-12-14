"""选路：按修订候选快照，优先级分层、层内加权随机，过滤不可用项。"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any


@dataclass
class Candidate:
    channel_model_id: str
    channel_id: str
    upstream_model: str
    priority: int
    weight: int


def compile_candidates(revision_candidates: list[dict[str, Any]]) -> list[Candidate]:
    out = []
    for item in revision_candidates or []:
        out.append(
            Candidate(
                channel_model_id=str(item["channel_model_id"]),
                channel_id=str(item["channel_id"]),
                upstream_model=str(item["upstream_model"]),
                priority=int(item.get("priority", 0)),
                weight=max(1, int(item.get("weight", 100))),
            )
        )
    return out


def filter_available(
    candidates: list[Candidate],
    *,
    channel_ok,
    channel_model_ok,
) -> list[Candidate]:
    """过滤：渠道非 ACTIVE / 模型停用 / 熔断中的候选。"""
    return [c for c in candidates if channel_ok(c.channel_id) and channel_model_ok(c.channel_model_id)]


def weighted_pick(candidates: list[Candidate], *, rng: random.Random | None = None) -> list[Candidate]:
    """生成尝试顺序：优先级分层，同层内按权重随机排序（无放回加权抽样）。"""
    rng = rng or random.Random()  # noqa: S311 - 负载均衡加权，非加密用途
    ordered: list[Candidate] = []
    by_priority: dict[int, list[Candidate]] = {}
    for candidate in candidates:
        by_priority.setdefault(candidate.priority, []).append(candidate)
    for priority in sorted(by_priority):
        pool = list(by_priority[priority])
        while pool:
            total = sum(c.weight for c in pool)
            pick = rng.uniform(0, total)
            acc = 0.0
            chosen_index = 0
            for index, candidate in enumerate(pool):
                acc += candidate.weight
                if pick <= acc:
                    chosen_index = index
                    break
            ordered.append(pool.pop(chosen_index))
    return ordered
