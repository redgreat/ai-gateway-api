"""错误提示用的文本小工具。"""

from __future__ import annotations

from collections.abc import Sequence


def join_names(names: Sequence[str], limit: int = 10) -> str:
    """把名称列表拼成「a、b、c」；超过 limit 个时截断并标注总数（避免错误信息过长）。"""
    shown = "、".join(names[:limit])
    if len(names) > limit:
        return f"{shown} 等共 {len(names)} 个"
    return shown
