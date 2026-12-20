"""日志表保留期维护：从 sys_settings 读取各类日志保留天数，统一清理。

保留天数设置（sys_settings，number，默认 0）：
- log_retention.model_call_logs_days      模型调用日志
- log_retention.admin_operation_logs_days 后台操作日志
- log_retention.alert_send_logs_days      预警发送日志
- log_retention.sys_procedurelog_days     系统过程日志
0 或负数=永久保留（跳过清理）；正数=保留 N 天。

model_call_logs 有两种存储形态，自动识别：
- hypertable（有 TimescaleDB 扩展）：chunk 自动创建，过期用 drop_chunks。
- 原生分区（本地/测试无扩展）：预建未来 N 个月 + 清理超期分区 + default 非空告警。

其余 3 类为普通表：DELETE WHERE created_at < now() - 保留天数。
worker 是独立进程（不走调用面快照），每日周期任务直接读 sys_settings 最新值，
设置变更后下一个清理周期生效（批量任务，非调用热路径）。
"""

from __future__ import annotations

import logging
from typing import Any

from lunz.db.pool import create_pool

from app.config import get_settings
from app.repositories.settings_repo import find_by_key

logger = logging.getLogger("aigw.worker.partitions")

# 设置项 key -> 日志表
_RETENTION_SETTINGS: dict[str, str] = {
    "log_retention.model_call_logs_days": "model_call_logs",
    "log_retention.admin_operation_logs_days": "admin_operation_logs",
    "log_retention.alert_send_logs_days": "alert_send_logs",
    "log_retention.sys_procedurelog_days": "sys_procedurelog",
}


async def _read_retention_days(conn) -> dict[str, int]:
    """从 sys_settings 读 4 类日志保留天数；缺失/非法按 0（永久）处理。"""
    result: dict[str, int] = {}
    for key, table in _RETENTION_SETTINGS.items():
        row = await find_by_key(conn, key)
        raw = row["setting_value"] if row else 0
        try:
            days = int(raw)
        except (TypeError, ValueError):
            logger.warning("设置 %s 值非法（%r），按永久保留处理", key, raw)
            days = 0
        result[table] = max(0, days)
    return result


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
    """hypertable：过期 chunk 清理（保留策略已在 0025 撤销，统一由本任务按设置清理）。"""
    result: dict[str, Any] = {"mode": "hypertable", "dropped": [], "chunks": 0, "retention_days": retention_days}
    cur = await conn.execute(
        """SELECT count(*) AS n FROM timescaledb_information.chunks
           WHERE hypertable_name = 'model_call_logs'"""
    )
    result["chunks"] = (await cur.fetchone())["n"]
    if retention_days <= 0:
        return result
    cur = await conn.execute(
        "SELECT drop_chunks('model_call_logs', older_than => make_interval(days => %s)) AS dropped",
        (retention_days,),
    )
    row = await cur.fetchone()
    result["dropped"] = row["dropped"] if row else []
    return result


async def _maintain_native(conn, *, ahead: int, retention_days: int) -> dict[str, Any]:
    """原生分区：预建未来 N 个月 + 清理超期 + default 非空告警。"""
    result: dict[str, Any] = {
        "mode": "native",
        "created": [],
        "dropped": [],
        "default_rows": 0,
        "existing": [],
        "retention_days": retention_days,
    }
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
    if retention_days > 0:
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


async def _purge_plain_table(conn, table: str, retention_days: int) -> int:
    """普通日志表按 created_at 清理；返回删除行数。0=永久跳过。"""
    if retention_days <= 0:
        return 0
    cur = await conn.execute(
        f"DELETE FROM {table} WHERE created_at < now() - make_interval(days => %s)",  # noqa: S608 - table 来自常量映射
        (retention_days,),
    )
    return cur.rowcount or 0


async def run_partition_maintenance() -> dict[str, Any]:
    settings = get_settings()
    ahead = settings.worker.partition_ahead_months

    pool = create_pool(settings.database.dsn, min_size=1, max_size=2)
    try:
        async with pool.connection() as conn, conn.transaction():
            retention = await _read_retention_days(conn)
            # 冷数据归档开启时，调用日志由 archive worker 备份后才删；本任务不能再 drop_chunks，
            # 否则 OSS 还没备份就把数据丢了。其他 3 类日志仍按保留天数清理。
            archive_row = await find_by_key(conn, "archive.enabled")
            archive_enabled = str(archive_row["setting_value"]).lower() in ("true", "1", "yes") if archive_row else False
            call_log_retention = 0 if archive_enabled else retention["model_call_logs"]
            if await _is_hypertable(conn):
                result = await _maintain_hypertable(
                    conn, retention_days=call_log_retention
                )
            else:
                result = await _maintain_native(
                    conn, ahead=ahead, retention_days=call_log_retention
                )
            result["retention"] = retention
            result["archive_enabled"] = archive_enabled
            result["purged"] = {}
            for table in ("admin_operation_logs", "alert_send_logs", "sys_procedurelog"):
                result["purged"][table] = await _purge_plain_table(
                    conn, table, retention[table]
                )
            return result
    finally:
        await pool.close()
