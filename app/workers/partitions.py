"""分区维护：预建未来 N 个月分区、清理超期分区、default 分区非空告警。"""

from __future__ import annotations

import logging
from typing import Any

from app.config import get_settings

logger = logging.getLogger("aigw.worker.partitions")


async def run_partition_maintenance() -> dict[str, Any]:
    from lunz.db.pool import create_pool

    settings = get_settings()
    ahead = settings.worker.partition_ahead_months
    retention_days = settings.worker.partition_retention_days

    result: dict[str, Any] = {"created": [], "dropped": [], "default_rows": 0}
    pool = create_pool(settings.database.dsn, min_size=1, max_size=2)
    try:
        async with pool.connection() as conn, conn.transaction():
            # 预建：当月 + 未来 ahead 个月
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
            # 现有分区清单
            cur = await conn.execute(
                """SELECT inhrelid::regclass::text AS part_name FROM pg_inherits
                   WHERE inhparent = 'model_call_logs'::regclass"""
            )
            existing = [row["part_name"] for row in await cur.fetchall()]
            result["existing"] = existing

            # 过期分区：分区上界 < now() - retention
            cur = await conn.execute(
                """
                SELECT c.relname AS part_name,
                       pg_get_expr(c.relpartbound, c.oid) AS bound_expr
                FROM pg_class c
                JOIN pg_inherits i ON i.inhrelid = c.oid
                WHERE i.inhparent = 'model_call_logs'::regclass AND c.relname <> 'model_call_logs_default'
                """
            )
            for row in await cur.fetchall():
                # bound 形如 FOR VALUES FROM ('2026-01-01') TO ('2026-02-01')；取 TO 日期粗判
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

            # default 分区行数（应为 0；非空说明分区缺失）
            cur = await conn.execute("SELECT count(*) AS n FROM model_call_logs_default")
            result["default_rows"] = (await cur.fetchone())["n"]
            if result["default_rows"]:
                logger.error("model_call_logs_default 非空（%d 行）：分区缺失！", result["default_rows"])
    finally:
        await pool.close()
    return result
