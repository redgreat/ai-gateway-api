"""worker 角色入口：procrastinate worker（探测 / 分区维护 / 模块统计）。

容器：AIGW_ROLE=worker。与 api 共用同一镜像与配置。
"""

from __future__ import annotations

import logging
import sys

from lunz.db.migrate import upgrade_on_startup
from lunz.logging.config import configure_logging, stop_logging

if sys.platform == "win32":
    import asyncio

    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

logger = logging.getLogger("aigw.worker")


async def run_worker() -> None:
    from app.config import init_settings

    settings = await init_settings()
    service = f"{settings.service_name}-worker"
    configure_logging(
        level=settings.logging.level,
        service=service,
        environment=settings.environment,
        json_output=settings.logging.json_output,
        logger_levels=settings.logging.levels,
        sls=settings.logging.sls_options(service),
    )

    problems = settings.validate_runtime_requirements(role="worker")
    if problems:
        for problem in problems:
            logger.error("启动校验：%s", problem)
        stop_logging()
        raise RuntimeError(f"启动校验失败：{'; '.join(problems)}")

    try:
        if settings.database.auto_migrate:
            report = await upgrade_on_startup(
                settings.database.dsn,
                script_location="db/migrations",
                lock_key=settings.database.migration_lock_key,
            )
            logger.info("数据库迁移完成：%s", ",".join(report.revisions_after))

        from lunz.db.jobs import create_job_app

        job_app = create_job_app(dsn=settings.database.dsn)
        from app.workers.tasks import register

        register(job_app)
        queues = [q.strip() for q in settings.worker.queues.split(",") if q.strip()]
        logger.info("worker 启动，队列：%s", ",".join(queues))
        async with job_app.open_async():
            await job_app.run_worker_async(queues=queues)
    finally:
        stop_logging()


if __name__ == "__main__":
    import asyncio

    asyncio.run(run_worker())
