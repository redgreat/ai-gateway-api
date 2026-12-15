"""概览统计数据访问：调用库内可编程对象（DBFirst）。

口径由 fn_getstatsbysince / fn_getcalltrendbysince 在库内单扫描聚合，
避免把大量日志行拉到应用层。
"""

from __future__ import annotations

from typing import Any

from lunz.db.pool import DictConnection


async def overview(conn: DictConnection, hours: int) -> dict[str, Any]:
    """按起始时间聚合调用量/成功率/token/延迟（fn_getstatsbysince）。"""
    cur = await conn.execute(
        "SELECT * FROM fn_getstatsbysince(now() - make_interval(hours => %s))",
        (hours,),
    )
    row = await cur.fetchone()
    if row is None:
        return {}
    total = int(row["total"])
    success = int(row["success"])
    return {
        "hours": hours,
        "total": total,
        "success": success,
        "failed": int(row["failed"]),
        "rejected": int(row["rejected"]),
        "success_rate": round(success / total, 4) if total else None,
        "total_tokens": int(row["total_tokens"]),
        "avg_latency_ms": float(row["avg_latency_ms"]) if row["avg_latency_ms"] is not None else None,
        "total_cost": float(row["total_cost"]) if row["total_cost"] is not None else 0.0,
        "cost_pending_review": int(row["cost_pending_review"]),
    }


async def cost_by_dim(conn: DictConnection, hours: int, dim: str) -> list[dict[str, Any]]:
    """成本分维度聚合（fn_getcostbydim）。dim ∈ system/alias/user/key/module。"""
    if dim not in ("system", "alias", "user", "key", "module"):
        dim = "system"
    cur = await conn.execute(
        "SELECT * FROM fn_getcostbydim(now() - make_interval(hours => %s), %s)",
        (hours, dim),
    )
    rows = await cur.fetchall()
    return [
        {
            "dim_value": row["dim_value"],
            "calls": int(row["calls"]),
            "success_calls": int(row["success_calls"]),
            "total_tokens": int(row["total_tokens"]),
            "input_cost": float(row["input_cost"]),
            "output_cost": float(row["output_cost"]),
            "total_cost": float(row["total_cost"]),
            "pending_review": int(row["pending_review"]),
        }
        for row in rows
    ]


async def trend(conn: DictConnection, hours: int, bucket_secs: int) -> list[dict[str, Any]]:
    """按桶宽聚合调用量趋势，空桶补零（fn_getcalltrendbysince）。"""
    cur = await conn.execute(
        "SELECT * FROM fn_getcalltrendbysince(now() - make_interval(hours => %s), %s)",
        (hours, bucket_secs),
    )
    rows = await cur.fetchall()
    return [
        {
            "bucket": row["bucket"].isoformat(),
            "total": int(row["total"]),
            "success": int(row["success"]),
            "failed": int(row["failed"]),
            "rejected": int(row["rejected"]),
            "total_tokens": int(row["total_tokens"]),
        }
        for row in rows
    ]
