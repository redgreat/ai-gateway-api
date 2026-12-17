"""维度兜底重扫：从调用日志聚合 (system, module) / (system, user) upsert 维表。

主捕获在 LogSink 写日志同事务完成（秒级）；本 worker 每 10 分钟兜底，防 sink 事务失败漏捕。
"""

from __future__ import annotations

from app.config import get_settings
from app.repositories import call_logs_repo, systems_repo


async def run_module_stats() -> dict[str, int]:
    from lunz.db.pool import create_pool

    settings = get_settings()
    window = settings.worker.module_stats_interval_minutes + 5  # 窗口比周期略宽，防漏
    pool = create_pool(settings.database.dsn, min_size=1, max_size=2)
    upserted = 0
    try:
        async with pool.connection() as conn, conn.transaction():
            rows = await call_logs_repo.aggregate_module_stats(conn, since_minutes=window)
            for row in rows:
                await systems_repo.upsert_module(conn, str(row["system_code"]), str(row["module"]))
                upserted += 1
            user_rows = await call_logs_repo.aggregate_user_stats(conn, since_minutes=window)
            for row in user_rows:
                await systems_repo.upsert_user(
                    conn, str(row["system_code"]), str(row["user_login"]), row.get("user_name")
                )
                upserted += 1
    finally:
        await pool.close()
    return {"upserted": upserted}
