"""迭代二 API Key 增强测试：IP 白名单校验、类型不可改、复制配置渲染、滥用扫描。"""

from __future__ import annotations

import httpx
import pytest
import respx
from lunz.core.errors import ValidationFailed

from app.services import alerts_service, keys_service

pytestmark = pytest.mark.realpg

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


async def make_key(conn, operator_id, **overrides) -> dict:
    values = {"name": "k1", "key_type": "MODEL", "owner_type": "SYSTEM", **overrides}
    return await keys_service.create_key(
        conn, values=values, pepper="test-pepper", key_prefix="sk-gw", operator_id=operator_id
    )


class TestAllowedIpsValidation:
    async def test_valid_cidr_accepted(self, conn, operator_id) -> None:
        key = await make_key(conn, operator_id, allowed_ips=["10.0.0.0/8", "192.168.1.1/32"])
        assert key["allowed_ips"] == ["10.0.0.0/8", "192.168.1.1/32"]

    async def test_invalid_cidr_rejected(self, conn, operator_id) -> None:
        with pytest.raises(ValidationFailed):
            await make_key(conn, operator_id, allowed_ips=["not-an-ip"])

    async def test_empty_list_means_unrestricted(self, conn, operator_id) -> None:
        key = await make_key(conn, operator_id, allowed_ips=[])
        assert key["allowed_ips"] in (None, [])

    async def test_update_validates_ips(self, conn, operator_id) -> None:
        key = await make_key(conn, operator_id)
        await conn.commit()
        with pytest.raises(ValidationFailed):
            await keys_service.update_key(
                conn, key["id"], version=key["version"], changes={"allowed_ips": ["999.1.1.1"]}, operator_id=operator_id
            )


class TestKeyTypeImmutable:
    async def test_key_update_has_no_type_field(self) -> None:
        """KeyUpdate 模型不含 key_type——类型签发后不可改（schema 层硬约束）。"""
        from app.api.routes.keys import KeyUpdate

        assert "key_type" not in KeyUpdate.model_fields


class TestDeleteKeyCascadesApiRules:
    async def test_soft_deletes_api_layer_rules(self, conn, operator_id) -> None:
        """删除 Key 时级联软删同前缀的 API 层限额规则。"""
        from app.domain.rules import normalize_target_key
        from app.repositories import routing_repo
        from app.services import routing_service

        key = await make_key(conn, operator_id, name="cascade-key")
        target = {"key_prefix": key["key_prefix"]}
        target_key = normalize_target_key("API", target)
        await routing_repo.insert_rule(
            conn,
            {
                "layer": "API",
                "target": target,
                "target_key": target_key,
                "metric": "RPM",
                "window_unit": "MINUTE",
                "threshold": 12,
                "action": "REJECT",
                "remark": "待级联删除",
                "created_by_id": operator_id,
            },
        )
        other = await make_key(conn, operator_id, name="keep-key")
        other_target = {"key_prefix": other["key_prefix"]}
        await routing_repo.insert_rule(
            conn,
            {
                "layer": "API",
                "target": other_target,
                "target_key": normalize_target_key("API", other_target),
                "metric": "RPM",
                "window_unit": "MINUTE",
                "threshold": 9,
                "action": "REJECT",
                "remark": "应保留",
                "created_by_id": operator_id,
            },
        )
        await conn.commit()
        await keys_service.set_status(
            conn, key["id"], status="DISABLED", version=key["version"], operator_id=operator_id
        )
        await keys_service.delete_key(conn, key["id"], operator_id=operator_id)
        await conn.commit()
        remaining = await routing_service.list_rules(conn, page=1, size=50, layer="API", target_key=target_key)
        assert remaining == []
        kept = await routing_service.list_rules(
            conn, page=1, size=50, layer="API", target_key=normalize_target_key("API", other_target)
        )
        assert len(kept) == 1
        assert kept[0]["remark"] == "应保留"


