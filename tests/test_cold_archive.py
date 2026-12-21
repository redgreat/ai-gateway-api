"""P05 存储资源监控 + P06 冷数据 OSS 归档/恢复测试。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.realpg


class MemoryStorage:
    """最小 Storage 协议实现：进程内对象字典。"""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    async def put(self, *, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self.objects[key] = data
        return key

    async def get(self, *, key: str) -> bytes:
        return self.objects[key]


async def _seed_logs(dsn: str) -> None:
    from lunz.db.pool import create_pool

    now = datetime.now(UTC)
    rows = [
        (now - timedelta(days=30), "old-a"),
        (now - timedelta(days=20), "old-b"),
        (now - timedelta(days=1), "hot"),
    ]
    pool = create_pool(dsn, min_size=1, max_size=2)
    try:
        async with pool.connection() as conn, conn.transaction():
            for created_at, request_id in rows:
                await conn.execute(
                    """INSERT INTO model_call_logs (created_at, request_id, endpoint, is_stream, status)
                       VALUES (%s, %s, 'chat.completions', FALSE, 'SUCCESS')""",
                    (created_at, request_id),
                )
    finally:
        await pool.close()


async def _count_logs(dsn: str) -> int:
    from lunz.db.pool import create_pool

    pool = create_pool(dsn, min_size=1, max_size=1)
    try:
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT count(*) AS n FROM model_call_logs")
            return int((await cur.fetchone())["n"])
    finally:
        await pool.close()


class TestArchiveSettings:
    async def test_defaults(self, migrated_dsn) -> None:
        from lunz.db.pool import create_pool

        from app.services.archive_service import read_archive_settings

        pool = create_pool(migrated_dsn, min_size=1, max_size=1)
        try:
            async with pool.connection() as conn:
                cfg = await read_archive_settings(conn)
        finally:
            await pool.close()
        assert cfg == {
            "enabled": False,
            "cold_after_days": 90,
            "segment_days": 7,
            "auto_restore": True,
            "restore_ttl_hours": 24,
        }


class TestArchiveRoundtrip:
    async def test_archive_restore_rearchive(self, migrated_dsn) -> None:
        from lunz.db.pool import create_pool

        from app.services.archive_service import (
            archive_cold_segments,
            ensure_restored_for_window,
            list_archives,
            rearchive_expired_restores,
            restore_segment,
        )

        await _seed_logs(migrated_dsn)
        storage = MemoryStorage()
        pool = create_pool(migrated_dsn, min_size=1, max_size=2)
        try:
            async with pool.connection() as conn:
                cfg = {
                    "enabled": True,
                    "cold_after_days": 5,
                    "segment_days": 7,
                    "auto_restore": True,
                    "restore_ttl_hours": 1,
                }
                result = await archive_cold_segments(conn, storage, key_prefix="AIGW/test/", cfg=cfg)
                assert len(result["segments"]) == 2
                assert result["errors"] == []
                assert len(storage.objects) == 2
                archives = await list_archives(conn)
                assert len(archives) == 2
                assert all(row["state"] == "ARCHIVED" for row in archives)
                assert all(row["row_count"] == 1 for row in archives)

                # 归档段已从 hypertable 删除，仅剩热数据
                cur = await conn.execute("SELECT request_id FROM model_call_logs")
                assert [row["request_id"] for row in await cur.fetchall()] == ["hot"]

                # 按时间范围查询：自动恢复两个归档段
                now = datetime.now(UTC)
                restored = await ensure_restored_for_window(
                    conn,
                    storage,
                    time_from=now - timedelta(days=40),
                    time_to=now - timedelta(days=2),
                    enabled=True,
                    auto_restore=True,
                )
                assert len(restored) == 2
                cur = await conn.execute("SELECT request_id FROM model_call_logs ORDER BY request_id")
                assert [row["request_id"] for row in await cur.fetchall()] == ["hot", "old-a", "old-b"]

                # 手动恢复幂等：重复恢复同一段不会双份
                await restore_segment(conn, storage, archives[0])
                assert await _count_logs(migrated_dsn) == 3

                # 恢复超时后回冷：库内只留热数据，OSS 对象仍在
                await conn.execute(
                    """UPDATE call_log_archive_manifest
                       SET restored_at = now() - interval '2 hours' WHERE state = 'RESTORED'"""
                )
                re = await rearchive_expired_restores(conn, restore_ttl_hours=1)
                assert len(re["rearchived"]) == 2
                cur = await conn.execute("SELECT request_id FROM model_call_logs")
                assert [row["request_id"] for row in await cur.fetchall()] == ["hot"]
                assert len(storage.objects) == 2
        finally:
            await pool.close()

    async def test_no_time_range_skips_restore(self, migrated_dsn) -> None:
        from lunz.db.pool import create_pool

        from app.services.archive_service import ensure_restored_for_window

        await _seed_logs(migrated_dsn)
        pool = create_pool(migrated_dsn, min_size=1, max_size=1)
        try:
            async with pool.connection() as conn:
                restored = await ensure_restored_for_window(
                    conn, MemoryStorage(), time_from=None, time_to=None,
                    enabled=True, auto_restore=True,
                )
                assert restored == []
        finally:
            await pool.close()


class TestStorageMonitor:
    async def test_monitor_reports_storage_usage(self, app_client, pg_dsn, admin_token) -> None:
        await _seed_logs(pg_dsn)
        from lunz.db.pool import create_pool

        pool = create_pool(pg_dsn, min_size=1, max_size=1)
        try:
            async with pool.connection() as conn, conn.transaction():
                await conn.execute(
                    "INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000001', 'op') ON CONFLICT DO NOTHING"
                )
                await conn.execute(
                    """UPDATE sys_settings SET setting_value = '1'::jsonb
                       WHERE setting_key = 'storage.capacity_gb'"""
                )
        finally:
            await pool.close()

        resp = app_client.get(
            "/api/v1/admin/monitor/system",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        storage = resp.json()["storage"]
        assert storage["available"] is True
        assert storage["log_table_bytes"] > 0
        assert storage["capacity_bytes"] == 1024**3
        assert storage["capacity_source"] == "系统设置 storage.capacity_gb"
        assert storage["estimated_days"] is not None
        assert storage["archived_bytes"] == 0
