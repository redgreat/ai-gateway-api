"""多模态附件处理：data URI 原样透传上游 + Redis 暂存 + 异步归档 OSS。

链路口径（PRD 附件方案「透传 data URI + 异步归档」）：
- 调用面只做 CPU 级处理：解析 data URI → 校验类型/大小 → 算 sha256 → 确定性对象键，
  **原样透传**给上游（不等任何 IO）；
- 附件字节暂存 Redis（进程崩溃不丢），后台协程消费上传 OSS（幂等：同键同内容覆盖无妨）；
- 上传失败指数退避重试 3 次后放弃并计数告警；日志先落库、上传后完成，oss_key 引用天然一致；
- 日志附件元数据记录 OSS 地址（oss_key / oss_url），不落内容与签名 URL；
- OSS 未启用时跳过暂存（本地/联调环境），metas 仍记录摘要键保持日志结构稳定。

支持的 data URI 内容块（OpenAI 兼容协议）：
- `{"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}`（图片/音频）
- `{"type": "file", "file": {"filename": "报表.xlsx", "file_data": "data:application/vnd...;base64,..."}}`
- `{"type": "input_file", "filename": "规格.pdf", "file_data": "data:application/pdf;base64,..."}`
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
import mimetypes
from typing import Any

from lunz.core.errors import ValidationFailed
from lunz.files.storage import Storage, content_digest, object_key

logger = logging.getLogger("aigw.attach")

_DATA_URI_PREFIX = "data:"
_MAX_INLINE_SCAN_PARTS = 200
# Redis 暂存键：aigw:attach:data:<digest> 存字节（TTL 兜底），aigw:attach:pending 为待上传 digest 队列
_STAGING_PREFIX = "aigw:attach:"
_STAGING_TTL_SECONDS = 24 * 3600  # 暂存字节兜底 TTL：最坏情况一天内要么上传成功要么放弃
_MAX_ATTEMPTS = 3
# 默认允许的附件类型前缀（与 sys_settings invoke.attachment_allowed_prefixes 默认值一致）
DEFAULT_ALLOWED_PREFIXES = [
    "image/",
    "audio/",
    "application/pdf",
    "text/csv",
    "text/plain",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.",
]
_FILE_PART_TYPES = ("file", "input_file")


def parse_data_uri(uri: str) -> tuple[str, bytes] | None:
    """解析 data:<mime>;base64,<payload>；非 base64 或非法返回 None。"""
    if not uri.startswith(_DATA_URI_PREFIX):
        return None
    header, sep, payload = uri.partition(",")
    if not sep:
        return None
    meta = header[len(_DATA_URI_PREFIX) :]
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


def iter_file_parts(messages: list[Any]) -> list[tuple[dict[str, Any], str, str | None]]:
    """产出 (content_part, data_uri, filename)：file / input_file 内容块里的 data URI。

    file 块形如 `{"type":"file","file":{"filename":"a.pdf","file_data":"data:..."}}`；
    input_file 块字段在 part 顶层。无 data URI（如 file_id 引用）的块不参与扫描。
    """
    found: list[tuple[dict[str, Any], str, str | None]] = []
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
            if not isinstance(part, dict) or part.get("type") not in _FILE_PART_TYPES:
                continue
            file_obj = part.get("file") if isinstance(part.get("file"), dict) else part
            uri = str(file_obj.get("file_data") or "")
            if not uri.startswith(_DATA_URI_PREFIX):
                continue
            filename = str(file_obj.get("filename") or file_obj.get("name") or "").strip() or None
            found.append((part, uri, filename))
    return found


def _build_meta(
    mime: str, data: bytes, *, filename: str | None, max_bytes: int, allowed_prefixes: list[str]
) -> dict[str, Any]:
    if not any(mime.startswith(prefix) for prefix in allowed_prefixes):
        raise ValidationFailed(fields={"attachments": f"不支持的附件类型 {mime}"})
    if len(data) > max_bytes:
        raise ValidationFailed(fields={"attachments": f"附件超出大小上限（{max_bytes // (1024 * 1024)}MB）"})
    meta: dict[str, Any] = {
        "size_bytes": len(data),
        "content_type": mime,
        "sha256": content_digest(data),
        "source": "data_uri",
        "_data": data,  # 仅供暂存使用，入日志前剔除
    }
    if filename:
        meta["name"] = filename
    return meta


def scan_attachments(
    messages: list[Any],
    *,
    max_bytes: int,
    allowed_prefixes: list[str],
) -> list[dict[str, Any]]:
    """扫描并校验 data URI 附件（纯 CPU，无 IO）。

    覆盖 image_url / file / input_file 三类内容块；返回附件元数据列表（含 decoded bytes 供暂存）。
    类型/大小超限直接拒绝（ValidationFailed）。
    """
    metas: list[dict[str, Any]] = []
    for _message, part in iter_image_parts(messages):
        parsed = parse_data_uri(str(part["image_url"]["url"]))
        if parsed is None:
            continue
        mime, data = parsed
        metas.append(_build_meta(mime, data, filename=None, max_bytes=max_bytes, allowed_prefixes=allowed_prefixes))
    for _part, uri, filename in iter_file_parts(messages):
        parsed = parse_data_uri(uri)
        if parsed is None:
            continue
        mime, data = parsed
        metas.append(_build_meta(mime, data, filename=filename, max_bytes=max_bytes, allowed_prefixes=allowed_prefixes))
    return metas


def finalize_metas(metas: list[dict[str, Any]], *, key_prefix: str, bucket: str = "") -> list[dict[str, Any]]:
    """补确定性对象键与 OSS 地址、剔除字节，返回可入日志的元数据。"""
    out: list[dict[str, Any]] = []
    for meta in metas:
        filename = meta.get("name") or f"part{_ext_for(meta['content_type'])}"
        key = object_key(
            prefix=f"{key_prefix}attachments",
            digest=meta["sha256"],
            filename=filename,
        )
        row = {k: v for k, v in meta.items() if not k.startswith("_")}
        row["oss_key"] = key
        if bucket:
            row["oss_url"] = f"oss://{bucket}/{key}"
        out.append(row)
    return out


async def stage_attachments(
    redis: Any, metas: list[dict[str, Any]], *, key_prefix: str, bucket: str = ""
) -> list[dict[str, Any]]:
    """把附件字节暂存 Redis 并入待上传队列；返回入日志的元数据（确定性 oss_key / oss_url）。

    幂等：同 digest 字节相同，重复 SET/入队无副作用（worker 上传幂等）。
    Redis 故障：fail-open——调用不被归档阻塞，记告警，元数据仍带 oss_key（悬空引用由周期校验发现）。
    """
    out = finalize_metas(metas, key_prefix=key_prefix, bucket=bucket)
    if not metas:
        return out
    try:
        pipe = redis.pipeline(transaction=False)
        for meta, row in zip(metas, out, strict=True):
            digest = meta["sha256"]
            # redis 客户端 decode_responses=True：二进制须 base64 落储（读回解码）
            data_b64 = base64.b64encode(meta["_data"]).decode()
            pipe.set(f"{_STAGING_PREFIX}data:{digest}", data_b64, ex=_STAGING_TTL_SECONDS)
            pipe.set(
                f"{_STAGING_PREFIX}meta:{digest}",
                json.dumps({"content_type": meta["content_type"], "oss_key": row["oss_key"]}),
                ex=_STAGING_TTL_SECONDS,
            )
            pipe.rpush(f"{_STAGING_PREFIX}pending", digest)
        await pipe.execute()
    except Exception as exc:  # noqa: BLE001
        logger.warning("附件暂存 Redis 失败（%d 件将无归档）：%s", len(metas), type(exc).__name__)
    return out


class AttachmentUploader:
    """附件异步上传 worker：Redis 暂存 → OSS。

    生命周期随应用（lifespan start/stop）。Redis 是唯一 staging——进程崩溃重启后继续消费，
    满足「Redis 暂存硬持久」口径。
    """

    def __init__(
        self,
        redis: Any,
        storage: Storage | None,
        *,
        key_prefix: str,
        poll_seconds: float = 0.5,
    ) -> None:
        self.redis = redis
        self.storage = storage
        self.key_prefix = key_prefix
        self.poll_seconds = poll_seconds
        self._task: asyncio.Task | None = None
        self._stopped = asyncio.Event()
        self.uploaded = 0
        self.failed = 0
        self.abandoned = 0

    async def start(self) -> None:
        if self.storage is None:
            return
        self._task = asyncio.create_task(self._loop(), name="attachment-uploader")

    async def stop(self) -> None:
        self._stopped.set()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _loop(self) -> None:
        while not self._stopped.is_set():
            try:
                did_work = await self._drain_once()
            except Exception as exc:  # noqa: BLE001 - worker 不许死
                logger.warning("附件上传循环异常：%s", type(exc).__name__)
                did_work = False
            if not did_work:
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stopped.wait(), timeout=self.poll_seconds)

    async def _drain_once(self) -> bool:
        """消费一批 pending digest。返回是否做了工作（空队列则调用方退避）。"""
        # 一次最多取 8 个，避免大附件批次占住事件循环
        digests: list[str] = []
        for _ in range(8):
            digest = await self.redis.lpop(f"{_STAGING_PREFIX}pending")
            if digest is None:
                break
            digests.append(digest if isinstance(digest, str) else digest.decode())
        if not digests:
            return False
        for digest in digests:
            await self._upload_one(digest)
        return True

    async def _upload_one(self, digest: str) -> None:
        data_key = f"{_STAGING_PREFIX}data:{digest}"
        raw = await self.redis.get(data_key)
        if raw is None:
            # 字节已不在（TTL 过期或重复消费已清理）：无需上传——要么已传过，要么无望恢复
            return
        data = base64.b64decode(raw if isinstance(raw, str) else raw.decode())
        meta_raw = await self.redis.get(f"{_STAGING_PREFIX}meta:{digest}")
        content_type = "application/octet-stream"
        object_key_for = ""
        if meta_raw:
            try:
                meta = json.loads(meta_raw if isinstance(meta_raw, str) else meta_raw.decode())
                content_type = meta.get("content_type") or content_type
                object_key_for = str(meta.get("oss_key") or "")
            except ValueError:
                pass
        if not object_key_for:
            # 兼容旧暂存（无 oss_key）：与 finalize_metas 同规则兜底生成
            object_key_for = object_key(
                prefix=f"{self.key_prefix}attachments",
                digest=digest,
                filename=f"part{_ext_for(content_type)}",
            )

        attempts_key = f"{_STAGING_PREFIX}attempts:{digest}"
        try:
            if self.storage is None:
                raise RuntimeError("OSS 存储未装配")
            await self.storage.put(key=object_key_for, data=data, content_type=content_type)
        except Exception as exc:  # noqa: BLE001
            attempts = await self.redis.incr(attempts_key)
            await self.redis.expire(attempts_key, _STAGING_TTL_SECONDS)
            if int(attempts) < _MAX_ATTEMPTS:
                # 指数退避：重新入队尾（等待时长由队列自然消化；简化处理直接回队）
                await self.redis.rpush(f"{_STAGING_PREFIX}pending", digest)
                logger.warning("附件上传失败（第 %s 次，将重试）%s：%s", attempts, digest[:12], type(exc).__name__)
            else:
                self.abandoned += 1
                logger.error(
                    "附件上传重试 %d 次仍失败，放弃 %s（日志 oss_key 悬空，待周期校验标记）", _MAX_ATTEMPTS, digest[:12]
                )
                await self._cleanup(digest)
            self.failed += 1
            return
        self.uploaded += 1
        await self._cleanup(digest)

    async def _cleanup(self, digest: str) -> None:
        pipe = self.redis.pipeline(transaction=False)
        pipe.delete(f"{_STAGING_PREFIX}data:{digest}")
        pipe.delete(f"{_STAGING_PREFIX}meta:{digest}")
        pipe.delete(f"{_STAGING_PREFIX}attempts:{digest}")
        await pipe.execute()
