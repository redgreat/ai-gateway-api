"""附件管线测试：data URI 扫描校验、确定性摘要键、Redis 暂存、异步上传。"""

from __future__ import annotations

import base64
from typing import Any

import fakeredis.aioredis
import pytest
from lunz.core.errors import ValidationFailed

from app.gateway.attachments import (
    DEFAULT_ALLOWED_PREFIXES,
    AttachmentUploader,
    finalize_metas,
    iter_file_parts,
    iter_image_parts,
    parse_data_uri,
    scan_attachments,
    stage_attachments,
)

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def make_data_uri(mime: str = "image/png", data: bytes = PNG_BYTES) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


class FakeStorage:
    """内存 OSS 替身：记录 put。"""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    async def put(self, *, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self.objects[key] = (data, content_type)
        return key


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


def scan_payload(url: str, **kwargs: Any) -> list[dict[str, Any]]:
    payload = chat_payload(url)
    kwargs.setdefault("max_bytes", 20 * 1024 * 1024)
    kwargs.setdefault("allowed_prefixes", ["image/", "audio/"])
    return scan_attachments(payload["messages"], **kwargs)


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


class TestScanAttachments:
    def test_valid_meta(self):
        metas = scan_payload(make_data_uri())
        assert len(metas) == 1
        meta = metas[0]
        assert meta["content_type"] == "image/png"
        assert meta["size_bytes"] == len(PNG_BYTES)
        assert meta["source"] == "data_uri"
        assert len(meta["sha256"]) == 64
        assert meta["_data"] == PNG_BYTES

    def test_disallowed_type_rejected(self):
        with pytest.raises(ValidationFailed):
            scan_payload(make_data_uri("application/pdf"))

    def test_oversize_rejected(self):
        with pytest.raises(ValidationFailed):
            scan_payload(make_data_uri(), max_bytes=10)


class TestFileParts:
    """文档类附件（file / input_file 内容块）：PDF / Excel 等 data URI。"""

    def _file_payload(self, *, filename: str, mime: str, data: bytes, part_type: str = "file") -> dict[str, Any]:
        uri = make_data_uri(mime, data)
        if part_type == "input_file":
            part: dict[str, Any] = {"type": "input_file", "filename": filename, "file_data": uri}
        else:
            part = {"type": "file", "file": {"filename": filename, "file_data": uri}}
        return {
            "model": "test-alias",
            "messages": [{"role": "user", "content": [{"type": "text", "text": "总结附件"}, part]}],
        }

    def test_scan_pdf_file_part(self):
        pdf = b"%PDF-1.4 fake"
        payload = self._file_payload(filename="规格说明.pdf", mime="application/pdf", data=pdf)
        assert len(iter_file_parts(payload["messages"])) == 1
        metas = scan_attachments(
            payload["messages"], max_bytes=20 * 1024 * 1024, allowed_prefixes=DEFAULT_ALLOWED_PREFIXES
        )
        assert len(metas) == 1
        meta = metas[0]
        assert meta["name"] == "规格说明.pdf"
        assert meta["content_type"] == "application/pdf"
        assert meta["size_bytes"] == len(pdf)
        assert meta["_data"] == pdf

    def test_scan_input_file_xlsx_part(self):
        xlsx = b"PK\x03\x04 fake xlsx"
        payload = self._file_payload(
            filename="报表.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            data=xlsx,
            part_type="input_file",
        )
        metas = scan_attachments(
            payload["messages"], max_bytes=20 * 1024 * 1024, allowed_prefixes=DEFAULT_ALLOWED_PREFIXES
        )
        assert metas[0]["name"] == "报表.xlsx"
        assert metas[0]["content_type"] == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    def test_file_without_data_uri_skipped(self):
        payload = {
            "model": "test-alias",
            "messages": [{"role": "user", "content": [{"type": "file", "file": {"file_id": "f-1"}}]}],
        }
        assert iter_file_parts(payload["messages"]) == []

    def test_file_type_disallowed_rejected(self):
        payload = self._file_payload(filename="a.zip", mime="application/zip", data=b"PK\x03\x04")
        with pytest.raises(ValidationFailed):
            scan_attachments(payload["messages"], max_bytes=20 * 1024 * 1024, allowed_prefixes=DEFAULT_ALLOWED_PREFIXES)


class TestFinalizeMetas:
    def test_deterministic_key(self):
        metas = scan_payload(make_data_uri())
        rows = finalize_metas(metas, key_prefix="gw/")
        assert len(rows) == 1
        row = rows[0]
        assert row["oss_key"].startswith("gw/attachments/")
        assert row["sha256"] in row["oss_key"]
        assert row["oss_key"].endswith(".png")
        assert "_data" not in row
        # 同内容同键（幂等前提）
        rows2 = finalize_metas(scan_payload(make_data_uri()), key_prefix="gw/")
        assert rows2[0]["oss_key"] == row["oss_key"]
        assert "oss_url" not in row

    def test_oss_url_with_bucket_and_filename(self):
        payload = {
            "model": "test-alias",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "file",
                            "file": {
                                "filename": "报表.xlsx",
                                "file_data": make_data_uri(
                                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", b"xlsx-bytes"
                                ),
                            },
                        }
                    ],
                }
            ],
        }
        metas = scan_attachments(
            payload["messages"], max_bytes=20 * 1024 * 1024, allowed_prefixes=DEFAULT_ALLOWED_PREFIXES
        )
        rows = finalize_metas(metas, key_prefix="gw/", bucket="vpshz-new")
        row = rows[0]
        assert row["name"] == "报表.xlsx"
        assert row["oss_key"].startswith("gw/attachments/")
        assert row["oss_key"].endswith("报表.xlsx")
        assert row["oss_url"] == f"oss://vpshz-new/{row['oss_key']}"


