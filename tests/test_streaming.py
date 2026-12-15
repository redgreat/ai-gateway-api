"""流式调用与故障转移测试。"""

from __future__ import annotations

import asyncio

import pytest
import respx
from conftest import CHAT_PAYLOAD, MASTER_KEY, UPSTREAM_BASE, invoke_headers, wait_sink
from httpx import Response

pytestmark = pytest.mark.realpg

SSE_BODY = (
    'data: {"id":"c1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"role":"assistant"},"finish_reason":null}]}\n\n'
    'data: {"id":"c1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"你"},"finish_reason":null}]}\n\n'
    'data: {"id":"c1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"好"},"finish_reason":null}]}\n\n'
    'data: {"id":"c1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":null}\n\n'
    'data: {"id":"c1","object":"chat.completion.chunk","choices":[],"usage":{"prompt_tokens":8,"completion_tokens":4,"total_tokens":12}}\n\n'
    "data: [DONE]\n\n"
)

STREAM_PAYLOAD = {**CHAT_PAYLOAD, "stream": True}


class TestStreaming:
    async def test_stream_passthrough_and_usage(self, gateway_env) -> None:
        client = gateway_env["client"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(200, content=SSE_BODY.encode(), headers={"Content-Type": "text/event-stream"})
            )
            resp = client.post(
                "/v1/chat/completions", json=STREAM_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp.status_code == 200
        body = resp.text
        assert '"content":"你"' in body
        assert "data: [DONE]" in body

        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM model_call_logs WHERE request_id = %s", (resp.headers["x-request-id"],)
            )
            row = await cur.fetchone()
        assert row is not None
        assert row["status"] == "SUCCESS"
        assert row["is_stream"] is True
        assert row["total_tokens"] == 12, "流式 usage 应捕获"
        assert row["ttft_ms"] is not None

    async def test_stream_upstream_error_before_first_byte(self, gateway_env) -> None:
        """上游直连失败（首字节前）：单候选下返回错误帧并记日志。"""
        client = gateway_env["client"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(503, json={"error": {"message": "overloaded"}})
            )
            resp = client.post(
                "/v1/chat/completions", json=STREAM_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        # 流式：即使失败也是 200 + 错误帧（首字节前无候选可转时）
        assert resp.status_code == 200
        assert "UPSTREAM_ERROR" in resp.text or "error" in resp.text
        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM model_call_logs WHERE request_id = %s", (resp.headers["x-request-id"],)
            )
            row = await cur.fetchone()
        assert row["status"] in ("UPSTREAM_ERROR", "SUCCESS")
        assert row["is_stream"] is True


class TestFailover:
    async def test_first_candidate_fails_second_succeeds(self, gateway_env) -> None:
        """加一个第二候选：第一候选 500（可转移）→ 第二候选成功。"""
        pool = gateway_env["pool"]
        async with pool.connection() as conn:
            from app.services import channels_service, models_service

            channel2 = await channels_service.create_channel(
                conn,
                values={
                    "name": "ch-backup",
                    "protocol": "OPENAI_COMPATIBLE",
                    "base_url": "https://backup.test.local",
                    "secret": "sk-backup-secret",
                },
                master_key=MASTER_KEY,
                operator_id=gateway_env["operator"],
            )
            await conn.execute("UPDATE channels SET last_test_ok = TRUE WHERE id = %s", (channel2["id"],))
            await channels_service.activate_channel(conn, str(channel2["id"]), operator_id=gateway_env["operator"])
            model2 = await channels_service.add_channel_model(
                conn,
                str(channel2["id"]),
                values={"upstream_model": "gpt-backup-1", "modality": "CHAT"},
                operator_id=gateway_env["operator"],
            )
            await models_service.add_route(
                conn,
                str(gateway_env["alias"]["id"]),
                values={"channel_model_id": model2["id"], "priority": 1, "weight": 100},
                operator_id=gateway_env["operator"],
            )
            # 重新发布让第二候选进修订
            await models_service.publish_alias(
                conn, str(gateway_env["alias"]["id"]), operator_id=gateway_env["operator"]
            )
            await conn.commit()
        await asyncio.sleep(1.2)

        client = gateway_env["client"]
        backup_body = {
            "id": "c2",
            "object": "chat.completion",
            "created": 1,
            "model": "gpt-backup-1",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "备份响应"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
        }
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(500, json={"error": {"message": "primary down"}})
            )
            respx.post("https://backup.test.local/v1/chat/completions").mock(
                return_value=Response(200, json=backup_body)
            )
            resp = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp.status_code == 200, resp.text
        assert resp.json()["choices"][0]["message"]["content"] == "备份响应"

        await wait_sink(client)
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM model_call_logs WHERE request_id = %s", (resp.headers["x-request-id"],)
            )
            row = await cur.fetchone()
        assert row["status"] == "SUCCESS"
        assert row["upstream_model"] == "gpt-backup-1"
        attempts = row["attempts"]
        assert len(attempts) == 2, "应记录两次尝试"
        assert attempts[0]["status"] == "FAILED"
        assert attempts[1]["status"] == "SUCCESS"

    async def test_breaker_opens_after_failures(self, gateway_env) -> None:
        """连续上游 500 → 熔断打开 → 后续请求不再触达上游。"""
        client = gateway_env["client"]
        # 熔断阈值默认 5；模拟 5 次 500
        with respx.mock:
            route = respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(500, json={"error": {"message": "down"}})
            )
            for _ in range(5):
                resp = client.post(
                    "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
                )
                assert resp.status_code == 500
            calls_before = len(route.calls)
            # 第 6 次：熔断中，不再触达上游
            resp = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
            assert resp.status_code == 503
            assert resp.json()["error"]["code"] == "NO_AVAILABLE_UPSTREAM"
            assert len(route.calls) == calls_before, "熔断后不应再触达上游"


