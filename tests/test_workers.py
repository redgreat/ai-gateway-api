"""worker 任务测试：分区维护、模块统计、渠道探测（真库 + respx）。"""

from __future__ import annotations

import pytest
import respx
from conftest import apply_test_env
from httpx import Response

pytestmark = pytest.mark.realpg


@pytest.fixture()
async def worker_env(pg_dsn, monkeypatch):
    """worker 任务用 get_settings() 读环境；设置后跑迁移。"""
    apply_test_env(pg_dsn, monkeypatch)
    from app.config import reset_settings_cache

    reset_settings_cache()
    from lunz.db.migrate import upgrade_on_startup

    await upgrade_on_startup(pg_dsn, script_location="db/migrations")
    yield pg_dsn
    reset_settings_cache()


class TestPartitionMaintenance:
    async def test_creates_future_partitions(self, worker_env) -> None:
        from app.workers.partitions import run_partition_maintenance

        result = await run_partition_maintenance()
        assert result["default_rows"] == 0
        assert "model_call_logs_default" in result["existing"]
        # 至少 5 个普通分区（迁移预建）+ default
        monthly = [p for p in result["existing"] if p != "model_call_logs_default"]
        assert len(monthly) >= 3

    async def test_idempotent(self, worker_env) -> None:
        from app.workers.partitions import run_partition_maintenance

        first = await run_partition_maintenance()
        second = await run_partition_maintenance()
        assert second["dropped"] == []
        assert len(second["existing"]) == len(first["existing"])


class TestModuleStats:
    async def test_upserts_modules_from_logs(self, worker_env) -> None:
        # 造两条调用日志
        import uuid

        from lunz.core.timeutil import utcnow
        from lunz.db.pool import create_pool

        pool = create_pool(worker_env, min_size=1, max_size=2)
        async with pool.connection() as conn, conn.transaction():
            from app.repositories import call_logs_repo

            rows = []
            for i in range(2):
                rows.append(
                    {
                        "created_at": utcnow(),
                        "request_id": str(uuid.uuid4()),
                        "endpoint": "chat.completions",
                        "is_stream": False,
                        "status": "SUCCESS",
                        "system_code": "crm",
                        "module": f"mod_{i}",
                        "user_login": "u1",
                    }
                )
            await call_logs_repo.insert_logs_batch(conn, rows)
        await pool.close()

        from app.workers.modules import run_module_stats

        result = await run_module_stats()
        assert result["upserted"] >= 2

        pool = create_pool(worker_env, min_size=1, max_size=2)
        async with pool.connection() as conn:
            from app.repositories import systems_repo

            modules = await systems_repo.list_modules(conn, "crm")
            names = {m["module"] for m in modules}
            assert {"mod_0", "mod_1"} <= names
            # 使用人捕获（0016）：user_login=u1 应入 system_users
            users = await systems_repo.list_users(conn, "crm")
            assert any(u["login_name"] == "u1" for u in users)
        await pool.close()


class TestProbe:
    async def test_probe_updates_test_result(self, worker_env) -> None:
        import base64

        from lunz.db.pool import create_pool

        from app.crypto import decode_master_key
        from app.services import channels_service

        master_key = decode_master_key(base64.b64encode(b"k" * 32).decode())
        pool = create_pool(worker_env, min_size=1, max_size=2)
        async with pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000001', 'op') RETURNING id"
            )
            operator = (await cur.fetchone())["id"]
            await conn.commit()
            channel = await channels_service.create_channel(
                conn,
                values={
                    "name": "probe-ch",
                    "protocol": "OPENAI_COMPATIBLE",
                    "base_url": "https://probe.test.local",
                    "secret": "sk-probe",
                },
                master_key=master_key,
                operator_id=operator,
            )
            await conn.execute(
                "UPDATE channels SET admin_status = 'ACTIVE', ever_activated = TRUE WHERE id = %s", (channel["id"],)
            )
            await conn.commit()
        await pool.close()

        with respx.mock:
            respx.get("https://probe.test.local/v1/models").mock(return_value=Response(200, json={"data": []}))
            from app.workers.probe import run_probe

            result = await run_probe()
        assert result["total"] == 1
        assert result["ok"] == 1

        pool = create_pool(worker_env, min_size=1, max_size=2)
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT last_test_ok, last_test_at FROM channels WHERE id = %s", (channel["id"],))
            row = await cur.fetchone()
            assert row["last_test_ok"] is True
            assert row["last_test_at"] is not None
        await pool.close()

    async def test_probe_failure_recorded(self, worker_env) -> None:
        import base64

        from lunz.db.pool import create_pool

        from app.crypto import decode_master_key
        from app.services import channels_service

        master_key = decode_master_key(base64.b64encode(b"k" * 32).decode())
        pool = create_pool(worker_env, min_size=1, max_size=2)
        async with pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000001', 'op') RETURNING id"
            )
            operator = (await cur.fetchone())["id"]
            await conn.commit()
            channel = await channels_service.create_channel(
                conn,
                values={
                    "name": "probe-bad",
                    "protocol": "OPENAI_COMPATIBLE",
                    "base_url": "https://bad.test.local",
                    "secret": "sk-x",
                },
                master_key=master_key,
                operator_id=operator,
            )
            await conn.execute(
                "UPDATE channels SET admin_status = 'ACTIVE', ever_activated = TRUE WHERE id = %s", (channel["id"],)
            )
            await conn.commit()
        await pool.close()

        with respx.mock:
            respx.get("https://bad.test.local/v1/models").mock(return_value=Response(401, json={}))
            from app.workers.probe import run_probe

            result = await run_probe()
        assert result["failed"] == 1
