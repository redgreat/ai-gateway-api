"""附件管线测试：data URI 解析、OSS 改写、大小/类型校验。"""

from __future__ import annotations

import base64
from typing import Any

import pytest

from app.gateway.attachments import iter_image_parts, parse_data_uri, rewrite_attachments

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def make_data_uri(mime: str = "image/png", data: bytes = PNG_BYTES) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


class FakeStorage:
    """内存 OSS 替身：记录 put，签名 URL 可预测。"""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    async def put(self, *, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self.objects[key] = (data, content_type)
        return key

    async def signed_url(self, *, key: str, ttl_seconds: int = 3600) -> str:
        return f"https://oss.example.com/{key}?sign=fake&ttl={ttl_seconds}"


def chat_payload(url: str) -> dict[str, Any]:
    return {
        "model": "test-alias",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "这张图是什么"},
                    {"type": "image_url", "image_url": {"url": url}},
                ],
            }
        ],
    }


class TestParseDataUri:
    def test_valid_png(self):
        result = parse_data_uri(make_data_uri())
        assert result is not None
        mime, data = result
        assert mime == "image/png"
        assert data == PNG_BYTES

    def test_non_data_uri(self):
        assert parse_data_uri("https://example.com/a.png") is None

    def test_non_base64(self):
        assert parse_data_uri("data:text/plain,hello") is None

    def test_invalid_base64(self):
        assert parse_data_uri("data:image/png;base64,!!!invalid!!!") is None


class TestIterImageParts:
    def test_finds_data_uri_parts(self):
        payload = chat_payload(make_data_uri())
        found = iter_image_parts(payload["messages"])
        assert len(found) == 1

    def test_skips_http_urls(self):
        payload = chat_payload("https://example.com/a.png")
        assert iter_image_parts(payload["messages"]) == []

    def test_skips_string_content(self):
        assert iter_image_parts([{"role": "user", "content": "纯文本"}]) == []


class TestRewriteAttachments:
    async def test_upload_and_rewrite(self):
        storage = FakeStorage()
        payload = chat_payload(make_data_uri())
        messages, metas = await rewrite_attachments(
            payload["messages"],
            storage=storage,  # type: ignore[arg-type]
            key_prefix="aigw/fat/",
            signed_url_ttl=3600,
            max_bytes=20 * 1024 * 1024,
            allowed_prefixes=["image/"],
        )
        assert len(metas) == 1
        meta = metas[0]
        assert meta["content_type"] == "image/png"
        assert meta["size_bytes"] == len(PNG_BYTES)
        assert meta["oss_key"].startswith("aigw/fat/attachments/")
        assert meta["source"] == "data_uri"
        # 消息体被改写为签名 URL
        rewritten = messages[0]["content"][1]["image_url"]["url"]
        assert rewritten.startswith("https://oss.example.com/")
        assert "base64" not in rewritten
        # 存储内容一致
        assert len(storage.objects) == 1
        stored_data, stored_mime = next(iter(storage.objects.values()))
        assert stored_data == PNG_BYTES
        assert stored_mime == "image/png"

    async def test_dedup_key_same_content(self):
        """同样内容 digest 相同，对象键相同（幂等覆盖）。"""
        storage = FakeStorage()
        uri = make_data_uri()
        payload = chat_payload(uri)
        payload["messages"].append(
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": uri}},
                ],
            }
        )
        _, metas = await rewrite_attachments(
            payload["messages"],
            storage=storage,  # type: ignore[arg-type]
            key_prefix="p/",
            signed_url_ttl=3600,
            max_bytes=20 * 1024 * 1024,
            allowed_prefixes=["image/"],
        )
        assert len(metas) == 2
        assert metas[0]["oss_key"] == metas[1]["oss_key"]
        assert len(storage.objects) == 1

    async def test_reject_oversize(self):
        storage = FakeStorage()
        payload = chat_payload(make_data_uri())
        from lunz.core.errors import ValidationFailed

        with pytest.raises(ValidationFailed) as exc_info:
            await rewrite_attachments(
                payload["messages"],
                storage=storage,  # type: ignore[arg-type]
                key_prefix="p/",
                signed_url_ttl=3600,
                max_bytes=10,  # PNG 超过 10 字节
                allowed_prefixes=["image/"],
            )
        assert "上限" in str(exc_info.value.details)

    async def test_reject_disallowed_type(self):
        storage = FakeStorage()
        payload = chat_payload(make_data_uri(mime="application/pdf", data=b"%PDF-1.4"))
        from lunz.core.errors import ValidationFailed

        with pytest.raises(ValidationFailed) as exc_info:
            await rewrite_attachments(
                payload["messages"],
                storage=storage,  # type: ignore[arg-type]
                key_prefix="p/",
                signed_url_ttl=3600,
                max_bytes=20 * 1024 * 1024,
                allowed_prefixes=["image/"],
            )
        assert "不支持" in str(exc_info.value.details)
