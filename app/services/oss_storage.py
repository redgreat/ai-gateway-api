"""OSS 存储装配：API 启动与 worker 定时任务共用，避免两处配置逻辑漂移。"""

from __future__ import annotations

import logging
from typing import Any

from app.config import Settings

logger = logging.getLogger("aigw.oss")


def build_oss_storage(settings: Settings) -> Any | None:
    """按配置装配 Storage；未启用返回 None。凭据格式问题在启动/任务执行时抛出。"""
    if not settings.oss.enabled:
        return None
    if settings.oss.provider == "sts":
        from lunz.files.storage import StsOssStorage

        storage = StsOssStorage(
            identity_url=settings.oss.identity_url,
            client_id=settings.oss.client_id,
            client_secret=settings.oss.client_secret,
            scope=settings.oss.scope,
            sts_url=settings.oss.sts_url,
            bucket=settings.oss.bucket,
            app_code=settings.oss.app_code,
        )
    else:
        from lunz.files.storage import AliyunOssStorage

        storage = AliyunOssStorage(
            access_key_id=settings.oss.access_key_id,
            access_key_secret=settings.oss.access_key_secret,
            endpoint=settings.oss.endpoint,
            bucket=settings.oss.bucket,
        )
    logger.info(
        "OSS 存储已装配：provider=%s bucket=%s prefix=%s",
        settings.oss.provider,
        settings.oss.bucket,
        settings.oss.normalized_key_prefix(),
    )
    return storage