class TestStageAndUpload:
    async def test_stage_then_upload(self):
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        storage = FakeStorage()
        metas = scan_payload(make_data_uri())
        rows = await stage_attachments(redis, metas, key_prefix="gw/")
        assert rows[0]["oss_key"].startswith("gw/attachments/")

        # Redis 暂存：base64 字节 + meta（含 oss_key）+ pending 队列
        digest = rows[0]["sha256"]
        staged = await redis.get(f"aigw:attach:data:{digest}")
        assert staged is not None
        assert base64.b64decode(staged) == PNG_BYTES
        assert await redis.llen("aigw:attach:pending") == 1
        meta_raw = await redis.get(f"aigw:attach:meta:{digest}")
        assert rows[0]["oss_key"] in meta_raw

        # 上传器消费：字节到 OSS、暂存清理
        uploader = AttachmentUploader(redis, storage, key_prefix="gw/")
        assert await uploader._drain_once() is True
        assert len(storage.objects) == 1
        key, (data, mime) = next(iter(storage.objects.items()))
        assert data == PNG_BYTES
        assert mime == "image/png"
        assert key == rows[0]["oss_key"]  # 实际上传键与日志引用一致
        assert await redis.get(f"aigw:attach:data:{digest}") is None
        assert uploader.uploaded == 1

    async def test_upload_failure_retries_then_abandons(self):
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)

        class FailingStorage(FakeStorage):
            async def put(self, *, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
                raise ConnectionError("oss down")

        storage = FailingStorage()
        metas = scan_payload(make_data_uri())
        await stage_attachments(redis, metas, key_prefix="gw/")
        uploader = AttachmentUploader(redis, storage, key_prefix="gw/")
        # 三次失败：前两次回队，第三次放弃并清理
        assert await uploader._drain_once() is True  # 第 1 次失败回队
        assert await uploader._drain_once() is True  # 第 2 次失败回队
        assert await uploader._drain_once() is True  # 第 3 次放弃
        assert uploader.abandoned == 1
        assert len(storage.objects) == 0
        assert await redis.llen("aigw:attach:pending") == 0

    async def test_oss_disabled_no_uploader(self):
        """storage 为 None 时 start 不建任务（联调环境降级）。"""
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        uploader = AttachmentUploader(redis, None, key_prefix="gw/")
        await uploader.start()
        assert uploader._task is None
