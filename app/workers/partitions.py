"""日志表维护：hypertable 模式走 TimescaleDB 保留策略；原生分区模式做手动建/删分区。

模式自动识别（查 pg_extension + timescaledb_information.hypertables）：
- hypertable：chunk 由 TimescaleDB 自动创建，过期清理由 add_retention_policy（迁移 0023 配置）
  或本 worker 的 drop_chunks 兜底完成；无需 default 分区检查。
- 原生分区（本地/测试无扩展）：沿用预建未来 N 个月 + 清理超期 + default 非空告警。
"""

from __future__ import annotations

import logging
from typing import Any

from app.config import get_settings

logger = logging.getLogger("aigw.worker.partitions")


async def _is_hypertable(conn) -> bool:
    # 先查扩展：无 TimescaleDB 时不能直接引用 timescaledb_information 视图（该 schema 不存在会解析报错）
    cur = await conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
    if await cur.fetchone() is None:
        return False
    cur = await conn.execute(
        """SELECT 1 FROM timescaledb_information.hypertables
           WHERE hypertable_name = 'model_call_logs' LIMIT 1"""
    )
    return await cur.fetchone() is not None


async def _maintain_hypertable(conn, *, retention_days: int) -> dict[str, Any]:
    """hypertable：过期 chunk 清理（保留策略已配置，此处兜底 + 观测）。"""
    result: dict[str, Any] = {"mode": "hypertable", "dropped": [], "chunks": 0}
    cur = await conn.execute(
        """SELECT count(*) AS n FROM timescaledb_information.chunks
           WHERE hypertable_name = 'model_call_logs'"""
    )
    result["chunks"] = (await cur.fetchone())["n"]
    cur = await conn.execute(
        "SELECT drop_chunks('model_call_logs', older_than => make_interval(days => %s)) AS dropped",
        (retention_days,),
    )
    row = await cur.fetchone()
    result["dropped"] = row["dropped"] if row else []
    return result


async def _maintain_native(conn, *, ahead: int, retention_days: int) -> dict[str, Any]:
    """原生分区：预建未来 N 个月 + 清理超期 + default 非空告警。"""
    result: dict[str, Any] = {"mode": "native", "created": [], "dropped": [], "default_rows": 0, "existing": []}
    cur = await conn.execute(
        """
        DO $maint$
        DECLARE
            month_start DATE;
            month_end DATE;
            part_name TEXT;
            i INT;
        BEGIN
            FOR i IN 0..%s LOOP
                month_start := date_trunc('month', now())::date + (i || ' months')::interval;
                month_end := month_start + interval '1 month';
                part_name := 'model_call_logs_y' || to_char(month_start, 'YYYY') || 'm' || lpad(extract(month from month_start)::int::text, 2, '0');
                EXECUTE format(
                    'CREATE TABLE IF NOT EXISTS %%I PARTITION OF model_call_logs FOR VALUES FROM (%%L) TO (%%L)',
                    part_name, month_start, month_end
                );
            END LOOP;
        END $maint$;
        """
        % ahead  # noqa: S608 - ahead 是 int 配置，非用户输入
    )
    cur = await conn.execute(
        """SELECT inhrelid::regclass::text AS part_name FROM pg_inherits
           WHERE inhparent = 'model_call_logs'::regclass"""
    )
    result["existing"] = [row["part_name"] for row in await cur.fetchall()]
    cur = await conn.execute(
        """
        SELECT c.relname AS part_name, pg_get_expr(c.relpartbound, c.oid) AS bound_expr
        FROM pg_class c
        JOIN pg_inherits i ON i.inhrelid = c.oid
        WHERE i.inhparent = 'model_call_logs'::regclass AND c.relname <> 'model_call_logs_default'
        """
    )
    for row in await cur.fetchall():
        bound = str(row["bound_expr"])
        try:
            to_part = bound.split("TO (")[1].split(")")[0].strip("'").split(" ")[0].strip("'")
        except IndexError:
            continue
        cur2 = await conn.execute(
            "SELECT (%s::date + interval '1 day') < (now() - make_interval(days => %s)) AS expired",
            (to_part, retention_days),
        )
        if (await cur2.fetchone())["expired"]:
            await conn.execute(f'DROP TABLE IF EXISTS "{row["part_name"]}"')  # noqa: S608 - 名字来自系统目录
            result["dropped"].append(row["part_name"])
    cur = await conn.execute("SELECT count(*) AS n FROM model_call_logs_default")
    result["default_rows"] = (await cur.fetchone())["n"]
    if result["default_rows"]:
        logger.error("model_call_logs_default 非空（%d 行）：分区缺失！", result["default_rows"])
    return result


async def run_partition_maintenance() -> dict[str, Any]:
    from lunz.db.pool import create_pool

    settings = get_settings()
    ahead = settings.worker.partition_ahead_months
    retention_days = settings.worker.partition_retention_days

    pool = create_pool(settings.database.dsn, min_size=1, max_size=2)
    try:
        async with pool.connection() as conn, conn.transaction():
            if await _is_hypertable(conn):
                return await _maintain_hypertable(conn, retention_days=retention_days)
            return await _maintain_native(conn, ahead=ahead, retention_days=retention_days)
    finally:
        await pool.close()
