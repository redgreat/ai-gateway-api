"""预警体系测试：对象 CRUD（webhook key 提取）、发送留痕（mock 企微）、到期/滥用扫描任务。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from lunz.core.errors import ValidationFailed

from app.services import alerts_service, keys_service
from app.services.alerts_service import extract_wecom_key, send_wecom_text

pytestmark = pytest.mark.realpg

OPERATOR = "ST0000000001"
WECOM_KEY = "693f1e2a-abcd-ef01-23456789abcd"


@pytest.fixture()
async def conn(db_pool, migrated_dsn):
    async with db_pool.connection() as connection:
        yield connection


@pytest.fixture()
async def operator_id(conn):
    cur = await conn.execute("INSERT INTO staff (zr_employee_no, name) VALUES ('ZR00000001', 'op') RETURNING id")
    row = await cur.fetchone()
    await conn.commit()
    return row["id"]


def mock_wecom(ok: bool = True):
    """拦截企微 webhook 出站请求。"""
    body = {"errcode": 0, "errmsg": "ok"} if ok else {"errcode": 93000, "errmsg": "invalid webhook"}
    return respx.post(url__startswith="https://qyapi.weixin.qq.com/cgi-bin/webhook/send").mock(
        return_value=httpx.Response(200, json=body)
    )


class TestExtractWecomKey:
    def test_bare_key_accepted(self) -> None:
        assert extract_wecom_key(WECOM_KEY) == WECOM_KEY

    def test_full_url_key_extracted(self) -> None:
        url = f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={WECOM_KEY}"
        assert extract_wecom_key(url) == WECOM_KEY

    def test_url_with_extra_params(self) -> None:
        url = f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={WECOM_KEY}&debug=1"
        assert extract_wecom_key(url) == WECOM_KEY

    def test_invalid_rejected(self) -> None:
        with pytest.raises(ValidationFailed):
            extract_wecom_key("!!bad")


class TestSenderCrud:
    async def test_create_extracts_key_and_logs_operation(self, conn, operator_id) -> None:
        row = await alerts_service.create_sender(
            conn,
            values={
                "name": "运维群",
                "target": f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={WECOM_KEY}",
                "is_enabled": True,
            },
            operator_id=operator_id,
        )
        assert row["target"] == WECOM_KEY  # 完整地址自动提取 key
        cur = await conn.execute(
            "SELECT action FROM admin_operation_logs WHERE resource_type = 'alert_sender' AND resource_id = %s",
            (row["id"],),
        )
        log = await cur.fetchone()
        assert log is not None and log["action"] == "alert_sender.create"

    async def test_update_version_conflict(self, conn, operator_id) -> None:
        from lunz.core.errors import Conflict

        row = await alerts_service.create_sender(
            conn, values={"name": "g1", "target": WECOM_KEY}, operator_id=operator_id
        )
        await conn.commit()
        with pytest.raises(Conflict):
            await alerts_service.update_sender(
                conn, row["id"], version=99, changes={"name": "g2"}, operator_id=operator_id
            )

    async def test_list_and_count_keyword(self, conn, operator_id) -> None:
        await alerts_service.create_sender(
            conn, values={"name": "alpha群", "target": WECOM_KEY}, operator_id=operator_id
        )
        await alerts_service.create_sender(
            conn, values={"name": "beta群", "target": WECOM_KEY}, operator_id=operator_id
        )
        await conn.commit()
        rows = await alerts_service.list_senders(conn, page=1, size=10, keyword="alpha")
        assert len(rows) == 1 and rows[0]["name"] == "alpha群"
        assert await alerts_service.count_senders(conn, keyword="alpha") == 1

    async def test_delete_soft_keeps_logs(self, conn, operator_id) -> None:
        row = await alerts_service.create_sender(
            conn, values={"name": "g-del", "target": WECOM_KEY}, operator_id=operator_id
        )
        await conn.commit()
        await alerts_service.delete_sender(conn, row["id"], operator_id=operator_id)
        await conn.commit()
        cur = await conn.execute("SELECT deleted FROM alert_senders WHERE id = %s", (row["id"],))
        assert (await cur.fetchone())["deleted"] is True


class TestSendChain:
    @respx.mock
    async def test_send_success_writes_log(self, conn, operator_id) -> None:
        mock_wecom(ok=True)
        row = await alerts_service.create_sender(
            conn, values={"name": "g-ok", "target": WECOM_KEY}, operator_id=operator_id
        )
        await conn.commit()
        async with httpx.AsyncClient() as client:
            result = await alerts_service.test_send(conn, client, row["id"], operator_name="tester")
        assert result["ok"] is True
        cur = await conn.execute(
            "SELECT alert_type, status, sender_name FROM alert_send_logs WHERE sender_id = %s", (row["id"],)
        )
        log = await cur.fetchone()
        assert log is not None
        assert log["alert_type"] == "TEST_SEND" and log["status"] == "SUCCESS" and log["sender_name"] == "g-ok"

    @respx.mock
    async def test_send_failure_logged_not_raised(self, conn, operator_id) -> None:
        mock_wecom(ok=False)
        row = await alerts_service.create_sender(
            conn, values={"name": "g-bad", "target": WECOM_KEY}, operator_id=operator_id
        )
        await conn.commit()
        async with httpx.AsyncClient() as client:
            result = await alerts_service.test_send(conn, client, row["id"])
        assert result["ok"] is False and "errcode" in result["response"]
        cur = await conn.execute("SELECT status FROM alert_send_logs WHERE sender_id = %s", (row["id"],))
        assert (await cur.fetchone())["status"] == "FAILED"

    @respx.mock
    async def test_send_alert_broadcasts_to_enabled_only(self, conn, operator_id) -> None:
        mock_wecom(ok=True)
        await alerts_service.create_sender(conn, values={"name": "en1", "target": WECOM_KEY}, operator_id=operator_id)
        await alerts_service.create_sender(
            conn, values={"name": "dis1", "target": WECOM_KEY, "is_enabled": False}, operator_id=operator_id
        )
        await conn.commit()
        async with httpx.AsyncClient() as client:
            sent = await alerts_service.send_alert(conn, client, alert_type="KEY_EXPIRY", content="test")
        assert sent == 1  # 停用对象不发送


class TestScanTasks:
    @respx.mock
    async def test_key_expiry_scan_alerts_expiring_keys(self, conn, operator_id) -> None:
        """14 天内到期的 Key 触发 KEY_EXPIRY 预警并留痕。"""
        import fakeredis.aioredis

        from app.workers.alerts import scan_key_expiry

        expires = datetime.now(UTC) + timedelta(days=5)
        await keys_service.create_key(
            conn,
            values={"name": "exp-key", "key_type": "MODEL", "owner_type": "SYSTEM", "expires_at": expires},
            pepper="test-pepper",
            key_prefix="sk-gw",
            operator_id=operator_id,
        )
        # 窗口外的 Key 不扫入
        far = datetime.now(UTC) + timedelta(days=60)
        await keys_service.create_key(
            conn,
            values={"name": "far-key", "key_type": "MODEL", "owner_type": "SYSTEM", "expires_at": far},
            pepper="test-pepper",
            key_prefix="sk-gw",
            operator_id=operator_id,
        )
        await alerts_service.create_sender(conn, values={"name": "g-exp", "target": WECOM_KEY}, operator_id=operator_id)
        await conn.commit()

        mock_wecom(ok=True)
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            result = await scan_key_expiry(conn, redis, client, key_prefix="test:")
        assert result["scanned"] == 1 and result["notified"] == 1
        cur = await conn.execute("SELECT alert_type, content FROM alert_send_logs WHERE alert_type = 'KEY_EXPIRY'")
        log = await cur.fetchone()
        assert log is not None and "exp-key" in log["content"] and "far-key" not in log["content"]

    @respx.mock
    async def test_key_expiry_scan_dedup_same_day(self, conn, operator_id) -> None:
        """同一 Key 当日重复扫描不重复推送（Redis 去重标记）。"""
        import fakeredis.aioredis

        from app.workers.alerts import scan_key_expiry

        expires = datetime.now(UTC) + timedelta(days=3)
        await keys_service.create_key(
            conn,
            values={"name": "dedup-key", "key_type": "MODEL", "owner_type": "SYSTEM", "expires_at": expires},
            pepper="test-pepper",
            key_prefix="sk-gw",
            operator_id=operator_id,
        )
        await alerts_service.create_sender(conn, values={"name": "g-dd", "target": WECOM_KEY}, operator_id=operator_id)
        await conn.commit()
        mock_wecom(ok=True)
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            first = await scan_key_expiry(conn, redis, client, key_prefix="test:")
            await conn.commit()
            second = await scan_key_expiry(conn, redis, client, key_prefix="test:")
        assert first["notified"] == 1
        assert second["notified"] == 0 and second["skipped_dedup"] == 1

    async def test_worker_uses_settings_threshold(self, conn) -> None:
        """阈值种子存在且可读（迁移 0017 落地验证）。"""
        cur = await conn.execute(
            "SELECT setting_value FROM sys_settings WHERE setting_key = 'alert.key_expiry_days' AND deleted IS FALSE"
        )
        row = await cur.fetchone()
        assert row is not None and int(row["setting_value"]) == 14


def test_send_wecom_text_network_failure():
    """网络异常返回失败元组不抛异常（预警通道故障不能炸业务链路）。"""
    import asyncio

    async def run():
        async with httpx.AsyncClient() as client:
            ok, response = await send_wecom_text(client, webhook_key="x" * 12, content="t")
        assert ok is False and response

    # respx 未拦截时真实出站会失败——用 transport 错误模拟，这里直接断言函数契约形态
    with respx.mock:
        respx.post(url__startswith="https://qyapi.weixin.qq.com").mock(side_effect=httpx.ConnectError("boom"))
        asyncio.run(run())
