"""模型调用日志响应模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import IPvAnyAddress

from app.api.schemas.common import ApiModel


class AttachmentMeta(ApiModel):
    """调用日志附件元数据（不落内容；data_uri 归档 OSS 记 oss_key/oss_url，header 留痕记 name/type/size/ref）。"""

    source: str | None = None
    name: str | None = None
    type: str | None = None
    size: int | None = None
    ref: str | None = None
    content_type: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    oss_key: str | None = None
    oss_url: str | None = None


class CallLog(ApiModel):
    """模型调用日志。"""

    id: int
    created_at: datetime
    request_id: str
    finished_at: datetime | None = None
    api_key_id: str | None = None
    key_prefix: str | None = None
    alias: str | None = None
    alias_revision_no: int | None = None
    channel_id: str | None = None
    channel_model_id: str | None = None
    upstream_model: str | None = None
    attempts: list[dict[str, Any]] | None = None
    endpoint: str
    is_stream: bool
    system_code: str | None = None
    system_name: str | None = None
    module: str | None = None
    module_name: str | None = None
    user_login: str | None = None
    user_name: str | None = None
    source_missing: list[str] | None = None
    trace_id: str | None = None
    is_retry: bool | None = None
    sdk_version: str | None = None
    client_ip: IPvAnyAddress | None = None
    attachments: list[AttachmentMeta] | None = None
    ext: dict[str, Any] | None = None
    status: str
    http_status: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    reject_layer: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cached_tokens: int | None = None
    total_tokens: int | None = None
    usage_source: str | None = None
    latency_ms: int | None = None
    ttft_ms: int | None = None
    price_version_id: str | None = None
    input_cost: float | None = None
    output_cost: float | None = None
    total_cost: float | None = None
    cost_status: str | None = None


class ArchiveManifest(ApiModel):
    """冷数据 OSS 归档段清单。"""

    id: int
    segment_start: datetime
    segment_end: datetime
    oss_key: str
    row_count: int
    file_bytes: int
    state: str
    archived_at: datetime
    restored_at: datetime | None = None
    restore_count: int
    archive_count: int
