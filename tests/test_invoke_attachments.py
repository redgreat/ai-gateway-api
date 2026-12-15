"""附件 OSS 改写端到端：data URI → 签名 URL 转发上游 + 元数据落调用日志。

OSS 存储用内存替身注入 app.state（不依赖真实 OSS，网络交互在 lunz-files 单测覆盖）。
"""

from __future__ import annotations

import base64
import json

import pytest
import respx
from conftest import CHAT_RESPONSE, UPSTREAM_BASE, invoke_headers, wait_sink
from httpx import Response

pytestmark = pytest.mark.realpg

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    async def put(self, *, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self.objects[key] = (data, content_type)
        return key

    async def signed_url(self, *, key: str, ttl_seconds: int = 3600) -> str:
        return f"https://oss.test.local/{key}?sign=fake"


def data_uri_payload() -> dict:
    uri = "data:image/png;base64," + base64.b64encode(PNG_BYTES).decode()
    return {
        "model": "gpt-e2e",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "看图说话"},
                    {"type": "image_url", "image_url": {"url": uri}},
                ],
            }
        ],
    }


class TestInvokeAttachments:
    async def test_data_uri_rewritten_and_logged(self, gateway_env) -> None:  # noqa: F811
        client = gateway_env["client"]
        state = client.app.state.aigw

        fake = FakeStorage()
        original = state.oss_storage
        state.oss_storage = fake
        try:
            with respx.mock:
                route = respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                    return_value=Response(200, json=CHAT_RESPONSE)
                )
                resp = client.post(
                    "/v1/chat/completions",
                    json=data_uri_payload(),
                    headers=invoke_headers(gateway_env["key"]["plaintext"]),
                )
            assert resp.status_code == 200, resp.text

            # 1. 上游收到的是签名 URL 而不是 base64
            sent = json.loads(route.calls[0].request.content)
            url = sent["messages"][0]["content"][1]["image_url"]["url"]
            assert url.startswith("https://oss.test.local/attachments/")
            assert "base64" not in url

            # 2. FakeStorage 收到原始字节
            assert len(fake.objects) == 1
            stored_data, stored_mime = next(iter(fake.objects.values()))
            assert stored_data == PNG_BYTES
            assert stored_mime == "image/png"

            # 3. 调用日志 attachments 元数据落库
            await wait_sink(client)
            pool = gateway_env["pool"]
            async with pool.connection() as conn:
                cur = await conn.execute("SELECT attachments, status FROM model_call_logs ORDER BY id DESC LIMIT 1")
                row = await cur.fetchone()
            assert row is not None
            assert row["status"] == "SUCCESS"
            attachments = row["attachments"]
            assert isinstance(attachments, list) and len(attachments) == 1
            meta = attachments[0]
            assert meta["content_type"] == "image/png"
            assert meta["size_bytes"] == len(PNG_BYTES)
            assert meta["oss_key"].startswith("attachments/")
            assert meta["source"] == "data_uri"
        finally:
            state.oss_storage = original

    async def test_oss_disabled_passthrough(self, gateway_env) -> None:  # noqa: F811
        """OSS 未装配时（默认）原样透传 base64，日志无附件。"""
        client = gateway_env["client"]
        state = client.app.state.aigw
        assert state.oss_storage is None  # 测试配置未启用 OSS

        with respx.mock:
            route = respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                return_value=Response(200, json=CHAT_RESPONSE)
            )
            resp = client.post(
                "/v1/chat/completions",
                json=data_uri_payload(),
                headers=invoke_headers(gateway_env["key"]["plaintext"]),
            )
        assert resp.status_code == 200, resp.text
        sent = json.loads(route.calls[0].request.content)
        url = sent["messages"][0]["content"][1]["image_url"]["url"]
        assert url.startswith("data:image/png;base64,")

        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute("SELECT attachments FROM model_call_logs ORDER BY id DESC LIMIT 1")
            row = await cur.fetchone()
        assert row["attachments"] is None

    async def test_http_image_url_untouched(self, gateway_env) -> None:  # noqa: F811
        """已是 http URL 的图片不参与上传，原样转发。"""
        client = gateway_env["client"]
        state = client.app.state.aigw
        fake = FakeStorage()
        original = state.oss_storage
        state.oss_storage = fake
        try:
            payload = {
                "model": "gpt-e2e",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": "https://biz.example.com/pic/1.png"}},
                        ],
                    }
                ],
            }
            with respx.mock:
                route = respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                    return_value=Response(200, json=CHAT_RESPONSE)
                )
                resp = client.post(
                    "/v1/chat/completions", json=payload, headers=invoke_headers(gateway_env["key"]["plaintext"])
                )
            assert resp.status_code == 200, resp.text
            assert len(fake.objects) == 0
            sent = json.loads(route.calls[0].request.content)
            assert sent["messages"][0]["content"][0]["image_url"]["url"] == "https://biz.example.com/pic/1.png"
        finally:
            state.oss_storage = original
