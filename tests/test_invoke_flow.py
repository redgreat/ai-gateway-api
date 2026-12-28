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
                "/v1/chat/completions",
                json=CHAT_PAYLOAD,
                headers=invoke_headers(gateway_env["key"]["plaintext"], **{"X-GW-User": "ZR00000099"}),
            )
        assert resp.status_code == 503
        assert resp.json()["error"]["code"] == "KILLED"
        assert "紧急关停测试" in resp.json()["error"]["message"]
        assert not route.called, "关停后不应触达上游"
        await wait_sink(client)
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT api_key_id, user_login, status, ext FROM model_call_logs WHERE request_id = %s",
                (resp.headers["x-request-id"],),
            )
            rows = await cur.fetchall()
        assert len(rows) == 1
        assert str(rows[0]["api_key_id"]) == str(gateway_env["key"]["id"])
        assert rows[0]["user_login"] == "zr00000099"
        assert rows[0]["status"] == "REJECTED_KILL"
        trace = rows[0]["ext"]["decision_trace"]
        assert trace[0].pop("generation") > 0
        assert len(trace[0].pop("config_version")) == 24
        assert trace == [
            {"stage": "IDENTITY", "result": "PASS"},
            {"stage": "KILL", "result": "REJECT", "layer": "MODEL"},
        ]

    async def test_rate_limit_429(self, gateway_env, admin_token) -> None:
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
        assert statuses[2:] == [429, 429]
        await wait_sink(client, minimum=4)
        detail = client.get(
            f"/api/v1/admin/call-logs/{resp.headers['x-request-id']}",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert detail.status_code == 200, detail.text
        hit = detail.json()["ext"]["decision_trace"][-1]
        assert hit["stage"] == "REQUEST" and hit["result"] == "REJECT"
        assert hit["usage"] == hit["threshold"] == 2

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
        assert body["probes"]["postgres"] is True
        assert body["probes"]["snapshot"] is True


class TestGatewayContractFixes:
    """P0/P1 修复的回归测试：契约两段式、SDK 版本、Key 限额覆盖。"""

    async def test_relaxed_required_fields_pass(self, gateway_env) -> None:
        """系统契约放宽 module 后，不传 X-GW-Module 也应放行（此前默认契约硬编码必拒）。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await systems_service.update_system(
                conn,
                str(gateway_env["system"]["id"]),
                version=0,
                changes={"required_fields": {"module": False, "user": True}},
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        headers = invoke_headers(gateway_env["key"]["plaintext"])
        del headers["X-GW-Module"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            resp = client.post("/v1/chat/completions", json=CHAT_PAYLOAD, headers=headers)
        assert resp.status_code == 200, resp.text

    async def test_still_enforces_contract_required_user(self, gateway_env) -> None:
        """契约放宽 module 但 user 仍必填：缺 user 依旧 400。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await systems_service.update_system(
                conn,
                str(gateway_env["system"]["id"]),
                version=0,
                changes={"required_fields": {"module": False, "user": True}},
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        headers = invoke_headers(gateway_env["key"]["plaintext"])
        del headers["X-GW-Module"]
        del headers["X-GW-User"]
        resp = client.post("/v1/chat/completions", json=CHAT_PAYLOAD, headers=headers)
        assert resp.status_code == 400
        assert "user" in str(resp.json()["error"]["details"])

    async def test_sdk_version_too_old_426(self, gateway_env) -> None:
        """系统声明 min_sdk_version 后，低版本上报被 426 拒。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await systems_service.update_system(
                conn,
                str(gateway_env["system"]["id"]),
                version=0,
                changes={"min_sdk_version": "9.9.9"},
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        resp = client.post(
            "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
        )
        assert resp.status_code == 426
        assert resp.json()["error"]["code"] == "SDK_VERSION_TOO_OLD"

    async def test_sdk_version_missing_rejected_when_required(self, gateway_env) -> None:
        """系统声明 min_sdk_version 后，未上报版本同样被 426 拒。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await systems_service.update_system(
                conn,
                str(gateway_env["system"]["id"]),
                version=0,
                changes={"min_sdk_version": "0.1.0"},
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        headers = invoke_headers(gateway_env["key"]["plaintext"])
        del headers["X-GW-Sdk-Version"]
        resp = client.post("/v1/chat/completions", json=CHAT_PAYLOAD, headers=headers)
        # 0016：sdk_version 永远必传——未上报为 400 SOURCE_FIELD_REQUIRED（426 留给版本低于最低要求）
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "SOURCE_FIELD_REQUIRED"

        # 上报低于最低版本则 426
        low_headers = invoke_headers(gateway_env["key"]["plaintext"])
        low_headers["X-GW-Sdk-Version"] = "0.0.1"
        resp_low = client.post("/v1/chat/completions", json=CHAT_PAYLOAD, headers=low_headers)
        assert resp_low.status_code == 426

        # 上报达标版本则放行
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            resp2 = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp2.status_code == 200, resp2.text


class TestTraceRetry:
    async def test_same_trace_id_marked_retry(self, gateway_env) -> None:
        """同 trace_id 第二次调用：日志 is_retry=true（§5.4 只标记不拦截）。"""
        import uuid

        client = gateway_env["client"]
        trace = f"trace-{uuid.uuid4().hex[:12]}"
        headers = invoke_headers(gateway_env["key"]["plaintext"])
        headers["X-GW-Trace-Id"] = trace
        request_ids = []
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            for _ in range(2):
                resp = client.post("/v1/chat/completions", json=CHAT_PAYLOAD, headers=headers)
                assert resp.status_code == 200, resp.text
                request_ids.append(resp.headers["x-request-id"])

        await wait_sink(client, minimum=2)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute(
                "SELECT request_id, is_retry FROM model_call_logs WHERE request_id = ANY(%s) ORDER BY created_at",
                (request_ids,),
            )
            rows = await cur.fetchall()
        assert len(rows) == 2
        by_id = {row["request_id"]: row for row in rows}
        assert by_id[request_ids[0]]["is_retry"] in (None, False)
        assert by_id[request_ids[1]]["is_retry"] is True


class TestPersonalKey:
    """req2 U07：个人 Key 不强制来源契约，归属记绑定员工；停用员工后 Key 失效。"""

    async def test_personal_key_without_source_fields(self, gateway_env) -> None:
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO staff (zr_employee_no, name) VALUES ('ZR26100004', 'personal') RETURNING id"
            )
            staff_id = (await cur.fetchone())["id"]
            key = await keys_service.create_key(
                conn,
                values={
                    "name": "personal-key",
                    "key_type": "MODEL",
                    "owner_type": "PERSONAL",
                    "bound_staff_id": staff_id,
                },
                pepper="test-pepper-0123456789",
                key_prefix="sk-gw",
                operator_id=gateway_env["operator"],
            )
            await conn.commit()

        from conftest import TEST_PEPPER

        from app.crypto import hash_api_key

        digest = hash_api_key(key["plaintext"], TEST_PEPPER)
        store = gateway_env["client"].app.state.aigw.snapshot
        for _ in range(100):
            row = store.key_by_hash(digest)
            if row is not None and store.staff(staff_id) is not None:
                break
            await asyncio.sleep(0.1)
        else:
            raise TimeoutError("个人 Key 快照未装载绑定员工")

        client = gateway_env["client"]
        headers = {
            "Authorization": f"Bearer {key['plaintext']}",
            # 故意不传 X-GW-System / Module / User
        }
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            resp = client.post("/v1/chat/completions", json=CHAT_PAYLOAD, headers=headers)
        assert resp.status_code == 200, resp.text

        await wait_sink(client)
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT user_login, system_code, ext FROM model_call_logs WHERE request_id = %s",
                (resp.headers["x-request-id"],),
            )
            row = await cur.fetchone()
        assert row is not None
        assert row["user_login"] == "zr26100004"
        assert row["system_code"] in (None, "")

    async def test_personal_key_disabled_staff_rejected(self, gateway_env) -> None:
        from app.services import staff_service

        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            cur = await conn.execute(
                "INSERT INTO staff (zr_employee_no, name) VALUES ('ZR26100005', 'gone') RETURNING id, version"
            )
            staff = await cur.fetchone()
            staff_id = staff["id"]
            key = await keys_service.create_key(
                conn,
                values={
                    "name": "personal-key-2",
                    "key_type": "MODEL",
                    "owner_type": "PERSONAL",
                    "bound_staff_id": staff_id,
                },
                pepper="test-pepper-0123456789",
                key_prefix="sk-gw",
                operator_id=gateway_env["operator"],
            )
            await conn.commit()

        from conftest import TEST_PEPPER

        from app.crypto import hash_api_key

        digest = hash_api_key(key["plaintext"], TEST_PEPPER)
        store = gateway_env["client"].app.state.aigw.snapshot
        for _ in range(100):
            if store.key_by_hash(digest) is not None:
                break
            await asyncio.sleep(0.1)

        async with pool.connection() as conn:
            await staff_service.set_status(
                conn,
                staff_id,
                status="DISABLED",
                version=int(staff["version"]),
                operator_id=gateway_env["operator"],
            )
            await conn.commit()

        for _ in range(100):
            row = store.key_by_hash(digest)
            if row is not None and row.get("status") == "DISABLED":
                break
            await asyncio.sleep(0.1)
        else:
            raise TimeoutError("停用员工后个人 Key 快照未变为 DISABLED")

        client = gateway_env["client"]
        resp = client.post(
            "/v1/chat/completions",
            json=CHAT_PAYLOAD,
            headers={"Authorization": f"Bearer {key['plaintext']}"},
        )
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "INVALID_API_KEY"


class TestKeyIpAllowlist:
    """req2 / req10：Key 来源 IP 白名单。

    TestClient 的 client.host 为 testclient（非合法 IP），有白名单时走「无法识别来源」拒绝；
    命中/未命中判定见 tests/test_key_ip_allowlist.py。
    """

    async def test_allowed_ips_rejects_when_client_ip_unknown(self, gateway_env) -> None:
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            key = await keys_service.create_key(
                conn,
                values={
                    "name": "ip-locked",
                    "key_type": "MODEL",
                    "owner_type": "SYSTEM",
                    "allowed_ips": ["10.0.0.1"],
                },
                pepper="test-pepper-0123456789",
                key_prefix="sk-gw",
                operator_id=gateway_env["operator"],
            )
            await conn.commit()

        from conftest import TEST_PEPPER

        from app.crypto import hash_api_key

        digest = hash_api_key(key["plaintext"], TEST_PEPPER)
        store = gateway_env["client"].app.state.aigw.snapshot
        for _ in range(100):
            row = store.key_by_hash(digest)
            if row is not None and row.get("allowed_ips") == ["10.0.0.1"]:
                break
            await asyncio.sleep(0.1)
        else:
            raise TimeoutError("IP 白名单 Key 快照未装载")

        resp = gateway_env["client"].post(
            "/v1/chat/completions",
            json=CHAT_PAYLOAD,
            headers=invoke_headers(key["plaintext"]),
        )
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "KEY_IP_FORBIDDEN"
