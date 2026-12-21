"""FastAPI 应用组装：lifespan 管理连接池 / Redis / 快照 / 日志写入器 / 上游客户端。"""

from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as aioredis
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from lunz.db.migrate import upgrade_on_startup
from lunz.db.pool import create_pool
from lunz.fastapi.errors import install_error_handlers
from lunz.fastapi.health import build_health_router, clear_probes, register_probe
from lunz.fastapi.middleware import RequestContextMiddleware
from lunz.http import create_client
from lunz.logging.config import configure_logging, stop_logging

from app.config import Settings, get_settings, init_settings
from app.crypto import decode_master_key
from app.gateway.breaker import BreakerConfig, CircuitBreaker
from app.gateway.pipeline import GatewayPipeline
from app.gateway.ratelimit import RateLimiter
from app.gateway.sink import LogSink
from app.runtime.snapshot import SnapshotReloader, SnapshotStore

if sys.platform == "win32":
    import asyncio

    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

logger = logging.getLogger("aigw.main")


class AppState:
    """lifespan 组装出的运行时组件，挂 app.state。startup_components 完成后全部非空。"""

    def __init__(self) -> None:
        self.settings: Settings = None  # type: ignore[assignment]
        self.pool: Any = None
        self.redis: Any = None
        self.snapshot: SnapshotStore = None  # type: ignore[assignment]
        self.reloader: SnapshotReloader = None  # type: ignore[assignment]
        self.sink: LogSink = None  # type: ignore[assignment]
        self.pipeline: GatewayPipeline = None  # type: ignore[assignment]
        self.http_client: Any = None
        self.oss_storage: Any = None  # AliyunOssStorage | None（oss.enabled 时装配）
        self.attachment_uploader: Any = None  # AttachmentUploader（lifespan 装配）
        self.migration_head: str = ""
        self.migrated_revisions: list[str] = []


