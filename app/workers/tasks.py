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

    @app.periodic(cron="31 2 * * *")
    @app.task(name="archive_cold_logs", queue="default")
    async def archive_cold_logs(timestamp: int) -> None:
        """每日凌晨冷数据归档：分段打包上传 OSS 并删除；恢复超时段回冷。"""
        from app.workers.archive import run_cold_archive

        result = await run_cold_archive()
        if result.get("archive", {}).get("segments") or result.get("rearchive", {}).get("rearchived"):
            logger.info("archive_cold_logs 完成：%s", result)

    @app.periodic(cron="*/10 * * * *")
    @app.task(name="aggregate_modules", queue="default")
    async def aggregate_modules(timestamp: int) -> None:
        """每 10 分钟从调用日志聚合 (system, module) upsert 到 system_modules。"""
        from app.workers.modules import run_module_stats

        result = await run_module_stats()
        logger.info("aggregate_modules 完成：%s", result)

    @app.periodic(cron="23 9 * * *")
    @app.task(name="scan_key_expiry", queue="default")
    async def scan_key_expiry(timestamp: int) -> None:
        """每日上午扫描临期 ACTIVE Key，企业微信群预警（同 Key 每日去重）。"""
        from app.workers.alerts import run_key_expiry_scan

        result = await run_key_expiry_scan()
        logger.info("scan_key_expiry 完成：%s", result)

    @app.periodic(cron="* * * * *")
    @app.task(name="evaluate_alert_rules", queue="default")
    async def evaluate_alert_rules(timestamp: int) -> None:
        """每分钟评估预警规则：窗口扫描调用日志，命中且冷却期外推送绑定对象。"""
        from app.workers.alerts import run_evaluate_rules

        result = await run_evaluate_rules()
        if result.get("triggered"):
            logger.info("evaluate_alert_rules 完成：%s", result)

    @app.periodic(cron="41 9 * * *")
    @app.task(name="scan_personal_key_abuse", queue="default")
    async def scan_personal_key_abuse(timestamp: int) -> None:
        """每日统计个人 Key 滥用占比（近 7 天携带系统字段），超阈值预警。"""
        from app.workers.alerts import run_personal_key_abuse_scan

        result = await run_personal_key_abuse_scan()
        logger.info("scan_personal_key_abuse 完成：%s", result)