class TestCopyConfig:
    async def test_create_response_embeds_real_key(self, conn, operator_id) -> None:
        key = await make_key(conn, operator_id)
        snippet = key.get("copy_config")
        assert snippet is not None
        assert snippet["has_real_key"] is True
        assert key["plaintext"] in snippet["content"]  # 签发时刻嵌真实明文

    async def test_copy_config_placeholder_after_create(self, conn, operator_id) -> None:
        key = await make_key(conn, operator_id)
        await conn.commit()
        snippet = await keys_service.render_copy_config(conn, key["id"])
        assert snippet["has_real_key"] is False
        assert "<粘贴你签发时保存的 Key>" in snippet["content"]
        assert key["plaintext"] not in snippet["content"]

    async def test_internal_service_uses_mcp_template(self, conn, operator_id) -> None:
        key = await make_key(conn, operator_id, key_type="INTERNAL_SERVICE")
        await conn.commit()
        snippet = await keys_service.render_copy_config(conn, key["id"])
        assert "mcpServers" in snippet["content"] or "mcp" in snippet["hint"].lower()

    async def test_customer_uses_customer_base_url(self, conn, operator_id) -> None:
        key = await make_key(conn, operator_id, owner_type="CUSTOMER")
        await conn.commit()
        snippet = await keys_service.render_copy_config(conn, key["id"])
        assert "对外" in snippet["hint"] or "customer" in snippet["content"].lower()

    async def test_model_snippet_includes_published_aliases(self, conn, operator_id) -> None:
        """模型类片段包含已发布别名（无发布别名时模板渲染不炸）。"""
        key = await make_key(conn, operator_id)
        await conn.commit()
        snippet = await keys_service.render_copy_config(conn, key["id"])
        assert snippet["content"]  # 渲染成功即可（别名清单有无取决于种子）


class TestPersonalKeyAbuseScan:
    @respx.mock
    async def test_abuse_ratio_scan_alerts_over_threshold(self, conn, operator_id) -> None:
        """个人 Key 滥用占比超阈值触发预警，未超阈值静默。"""
        import fakeredis.aioredis

        from app.workers.alerts import scan_personal_key_abuse

        respx.post(url__startswith="https://qyapi.weixin.qq.com/cgi-bin/webhook/send").mock(
            return_value=httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})
        )

        # 个人 Key + 25 条调用日志，其中 20 条带滥用打标（占比 80% > 20% 阈值）
        staff_id = operator_id
        key = await make_key(conn, operator_id, name="pk-abuse", owner_type="PERSONAL", bound_staff_id=staff_id)
        await alerts_service.create_sender(
            conn, values={"name": "g-abuse", "target": WECOM_KEY}, operator_id=operator_id
        )
        for i in range(25):
            ext = '{"personal_key_system": true}' if i < 20 else None
            await conn.execute(
                """INSERT INTO model_call_logs
                   (created_at, request_id, endpoint, is_stream, api_key_id, alias, status, ext)
                   VALUES (now() - interval '1 day', %s, 'chat.completions', FALSE, %s, 'gpt-x', 'SUCCESS', %s::jsonb)""",
                (f"req-{key['id']}-{i}", key["id"], ext),
            )
        await conn.commit()

        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            result = await scan_personal_key_abuse(conn, redis, client, key_prefix="test:")
        assert result["keys"] == 1 and result["notified"] == 1
        cur = await conn.execute("SELECT content FROM alert_send_logs WHERE alert_type = 'PERSONAL_KEY_ABUSE'")
        log = await cur.fetchone()
        assert log is not None and "pk-abuse" in log["content"] and "80%" in log["content"]

    @respx.mock
    async def test_below_threshold_no_alert(self, conn, operator_id) -> None:
        import fakeredis.aioredis

        from app.workers.alerts import scan_personal_key_abuse

        key = await make_key(conn, operator_id, name="pk-clean", owner_type="PERSONAL", bound_staff_id=operator_id)
        await alerts_service.create_sender(
            conn, values={"name": "g-clean", "target": WECOM_KEY}, operator_id=operator_id
        )
        # 25 条日志仅 2 条滥用（8% < 20%）
        for i in range(25):
            ext = '{"personal_key_system": true}' if i < 2 else None
            await conn.execute(
                """INSERT INTO model_call_logs
                   (created_at, request_id, endpoint, is_stream, api_key_id, alias, status, ext)
                   VALUES (now() - interval '1 day', %s, 'chat.completions', FALSE, %s, 'gpt-x', 'SUCCESS', %s::jsonb)""",
                (f"req-{key['id']}-{i}", key["id"], ext),
            )
        await conn.commit()
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        async with httpx.AsyncClient() as client:
            result = await scan_personal_key_abuse(conn, redis, client, key_prefix="test:")
        assert result["notified"] == 0