# 上游不报 usage 的流（部分国产渠道 / 代理行为）：网关应估算并标记待核对
SSE_NO_USAGE = (
    'data: {"id":"c1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"role":"assistant"},"finish_reason":null}]}\n\n'
    'data: {"id":"c1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{"content":"你好"},"finish_reason":null}]}\n\n'
    'data: {"id":"c1","object":"chat.completion.chunk","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":null}\n\n'
    "data: [DONE]\n\n"
)


class TestUsageEstimation:
    async def test_stream_without_usage_estimated(self, gateway_env) -> None:
        """流式上游未返回 usage：tiktoken 估算落库 ESTIMATED，费用按估算计价但标记待核对。"""
        client = gateway_env["client"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(200, content=SSE_NO_USAGE.encode(), headers={"Content-Type": "text/event-stream"})
            )
            resp = client.post(
                "/v1/chat/completions", json=STREAM_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp.status_code == 200
        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM model_call_logs WHERE request_id = %s", (resp.headers["x-request-id"],)
            )
            row = await cur.fetchone()
        assert row is not None
        assert row["usage_source"] == "ESTIMATED"
        assert row["prompt_tokens"] > 0, "prompt 应按 messages 估算"
        assert row["completion_tokens"] > 0, "completion 应按已产出正文估算"
        # 估算计费：计价但待核对
        assert row["cost_status"] == "PENDING_REVIEW"
        assert float(row["total_cost"]) > 0

    async def test_stream_with_upstream_usage_not_estimated(self, gateway_env) -> None:
        """上游返回 usage 时账以上游为准，不估算。"""
        client = gateway_env["client"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(200, content=SSE_BODY.encode(), headers={"Content-Type": "text/event-stream"})
            )
            resp = client.post(
                "/v1/chat/completions", json=STREAM_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp.status_code == 200
        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM model_call_logs WHERE request_id = %s", (resp.headers["x-request-id"],)
            )
            row = await cur.fetchone()
        assert row["usage_source"] == "UPSTREAM"
        assert row["total_tokens"] == 12
        assert row["cost_status"] == "PRICED"

    async def test_non_stream_without_usage_estimated(self, gateway_env) -> None:
        """非流式上游缺 usage 字段：同样估算兜底（防费用漏记）。"""
        from conftest import CHAT_RESPONSE

        body = {k: v for k, v in CHAT_RESPONSE.items() if k != "usage"}
        client = gateway_env["client"]
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=body))
            resp = client.post(
                "/v1/chat/completions", json=CHAT_PAYLOAD, headers=invoke_headers(gateway_env["key"]["plaintext"])
            )
        assert resp.status_code == 200
        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute(
                "SELECT * FROM model_call_logs WHERE request_id = %s", (resp.headers["x-request-id"],)
            )
            row = await cur.fetchone()
        assert row["usage_source"] == "ESTIMATED"
        assert row["prompt_tokens"] > 0
        assert row["cost_status"] == "PENDING_REVIEW"
        assert float(row["total_cost"]) > 0