async def startup_components(app: FastAPI) -> AppState:
    state = AppState()
    settings = await init_settings()  # 配置中心两阶段装载（未启用时等价静态 load）
    state.settings = settings

    problems = settings.validate_runtime_requirements(role="api")
    if problems:
        for problem in problems:
            logger.error("启动校验：%s", problem)
        raise RuntimeError(f"启动校验失败：{'; '.join(problems)}")

    # 配置中心 overlay 已并入：按最终配置重建日志（含 SLS），关闭启动时临时控制台配置
    configure_logging(
        level=settings.logging.level,
        service=settings.service_name,
        environment=settings.environment,
        json_output=settings.logging.json_output,
        logger_levels=settings.logging.levels,
        sls=settings.logging.sls_options(settings.service_name),
    )

    # 1. 迁移先行（失败进程退出）
    if settings.database.auto_migrate:
        report = await upgrade_on_startup(
            settings.database.dsn,
            script_location="db/migrations",
            lock_key=settings.database.migration_lock_key,
        )
        state.migrated_revisions = report.revisions_after
        state.migration_head = ",".join(report.revisions_after)
        logger.info("数据库迁移完成：%s", state.migration_head)

    # 2. 连接池 / Redis
    state.pool = create_pool(
        settings.database.dsn,
        min_size=settings.database.pool_min,
        max_size=settings.database.pool_max,
    )
    state.redis = aioredis.from_url(settings.redis.url, decode_responses=True)

    # 3. 上游 HTTP 客户端（长生命周期连接池）
    state.http_client = create_client(
        timeout_connect=settings.upstream.connect_timeout_ms / 1000,
        timeout_read=settings.upstream.idle_timeout_ms / 1000,
        max_connections=200,
        headers={"User-Agent": settings.upstream.user_agent},
    )

    # 4. 快照（首载完成才收流量）
    master_key = decode_master_key(settings.security.channel_secret_key)
    state.snapshot = SnapshotStore(master_key=master_key)
    state.reloader = SnapshotReloader(
        state.pool,
        state.snapshot,
        poll_seconds=settings.runtime.snapshot_poll_seconds,
        notify_channel=settings.runtime.notify_channel,
    )
    await state.reloader.start()

    # 5. 日志写入器 / 限额 / 熔断 / pipeline
    state.sink = LogSink(state.pool)
    await state.sink.start()
    limiter = RateLimiter(state.redis, prefix=settings.redis.key_prefix + "rl:")
    breaker = CircuitBreaker(
        state.redis,
        BreakerConfig(
            failure_threshold=settings.upstream.breaker_failure_threshold,
            window_seconds=settings.upstream.breaker_window_seconds,
            open_seconds=settings.upstream.breaker_open_seconds,
        ),
        prefix=settings.redis.key_prefix + "cb:",
    )
    state.pipeline = GatewayPipeline(
        snapshot=state.snapshot,
        limiter=limiter,
        breaker=breaker,
        sink=state.sink,
        http_client=state.http_client,
        pepper=settings.security.api_key_pepper,
        max_retries=settings.upstream.max_retries_per_call,
    )

    # 6. OSS 存储（config.yml 硬性配置；启用才装配，启动即验证凭据格式）
    if settings.oss.enabled:
        if settings.oss.provider == "sts":
            from lunz.files.storage import StsOssStorage

            state.oss_storage = StsOssStorage(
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

            state.oss_storage = AliyunOssStorage(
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

    # 6.5 附件异步上传器：Redis 暂存 → OSS（OSS 未启用不启动，扫描侧降级为只校验透传）
    from app.gateway.attachments import AttachmentUploader

    state.attachment_uploader = AttachmentUploader(
        state.redis,
        state.oss_storage,
        key_prefix=settings.oss.normalized_key_prefix(),
    )
    await state.attachment_uploader.start()

    # 7. 就绪探针（lunz.fastapi 探活路由在 /ready 聚合执行）
    async def pg_probe() -> tuple[bool, str]:
        async with state.pool.connection() as conn:
            await conn.execute("SELECT 1")
        return True, ""

    async def redis_probe() -> tuple[bool, str]:
        await state.redis.ping()
        return True, ""

    def snapshot_probe() -> tuple[bool, str]:
        ok = state.snapshot.loaded.is_set()
        return ok, "" if ok else "快照未加载"

    register_probe("postgres", pg_probe)
    register_probe("redis", redis_probe)
    register_probe("snapshot", snapshot_probe)
    return state


async def shutdown_components(state: AppState) -> None:
    clear_probes()
    if getattr(state, "attachment_uploader", None):
        await state.attachment_uploader.stop()
    if state.sink:
        await state.sink.stop()
    if state.reloader:
        await state.reloader.stop()
    if state.http_client:
        await state.http_client.aclose()
    if state.redis:
        await state.redis.aclose()
    if state.pool:
        await state.pool.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        state = await startup_components(app)
    except Exception:
        stop_logging()
        raise
    app.state.aigw = state
    logger.info("ai-gateway-api 启动完成")
    try:
        yield
    finally:
        await shutdown_components(state)
        stop_logging()


def create_app() -> FastAPI:
    settings = get_settings()
    # 启动早期先装控制台日志，保证配置加载 / 校验失败时镜像里也能看到报错详情；
    # SLS 与最终 logger 级别在 lifespan 拿到远程配置后重建。
    configure_logging(
        level=settings.logging.level,
        service=settings.service_name,
        environment=settings.environment,
        json_output=settings.logging.json_output,
        logger_levels=settings.logging.levels,
    )
    app = FastAPI(
        title="AI Gateway",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.api.docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    from app.api.routes import (
        admin_auth,
        alerts,
        auth,
        call_logs,
        channels,
        dicts,
        invoke,
        keys,
        models,
        monitor,
        pricing,
        routing,
        settings,
        staff,
        stats,
        systems,
        ucs_proxy,
    )

    app.include_router(auth.router, prefix="/api/v1/user", tags=["auth"])
    app.include_router(admin_auth.router, prefix="/api/v1/admin", tags=["admin-auth"])
    app.include_router(channels.router, prefix="/api/v1/admin/channels", tags=["channels"])
    app.include_router(models.router, prefix="/api/v1/admin/model-aliases", tags=["models"])
    app.include_router(systems.router, prefix="/api/v1/admin/systems", tags=["systems"])
    app.include_router(keys.router, prefix="/api/v1/admin/api-keys", tags=["api-keys"])
    app.include_router(routing.router, prefix="/api/v1/admin", tags=["routing"])
    app.include_router(pricing.router, prefix="/api/v1/admin/price-policies", tags=["pricing"])
    app.include_router(staff.router, prefix="/api/v1/admin/staff", tags=["staff"])
    app.include_router(stats.router, prefix="/api/v1/admin/stats", tags=["stats"])
    app.include_router(call_logs.router, prefix="/api/v1/admin/call-logs", tags=["call-logs"])
    app.include_router(settings.router, prefix="/api/v1/admin/settings", tags=["settings"])
    app.include_router(dicts.router, prefix="/api/v1/admin", tags=["dicts"])
    app.include_router(ucs_proxy.router, prefix="/api/v1/admin", tags=["ucs-proxy"])
    app.include_router(monitor.router, prefix="/api/v1/admin/monitor", tags=["monitor"])
    app.include_router(alerts.router, prefix="/api/v1/admin", tags=["alerts"])
    app.include_router(invoke.router, prefix="/v1", tags=["invoke"])

    app.include_router(build_health_router())
    return app


app = create_app()
