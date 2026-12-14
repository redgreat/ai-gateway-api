"""SQL 小工具：JSONB 适配（psycopg3 不会自动把 dict 写成 jsonb）。"""

from __future__ import annotations

from typing import Any

from psycopg.types.json import Jsonb


def jb(value: Any) -> Jsonb | None:
    """dict/list -> Jsonb；None 原样返回。"""
    if value is None:
        return None
    return Jsonb(value)
