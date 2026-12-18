"""容器 / 本地启动入口。

角色（AIGW_ROLE）：
- api（默认）：管理面 + 调用面 HTTP 服务；
- worker：后台任务（procrastinate worker + 周期任务）。

Windows 开发：psycopg 异步要求 SelectorEventLoop（uvicorn 在 Windows 默认即 selector，
这里显式设置，worker 路径自己跑 asyncio.run 也靠它）。
"""

from __future__ import annotations

import asyncio
import os
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


def main() -> None:
    role = os.environ.get("AIGW_ROLE", "api")
    if role == "worker":
        from app.worker_main import run_worker

        asyncio.run(run_worker())
        return

    import uvicorn

    from app.config import get_settings

    settings = get_settings()
    # Windows 开发：uvicorn 的 asyncio loop factory 在 win32 硬编码 ProactorEventLoop，
    # 而 psycopg 异步不支持 Proactor。loop="none" 让 uvicorn 不指定 factory，
    # asyncio.run 回落到上面设置的 WindowsSelectorEventLoopPolicy。Linux 用 auto（uvloop）。
    # reload=True：改 .py 自动重载（与 workers>1 互斥，开发默认 workers=1）。
    uvicorn.run(
        "app.main:app",
        host=settings.api.host,
        port=settings.api.port,
        workers=settings.api.workers,
        reload=True,
        factory=False,
        # 不让 uvicorn 安装自己的 Handler：启动与 access 日志统一走根日志器，
        # 才能同时进入 stdout 与可选 SLS 通道。
        log_config=None,
        loop="none" if sys.platform == "win32" else "auto",
    )


if __name__ == "__main__":
    main()
