"""附件异步归档端到端：data URI 原样透传上游 + Redis 暂存 + 元数据落调用日志。

OSS 存储用内存替身注入 app.state（不依赖真实 OSS）。上传由 AttachmentUploader 异步消费，
测试直接驱动 _drain_once 验证端到端一致性（日志 oss_key 与上传键相同）。
"""

from __future__ import annotations

import base64
import json

import pytest
import respx
from conftest import CHAT_RESPONSE, UPSTREAM_BASE, invoke_headers, wait_sink
from httpx import Response
from lunz.files.storage import StorageError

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

    async def get(self, *, key: str) -> bytes:
        if key not in self.objects:
            raise StorageError(f"对象不存在：{key}")
        return self.objects[key][0]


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
    async def test_data_uri_passthrough_and_staged(self, gateway_env) -> None:  # noqa: F811
        """新链路核心：原样透传 + Redis 暂存 + 异步上传 + 日志确定性键。"""
        client = gateway_env["client"]
        state = client.app.state.aigw

        fake = FakeStorage()
        original_storage = state.oss_storage
        original_uploader_storage = state.attachment_uploader.storage
        state.oss_storage = fake
        state.attachment_uploader.storage = fake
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

            # 1. 上游收到原样 data URI（不再改写签名 URL，调用面零 IO）
            sent = json.loads(route.calls[0].request.content)
            url = sent["messages"][0]["content"][1]["image_url"]["url"]
            assert url.startswith("data:image/png;base64,")

            # 2. Redis 暂存已入队（异步上传前）
            assert await state.redis.llen("aigw:attach:pending") >= 1

            # 3. 驱动上传器消费：字节入 OSS，键与日志一致
            await state.attachment_uploader._drain_once()
            assert len(fake.objects) == 1
            oss_key, (data, mime) = next(iter(fake.objects.items()))
            assert data == PNG_BYTES
            assert mime == "image/png"

            # 4. 调用日志 attachments 元数据：确定性摘要键与上传键相同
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
            assert meta["oss_key"] == oss_key
            assert meta["source"] == "data_uri"
        finally:
            state.oss_storage = original_storage
            state.attachment_uploader.storage = original_uploader_storage

    async def test_oss_disabled_validated_and_logged_without_key(self, gateway_env) -> None:  # noqa: F811
        """OSS 未装配时（默认）：校验照做、原样透传、元数据留痕但无 oss_key。"""
        client = gateway_env["client"]
        state = client.app.state.aigw
        assert state.oss_storage is None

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
        attachments = row["attachments"]
        assert isinstance(attachments, list) and len(attachments) == 1
        assert "oss_key" not in attachments[0]
        assert attachments[0]["sha256"]

    async def test_http_image_url_untouched(self, gateway_env) -> None:  # noqa: F811
        """已是 http URL 的图片不参与扫描，原样转发、无附件留痕。"""
        client = gateway_env["client"]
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
        sent = json.loads(route.calls[0].request.content)
        assert sent["messages"][0]["content"][0]["image_url"]["url"] == "https://biz.example.com/pic/1.png"

        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute("SELECT attachments FROM model_call_logs ORDER BY id DESC LIMIT 1")
            row = await cur.fetchone()
        assert row["attachments"] is None

    async def test_header_attachments_and_ext_fields_logged(self, gateway_env) -> None:  # noqa: F811
        """X-GW-Attachments / X-GW-Ext-* 留痕：合并入 attachments（source=header）、ext 落 ext 列。"""
        client = gateway_env["client"]
        import json as jsonlib

        header_meta = jsonlib.dumps(
            [{"name": "规格说明.pdf", "type": "application/pdf", "size": 2048, "ref": "oss://biz/1.pdf"}]
        )
        with respx.mock:
            respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(return_value=Response(200, json=CHAT_RESPONSE))
            resp = client.post(
                "/v1/chat/completions",
                json={"model": "gpt-e2e", "messages": [{"role": "user", "content": "hi"}]},
                headers=invoke_headers(
                    gateway_env["key"]["plaintext"],
                    **{
                        "X-GW-Attachments": header_meta,
                        "X-GW-Ext-biz-line": "sales",
                        "X-GW-Ext-scene": "test",
                    },
                ),
            )
        assert resp.status_code == 200, resp.text
        await wait_sink(client)
        async with gateway_env["pool"].connection() as conn:
            cur = await conn.execute("SELECT attachments, ext FROM model_call_logs ORDER BY id DESC LIMIT 1")
            row = await cur.fetchone()
        attachments = row["attachments"]
        assert isinstance(attachments, list) and len(attachments) == 1
        assert attachments[0]["source"] == "header"
        assert attachments[0]["name"] == "规格说明.pdf"
        assert attachments[0]["ref"] == "oss://biz/1.pdf"
        ext = row["ext"]
        assert ext["biz-line"] == "sales"
        assert ext["scene"] == "test"

    async def test_pdf_file_part_archived_and_downloadable(self, gateway_env, admin_token, monkeypatch) -> None:  # noqa: F811
        """个人调用带 PDF/Excel 附件：原样透传 + 归档 OSS + 日志记 OSS 地址 + 管理台下载。"""
        client = gateway_env["client"]
        state = client.app.state.aigw
        fake = FakeStorage()
        original_storage = state.oss_storage
        original_uploader_storage = state.attachment_uploader.storage
        state.oss_storage = fake
        state.attachment_uploader.storage = fake
        monkeypatch.setattr(state.settings.oss, "bucket", "test-bucket")
        pdf_bytes = b"%PDF-1.4 quarterly report"
        uri = "data:application/pdf;base64," + base64.b64encode(pdf_bytes).decode()
        payload = {
            "model": "gpt-e2e",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "总结这份附件"},
                        {"type": "file", "file": {"filename": "季度报表.pdf", "file_data": uri}},
                    ],
                }
            ],
        }
        try:
            with respx.mock:
                route = respx.post(f"{UPSTREAM_BASE}/v1/chat/completions").mock(
                    return_value=Response(200, json=CHAT_RESPONSE)
                )
                resp = client.post(
                    "/v1/chat/completions", json=payload, headers=invoke_headers(gateway_env["key"]["plaintext"])
                )
            assert resp.status_code == 200, resp.text
            # 原样透传：上游收到的 file 内容块与 data URI 不变
            sent = json.loads(route.calls[0].request.content)
            file_part = sent["messages"][0]["content"][1]["file"]
            assert file_part["filename"] == "季度报表.pdf"
            assert file_part["file_data"].startswith("data:application/pdf;base64,")

            # 异步上传：字节入 OSS，键与日志 oss_key 一致
            await state.attachment_uploader._drain_once()
            assert len(fake.objects) == 1
            oss_key, (data, mime) = next(iter(fake.objects.items()))
            assert data == pdf_bytes and mime == "application/pdf"
            assert oss_key.endswith("季度报表.pdf")

            await wait_sink(client)
            async with gateway_env["pool"].connection() as conn:
                cur = await conn.execute("SELECT request_id, attachments FROM model_call_logs ORDER BY id DESC LIMIT 1")
                row = await cur.fetchone()
            assert row is not None
            meta = row["attachments"][0]
            assert meta["name"] == "季度报表.pdf"
            assert meta["content_type"] == "application/pdf"
            assert meta["oss_key"] == oss_key
            assert meta["oss_url"] == f"oss://test-bucket/{oss_key}"

            # 管理台下载：按日志元数据从 OSS 取回，带原文件名
            dl = client.get(
                f"/api/v1/admin/call-logs/{row['request_id']}/attachments/0/download",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert dl.status_code == 200, dl.text
            assert dl.content == pdf_bytes
            assert dl.headers["content-type"].startswith("application/pdf")
            assert "attachment;" in dl.headers["content-disposition"]
            assert "%E5%AD%A3%E5%BA%A6%E6%8A%A5%E8%A1%A8.pdf" in dl.headers["content-disposition"]

            # 越界索引 404
            missing = client.get(
                f"/api/v1/admin/call-logs/{row['request_id']}/attachments/9/download",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert missing.status_code == 404
        finally:
            state.oss_storage = original_storage
            state.attachment_uploader.storage = original_uploader_storage

    async def test_oversize_attachment_rejected(self, gateway_env) -> None:  # noqa: F811
        """超大小上限拒绝（校验不依赖 OSS）。"""
        client = gateway_env["client"]
        big = b"x" * (21 * 1024 * 1024)
        uri = "data:image/png;base64," + base64.b64encode(big).decode()
        payload = {
            "model": "gpt-e2e",
            "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": uri}}]}],
        }
        resp = client.post(
            "/v1/chat/completions", json=payload, headers=invoke_headers(gateway_env["key"]["plaintext"])
        )
        assert resp.status_code == 422  # ValidationFailed：附件超限
        assert "上限" in resp.text
