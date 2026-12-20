"""日志保留期测试：默认永久、按设置清理、两种存储形态分支。"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from conftest import apply_test_env

pytestmark = pytest.mark.realpg


@pytest.fixture()
async def retention_env(pg_dsn, monkeypatch):
    apply_test_env(pg_dsn, monkeypatch)
    from app.config import reset_settings_cache

    reset_settings_cache()
    from lunz.db.migrate import upgrade_on_startup

    await upgrade_on_startup(pg_dsn, script_location="db/migrations")
    yield pg_dsn
    reset_settings_cache()


async def _seed_old_logs(pg_dsn) -> None:
    """造 3 类普通日志：各一条 100 天前 + 一条 1 天前。"""
    from lunz.db.pool import create_pool

    pool = create_pool(pg_dsn, min_size=1, max_size=2)
    try:
        async with pool.connection() as conn, conn.transaction():
            await conn.execute(
                """INSERT INTO admin_operation_logs (staff_id, action, created_at) VALUES
                   ('S0000000001', 'old', now() - interval '100 days'),
                   ('S0000000001', 'new', now() - interval '1 day')"""
            )
            await conn.execute(
                """INSERT INTO alert_send_logs
                   (sender_name, channel_type, alert_type, content, status, created_at) VALUES
                   ('old', 'WECOM_GROUP', 'TEST_SEND', 'x', 'SUCCESS', now() - interval '100 days'),
                   ('new', 'WECOM_GROUP', 'TEST_SEND', 'x', 'SUCCESS', now() - interval '1 day')"""
            )
            await conn.execute(
                """INSERT INTO sys_procedurelog (procname, is_success, created_at) VALUES
                   ('old', TRUE, now() - interval '100 days'),
                   ('new', TRUE, now() - interval '1 day')"""
            )
    finally:
        await pool.close()


async def _count(pg_dsn, table: str) -> int:
    from lunz.db.pool import create_pool

    pool = create_pool(pg_dsn, min_size=1, max_size=1)
    try:
        async with pool.connection() as conn:
            cur = await conn.execute(f"SELECT count(*) AS n FROM {table}")  # noqa: S608 - 测试内常量表名
            return (await cur.fetchone())["n"]
    finally:
        await pool.close()


async def _set_retention(pg_dsn, key: str, days: int) -> None:
    from lunz.db.pool import create_pool

    pool = create_pool(pg_dsn, min_size=1, max_size=1)
    try:
        async with pool.connection() as conn, conn.transaction():
            await conn.execute(
                "UPDATE sys_settings SET setting_value = %s::jsonb WHERE setting_key = %s",
                (str(days), key),
            )
    finally:
        await pool.close()


class TestLogRetentionDefaults:
    async def test_default_is_permanent_no_purge(self, retention_env) -> None:
        """迁移 seed 后 4 项默认 0，旧日志不被清理。"""
        from app.workers.partitions import run_partition_maintenance

        await _seed_old_logs(retention_env)
        result = await run_partition_maintenance()

        assert result["retention"] == {
            "model_call_logs": 0,
            "admin_operation_logs": 0,
            "alert_send_logs": 0,
            "sys_procedurelog": 0,
        }
        assert all(n == 0 for n in result["purged"].values())
        assert await _count(retention_env, "admin_operation_logs") == 2
        assert await _count(retention_env, "alert_send_logs") == 2
        assert await _count(retention_env, "sys_procedurelog") == 2

    async def test_set_days_purges_only_that_table(self, retention_env) -> None:
        """只给后台操作日志设 30 天：该表旧记录被删，其余表不受影响。"""
        from app.workers.partitions import run_partition_maintenance

        await _seed_old_logs(retention_env)
        await _set_retention(retention_env, "log_retention.admin_operation_logs_days", 30)
        result = await run_partition_maintenance()

        assert result["purged"]["admin_operation_logs"] == 1
        assert result["purged"]["alert_send_logs"] == 0
        assert result["purged"]["sys_procedurelog"] == 0
        # 旧记录删除、新记录保留
        from lunz.db.pool import create_pool

        pool = create_pool(retention_env, min_size=1, max_size=1)
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT action FROM admin_operation_logs")
            assert [r["action"] for r in await cur.fetchall()] == ["new"]
        await pool.close()
        assert await _count(retention_env, "alert_send_logs") == 2
        assert await _count(retention_env, "sys_procedurelog") == 2

    async def test_negative_days_treated_as_permanent(self, retention_env) -> None:
        """负数按永久处理，不清理。"""
        from app.workers.partitions import run_partition_maintenance

        await _seed_old_logs(retention_env)
        await _set_retention(retention_env, "log_retention.alert_send_logs_days", -1)
        await run_partition_maintenance()
        assert await _count(retention_env, "alert_send_logs") == 2


class TestHypertableBranch:
    async def test_permanent_skips_drop_chunks(self) -> None:
        """保留 0：hypertable 分支不调用 drop_chunks。"""
        from app.workers.partitions import _maintain_hypertable

        conn = MagicMock()
        count_cur = AsyncMock()
        count_cur.fetchone.return_value = {"n": 3}
        drop_cur = AsyncMock()
        conn.execute = AsyncMock(side_effect=[count_cur, drop_cur])

        result = await _maintain_hypertable(conn, retention_days=0)
        assert result["dropped"] == []
        assert result["chunks"] == 3
        assert conn.execute.await_count == 1  # 只查 chunk 数，未调 drop_chunks

    async def test_days_calls_drop_chunks(self) -> None:
        """保留 30 天：hypertable 分支调用 drop_chunks。"""
        from app.workers.partitions import _maintain_hypertable

        conn = MagicMock()
        count_cur = AsyncMock()
        count_cur.fetchone.return_value = {"n": 5}
        drop_cur = AsyncMock()
        drop_cur.fetchone.return_value = {"dropped": ["_hyper_1_1_chunk"]}
        conn.execute = AsyncMock(side_effect=[count_cur, drop_cur])

        result = await _maintain_hypertable(conn, retention_days=30)
        assert result["dropped"] == ["_hyper_1_1_chunk"]
        assert conn.execute.await_count == 2
        sql = conn.execute.await_args_list[1].args[0]
        assert "drop_chunks" in sql
