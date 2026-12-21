"""worker：冷数据归档 OSS + 恢复段回冷。

每日任务：
1. 读 sys_settings 最新归档参数（archive.*）；
2. 把满足冷数据天数的时间段打包上传 OSS，成功后从 hypertable 删除；
3. 把恢复后超过保留时长的段重新回冷（只删库内数据，OSS 对象保留）。

OSS 未启用 / 归档开关关闭时直接跳过，不影响其他 worker 任务。
"""

from __future__ import annotations

from typing import Any

from lunz.db.pool import create_pool

from app.config import get_settings
from app.services.archive_service import archive_cold_segments, read_archive_settings, rearchive_expired_restores
from app.services.oss_storage import build_oss_storage


async def run_cold_archive() -> dict[str, Any]:
    settings = get_settings()
    pool = create_pool(settings.database.dsn, min_size=1, max_size=2)
    try:
        storage = build_oss_storage(settings)
        async with pool.connection() as conn:
            cfg = await read_archive_settings(conn)
            result: dict[str, Any] = {
                "enabled": cfg["enabled"],
                "storage_ready": storage is not None,
                "archive": {"segments": [], "errors": []},
                "rearchive": {"rearchived": [], "errors": []},
            }
            if cfg["enabled"]:
                result["rearchive"] = await rearchive_expired_restores(
                    conn, restore_ttl_hours=cfg["restore_ttl_hours"]
                )
            result["archive"] = await archive_cold_segments(
                conn, storage, key_prefix=settings.oss.normalized_key_prefix(), cfg=cfg
            )
            return result
    finally:
        await pool.close()
