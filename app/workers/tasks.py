"""worker 任务注册：渠道探测、分区维护、模块统计（procrastinate 周期调度）。"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("aigw.worker.tasks")


def register(app: Any) -> None:
    """把任务注册到 procrastinate App。worker_main 在创建 App 后调用。

    periodic 任务直接定义：到点即执行（分布式锁保证多副本只跑一次）。
    """

    @app.periodic(cron="* * * * *")
    @app.task(name="probe_channels", queue="probe")
    async def probe_channels(timestamp: int) -> None:
        """每分钟测连 ACTIVE 渠道，结果写库（供管理台展示）。"""
        from app.workers.probe import run_probe

        result = await run_probe()
        logger.info("probe_channels 完成：%s", result)

    @app.periodic(cron="17 3 * * *")
    @app.task(name="maintain_partitions", queue="default")
    async def maintain_partitions(timestamp: int) -> None:
        """每日凌晨预建未来分区、清理过期分区、检查 default 分区非空告警。"""
        from app.workers.partitions import run_partition_maintenance

        result = await run_partition_maintenance()
        logger.info("maintain_partitions 完成：%s", result)

    @app.periodic(cron="*/10 * * * *")
    @app.task(name="aggregate_modules", queue="default")
    async def aggregate_modules(timestamp: int) -> None:
        """每 10 分钟从调用日志聚合 (system, module) upsert 到 system_modules。"""
        from app.workers.modules import run_module_stats

        result = await run_module_stats()
        logger.info("aggregate_modules 完成：%s", result)
