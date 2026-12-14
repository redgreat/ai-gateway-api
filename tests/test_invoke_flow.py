"""调用面端到端：真实 PG + fakeredis + respx 模拟上游，走完整 FastAPI lifespan。

覆盖：Key 鉴权、来源字段、关停、限流、选路执行、日志落库、管理面 JWT。
"""

from __future__ import annotations

import asyncio

import pytest
import respx
from conftest import CHAT_PAYLOAD, CHAT_RESPONSE, UPSTREAM_BASE, invoke_headers, wait_sink
from httpx import Response

from app.services import channels_service, keys_service, models_service, routing_service, systems_service  # noqa: F401

pytestmark = pytest.mark.realpg


class TestInvoke:
    async def test_non_stream_success(self, gateway_env) -> None:
        client = gateway_env["client"]
        with respx.mock:
            route = respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(200, json=CHAT_RESPONSE)
            )
            resp = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["choices"][0]["message"]["content"] == "你好"
        assert "x-request-id" in resp.headers

        # 上游收到的模型名已被改写为上游模型名
        upstream_request = route.calls[0].request
        import json

        sent = json.loads(upstream_request.content)
        assert sent["model"] == "gpt-real-1"
        assert upstream_request.headers["Authorization"] == "Bearer sk-upstream-secret"

        # 日志异步入库
        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM model_call_logs WHERE request_id = %s", (resp.headers["x-request-id"],)
            )
            row = await cur.fetchone()
        assert row is not None, "调用日志未写入"
        assert row["status"] == "SUCCESS"
        assert row["total_tokens"] == 15
        assert row["usage_source"] == "UPSTREAM"
        assert row["system_code"] == "crm"
        assert row["module"] == "visit"
        assert row["alias"] == "gpt-e2e"
        assert row["upstream_model"] == "gpt-real-1"

    async def test_invalid_key_rejected(self, gateway_env) -> None:
        client = gateway_env["client"]
        resp = client.post(
            "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers("sk-gw-wrong-key-000000000000000000")
        )
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "INVALID_API_KEY"

    async def test_missing_source_fields(self, gateway_env) -> None:
        client = gateway_env["client"]
        headers = invoke_headers(gateway_env["key"]["plaintext"])
        del headers["X-GW-Module"]
        del headers["X-GW-User"]
        resp = client.post("/v1/chat/completions", json=CHAT_PAYLOAD, headers=headers)
        assert resp.status_code == 400
        body = resp.json()
        assert body["error"]["code"] == "SOURCE_FIELD_REQUIRED"
        assert "module" in str(body["error"]["details"])

    async def test_unpublished_model_404(self, gateway_env) -> None:
        client = gateway_env["client"]
        payload = {**CHAT_PAYLOAD, "model": "no-such-model"}
        resp = client.post(
            "/v1/chat/completions", json=payload, headers=invoke_headers(gateway_env["key"]["plaintext"])
        )
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "MODEL_NOT_PUBLISHED"

    async def test_kill_switch(self, gateway_env) -> None:
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await routing_service.create_kill(
                conn,
                values={"layer": "MODEL", "target": {"alias": "gpt-e2e"}, "reason": "紧急关停测试"},
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)  # 快照重载

        client = gateway_env["client"]
        with respx.mock:
            route = respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(200, json=CHAT_RESPONSE)
            )
            resp = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "KILLED"
        assert "紧急关停测试" in resp.json()["error"]["message"]
        assert not route.called, "关停后不应触达上游"

    async def test_rate_limit_429(self, gateway_env) -> None:
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "SYSTEM",
                    "target": {"system_code": "crm"},
                    "metric": "RPM",
                    "window_unit": "MINUTE",
                    "threshold": 2,
                    "action": "REJECT",
                },
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        statuses = []
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            for _ in range(4):
                resp = client.post(
                    "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
                )
                statuses.append(resp.status_code)
        assert statuses[:2] == [200, 200]
        assert 429 in statuses[2:]

    async def test_upstream_error_failover_status(self, gateway_env) -> None:
        """上游 500 可转移但只有一个候选 → 最终透传错误状态并写日志。"""
        client = gateway_env["client"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(500, json={"error": {"message": "upstream boom"}})
            )
            resp = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp.status_code == 500
        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM model_call_logs WHERE request_id = %s", (resp.headers["x-request-id"],)
            )
            row = await cur.fetchone()
        assert row["status"] == "UPSTREAM_ERROR"

    async def test_models_listing(self, gateway_env) -> None:
        client = gateway_env["client"]
        resp = client.get("/v1/models", headers={"Authorization": f"Bearer {gateway_env['key']['plaintext']}"})
        assert resp.status_code == 200
        aliases = [item["id"] for item in resp.json()["data"]]
        assert "gpt-e2e" in aliases


class TestAdminApi:
    async def test_admin_requires_jwt(self, gateway_env) -> None:
        client = gateway_env["client"]
        resp = client.get("/api/v1/admin/channels")
        assert resp.status_code == 401

    async def test_admin_list_channels_with_jwt(self, gateway_env, rsa_keys) -> None:
        from conftest import mint_jwt

        token = mint_jwt(rsa_keys, widgets=["channel:view"])
        client = gateway_env["client"]
        resp = client.get("/api/v1/admin/channels", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200, resp.text
        items = resp.json()["items"]
        assert any(item["name"] == "ch-e2e" for item in items)
        # 密钥密文不出现在接口
        assert "secret_ciphertext" not in items[0]

    async def test_admin_widget_enforced(self, gateway_env, rsa_keys) -> None:
        """无 channel:view widget 的用户被拒。"""
        from conftest import mint_jwt

        token = mint_jwt(rsa_keys, widgets=["model:view"])
        client = gateway_env["client"]
        resp = client.get("/api/v1/admin/channels", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 403

    async def test_ready_endpoint(self, gateway_env) -> None:
        client = gateway_env["client"]
        resp = client.get("/ready")
        assert resp.status_code == 200
        body = resp.json()
        assert body["checks"]["postgres"] == "ok"
        assert body["checks"]["snapshot"] == "ok"
