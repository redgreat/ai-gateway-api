"""token 类限流准入预检的估算行为（§5.6.4）。"""

from __future__ import annotations

import asyncio

import pytest
import respx
from conftest import CHAT_PAYLOAD, CHAT_RESPONSE, UPSTREAM_BASE, invoke_headers
from httpx import Response

from app.services import routing_service

pytestmark = pytest.mark.realpg


class TestTokenEstimation:
    async def test_tpm_precheck_uses_estimation(self, gateway_env) -> None:
        """TPM 准入预检带估算：current=0 但 max_tokens 超阈值 → 429（修复前 est=0 永不预拒）。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "SYSTEM",
                    "target": {"system_code": "crm"},
                    "metric": "TPM",
                    "window_unit": "MINUTE",
                    "threshold": 100,
                    "action": "REJECT",
                },
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        key = invoke_headers(gateway_env["key"]["plaintext"])
        # max_tokens=200 超 TPM=100 阈值 → 准入即拒
        payload = {**CHAT_PAYLOAD, "max_tokens": 200, "messages": [{"role": "user", "content": "hi"}]}
        resp = client.post("/v1/chat/completions", json=payload, headers=key)
        assert resp.status_code == 429, resp.text
        assert resp.json()["error"]["details"]["metric"] == "TPM"
        # max_tokens=50 留有余量 → 放行
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            payload["max_tokens"] = 50
            resp = client.post("/v1/chat/completions", json=payload, headers=key)
            assert resp.status_code == 200, resp.text


class TestRuleActions:
    async def test_alert_rule_passes_when_exceeded(self, gateway_env) -> None:
        """ALERT 告警放行：超限只记录不拒绝——修复前 action 未参与判定，ALERT 与 REJECT 行为相同。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "SYSTEM",
                    "target": {"system_code": "crm"},
                    "metric": "RPM",
                    "window_unit": "MINUTE",
                    "threshold": 1,  # 第二次即超限
                    "action": "ALERT",
                },
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        statuses = []
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            for _ in range(3):
                resp = client.post(
                    "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
                )
                statuses.append(resp.status_code)
        assert statuses == [200, 200, 200], f"ALERT 规则超限不应拒绝: {statuses}"

    async def test_circuit_break_returns_distinct_code(self, gateway_env) -> None:
        """CIRCUIT_BREAK（模型层成本熔断）：超限返回 MODEL_CIRCUIT_OPEN，区别于普通 RATE_LIMITED。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            await routing_service.create_rule(
                conn,
                values={
                    "layer": "MODEL",
                    "target": {"alias": "gpt-e2e"},
                    "metric": "RPM",
                    "window_unit": "MINUTE",
                    "threshold": 1,
                    "action": "CIRCUIT_BREAK",
                },
                operator_id=gateway_env["operator"],
            )
            await conn.commit()
        await asyncio.sleep(1.0)

        client = gateway_env["client"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            resp1 = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
            resp2 = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp1.status_code == 200
        assert resp2.status_code == 429
        assert resp2.json()["error"]["code"] == "MODEL_CIRCUIT_OPEN"
        assert resp2.json()["error"]["details"]["action"] == "CIRCUIT_BREAK"
