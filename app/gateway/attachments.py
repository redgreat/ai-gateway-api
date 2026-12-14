"""多模态附件处理：data URI → OSS 上传 → 消息体 URL 改写。

调用面在转发上游前执行；附件元数据写入调用日志 attachments 列。
OSS 未启用时原样透传（本地/联调环境）。
"""

from __future__ import annotations

import base64
import binascii
import mimetypes
from typing import TYPE_CHECKING, Any

from lunz.core.errors import ValidationFailed
from lunz.files.storage import content_digest, object_key

if TYPE_CHECKING:
    from lunz.files.storage import AliyunOssStorage

_DATA_URI_PREFIX = "data:"
_MAX_INLINE_SCAN_PARTS = 200


def parse_data_uri(uri: str) -> tuple[str, bytes] | None:
    """解析 data:<mime>;base64,<payload>；非 base64 或非法返回 None。"""
    if not uri.startswith(_DATA_URI_PREFIX):
        return None
    header, sep, payload = uri.partition(",")
    if not sep:
        return None
    meta = header[len(_DATA_URI_PREFIX):]
    parts = meta.split(";")
    mime = parts[0] or "application/octet-stream"
    if "base64" not in parts[1:]:
        return None
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None
    return mime, data


def _ext_for(mime: str) -> str:
    return mimetypes.guess_extension(mime.split(";")[0].strip()) or ".bin"


def iter_image_parts(messages: list[Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """产出 (message, content_part) 对：content 为数组且 part.image_url.url 是 data URI。"""
    found: list[tuple[dict[str, Any], dict[str, Any]]] = []
    scanned = 0
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            scanned += 1
            if scanned > _MAX_INLINE_SCAN_PARTS:
                return found
            if not isinstance(part, dict):
                continue
            image = part.get("image_url")
            if isinstance(image, dict) and str(image.get("url") or "").startswith(_DATA_URI_PREFIX):
                found.append((message, part))
    return found


async def rewrite_attachments(
    messages: list[Any],
    *,
    storage: AliyunOssStorage,
    key_prefix: str,
    signed_url_ttl: int,
    max_bytes: int,
    allowed_prefixes: list[str],
) -> tuple[list[Any], list[dict[str, Any]]]:
    """上传 data URI 附件并改写为签名 URL。

    返回 (原 messages（就地改写）, 附件元数据列表)。元数据记录 OSS 对象键，
    不记录签名 URL（签名会过期，键是永久引用）。
    """
    metas: list[dict[str, Any]] = []
    for _message, part in iter_image_parts(messages):
        image = part["image_url"]
        parsed = parse_data_uri(str(image["url"]))
        if parsed is None:
            continue
        mime, data = parsed
        if not any(mime.startswith(prefix) for prefix in allowed_prefixes):
            raise ValidationFailed(fields={"attachments": f"不支持的附件类型 {mime}"})
        if len(data) > max_bytes:
            raise ValidationFailed(
                fields={"attachments": f"附件超出大小上限（{max_bytes // (1024 * 1024)}MB）"}
            )
        digest = content_digest(data)
        key = object_key(prefix=f"{key_prefix}attachments", digest=digest, filename=f"part{_ext_for(mime)}")
        await storage.put(key=key, data=data, content_type=mime)
        signed = await storage.signed_url(key=key, ttl_seconds=signed_url_ttl)
        image["url"] = signed
        metas.append(
            {
                "oss_key": key,
                "size_bytes": len(data),
                "content_type": mime,
                "sha256": digest,
                "source": "data_uri",
            }
        )
    return messages, metas
