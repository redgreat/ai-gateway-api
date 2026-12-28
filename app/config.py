"""配置唯一入口：环境变量 > 配置中心(可选) > YAML > 默认值（YAML 内 `${VAR}` 占位符会展开）。

密钥项启动时非空校验；业务代码禁止 os.getenv。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from lunz.config import LunzSettings
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from lunz.logging import SlsOptions


class ApiSettings(BaseModel):
    host: str = "0.0.0.0"  # noqa: S104 - 容器内必须监听所有接口
    port: int = 8080
    workers: int = 1
    # Swagger UI 默认关闭（生产不暴露交互式文档）；本地联调置 true 开 /docs
    docs_enabled: bool = False
    # 管理台与 API 不同域时填写前端源；空则放开（仅无凭证的本地联调）
    cors_origins: list[str] = Field(default_factory=list)


class DatabaseSettings(BaseModel):
    dsn: str = "postgresql://ai_gateway:change-me@127.0.0.1:5432/ai_gateway"
    pool_min: int = 1
    pool_max: int = 8
    auto_migrate: bool = True
    migration_lock_key: int = 727001


class RedisSettings(BaseModel):
    url: str = "redis://127.0.0.1:6379/0"
    key_prefix: str = "aigw:"


class UcsSettings(BaseModel):
    token_url: str = ""
    jwks_url: str = ""
    issuer: str = ""
    menus_url: str = ""
    client_id: str = ""
    client_secret: str = ""
    scopes: str = ""
    # UCS 角色码 -> 本系统角色码
    role_map: dict[str, str] = Field(default_factory=dict)
    # 至少持有其一才允许登录管理台；空 = 不限制
    required_roles: list[str] = Field(default_factory=list)
    jwks_cache_ttl: int = 300


class SecuritySettings(BaseModel):
    # API Key 哈希 pepper（HMAC 密钥）；必须配置
    api_key_pepper: str = ""
    # 渠道凭据 AES-256-GCM 主密钥（base64 编码 32 字节）；必须配置
    channel_secret_key: str = ""
    key_prefix: str = "sk-gw"
    admin_hmac_secrets: dict[str, str] = Field(default_factory=dict)


class SlsLoggingSettings(BaseModel):
    """阿里云日志服务直传配置；密钥走 `${ENV}` 占位符，不写入仓库。"""

    enabled: bool = False
    endpoint: str = ""
    project: str = ""
    logstore: str = ""
    access_key_id: str = ""
    access_key_secret: str = ""
    topic: str = ""  # 空则取 service_name
    source: str = ""  # 空则取主机名
    batch_size: int = 200
    flush_interval_seconds: float = 2.0
    queue_capacity: int = 10000
    max_retries: int = 3
    timeout_seconds: float = 5.0


class LoggingSettings(BaseModel):
    level: str = "INFO"
    json_output: bool = True
    # 按 logger 名覆盖级别，例如压住 httpx / litellm 噪音；未列出的继承 level
    levels: dict[str, str] = Field(default_factory=dict)
    sls: SlsLoggingSettings = Field(default_factory=SlsLoggingSettings)

    def sls_options(self, service: str) -> SlsOptions | None:
        """未启用返回 None；启用时转换为公共包 SlsOptions（延迟导入避免可选依赖前置）。"""
        if not self.sls.enabled:
            return None
        from lunz.logging import SlsOptions

        return SlsOptions(
            endpoint=self.sls.endpoint,
            project=self.sls.project,
            logstore=self.sls.logstore,
            access_key_id=self.sls.access_key_id,
            access_key_secret=self.sls.access_key_secret,
            topic=self.sls.topic or service,
            source=self.sls.source,
            batch_size=self.sls.batch_size,
            flush_interval_seconds=self.sls.flush_interval_seconds,
            queue_capacity=self.sls.queue_capacity,
            max_retries=self.sls.max_retries,
            timeout_seconds=self.sls.timeout_seconds,
        )


class RuntimeSettings(BaseModel):
    # 配置快照：LISTEN/NOTIFY + 兜底轮询
    snapshot_poll_seconds: int = 60
    notify_channel: str = "config_changed"
    snapshot_load_timeout: float = 10.0


class UpstreamSettings(BaseModel):
    # 每个 API 进程独立。单渠道默认最多占模型池的 90%，剩余连接可服务其他渠道。
    max_connections: int = Field(default=200, ge=1)
    max_keepalive: int = Field(default=64, ge=0)
    pool_timeout_ms: int = Field(default=250, ge=1)
    max_concurrent_per_channel: int | None = Field(default=None, ge=1)

    @property
    def channel_limit(self) -> int:
        return min(self.max_connections, self.max_concurrent_per_channel or max(1, self.max_connections * 9 // 10))

    connect_timeout_ms: int = 10000
    first_token_timeout_ms: int = 60000
    idle_timeout_ms: int = 120000
    max_retries_per_call: int = 2
    breaker_failure_threshold: int = 5
    breaker_window_seconds: int = 60
    breaker_open_seconds: int = 30
    user_agent: str = "ai-gateway/0.1"


class RateLimitSettings(BaseModel):
    enabled: bool = True
    default_rpm: int = 600
    default_tpm: int = 1_000_000


class WorkerSettings(BaseModel):
    probe_interval_seconds: int = 60
    probe_timeout_ms: int = 8000
    probe_enabled: bool = True
    partition_ahead_months: int = 2
    partition_retention_days: int = 180
    module_stats_interval_minutes: int = 10
    queues: str = "default,probe"


class MetricsSettings(BaseModel):
    enabled: bool = True
    path: str = "/metrics"


class OssSettings(BaseModel):
    """OSS 对象存储（config.yml 硬性配置，修改需重启）。附件 data URI 上传与签名改写。

    provider=direct：长效 AK/SK 直连（AliyunOssStorage）；
    provider=sts：公司 sre-open-api 签发 STS 临时凭证（StsOssStorage），内网推荐。
    """

    enabled: bool = False
    provider: Literal["direct", "sts"] = "direct"
    # 对象键环境前缀（如 aigw/fat/）；空则不加
    key_prefix: str = ""
    # 面向上游的签名 GET URL 有效期（秒），须覆盖上游拉取窗口
    signed_url_ttl: int = 3600
    # direct 模式
    endpoint: str = ""
    bucket: str = ""
    access_key_id: str = ""
    access_key_secret: str = ""
    # sts 模式（公司 sre-open-api）
    identity_url: str = ""
    client_id: str = ""
    client_secret: str = ""
    scope: str = ""
    sts_url: str = ""
    app_code: str = ""

    def normalized_key_prefix(self) -> str:
        raw = self.key_prefix.strip().lstrip("/")
        return raw + "/" if raw and not raw.endswith("/") else raw


class Settings(LunzSettings):
    model_config = LunzSettings.model_config.copy()
    model_config["env_prefix"] = "AIGW_"

    service_name: str = "ai-gateway-api"
    environment: str = "dev"

    api: ApiSettings = Field(default_factory=ApiSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    ucs: UcsSettings = Field(default_factory=UcsSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    runtime: RuntimeSettings = Field(default_factory=RuntimeSettings)
    upstream: UpstreamSettings = Field(default_factory=UpstreamSettings)
    ratelimit: RateLimitSettings = Field(default_factory=RateLimitSettings)
    worker: WorkerSettings = Field(default_factory=WorkerSettings)
    metrics: MetricsSettings = Field(default_factory=MetricsSettings)
    oss: OssSettings = Field(default_factory=OssSettings)

    def validate_runtime_requirements(self, *, role: str) -> list[str]:
        """启动前校验：返回缺失 / 异常项列表（空 = 通过）。"""
        problems: list[str] = []
        if not self.security.api_key_pepper:
            problems.append("security.api_key_pepper 未配置（API Key 哈希 pepper）")
        if not self.security.channel_secret_key:
            problems.append("security.channel_secret_key 未配置（渠道凭据主密钥）")
        if self.logging.sls.enabled:
            for field_name in ("endpoint", "project", "logstore", "access_key_id", "access_key_secret"):
                if not getattr(self.logging.sls, field_name):
                    problems.append(f"logging.sls.{field_name} 未配置（logging.sls.enabled=true 时必填）")
        if self.oss.enabled:
            if self.oss.provider == "sts":
                required = (
                    "identity_url",
                    "client_id",
                    "client_secret",
                    "scope",
                    "sts_url",
                    "app_code",
                    "bucket",
                )
            else:
                required = ("endpoint", "bucket", "access_key_id", "access_key_secret")
            for field_name in required:
                if not getattr(self.oss, field_name):
                    problems.append(f"oss.{field_name} 未配置（oss.enabled=true/{self.oss.provider} 时必填）")
        if role == "api":
            if not self.ucs.token_url:
                problems.append("ucs.token_url 未配置")
            if not self.ucs.jwks_url:
                problems.append("ucs.jwks_url 未配置")
            if not self.ucs.client_id:
                problems.append("ucs.client_id 未配置")
            if not self.ucs.client_secret:
                problems.append("ucs.client_secret 未配置")
        return problems


# 进程级配置实例：首访静态装载（YAML+env），入口初始化后可含配置中心 overlay。
# 不直接用 lru_cache：需要「先 bootstrap、lifespan 里异步拉远程、再全局替换」两段式。
_settings_instance: Settings | None = None


def get_settings() -> Settings:
    """读当前配置。init_settings() 之前的调用拿到的是静态层（YAML+env）。"""
    global _settings_instance
    if _settings_instance is None:
        _settings_instance = Settings.load()  # type: ignore[assignment]
    return _settings_instance


async def init_settings() -> Settings:
    """入口初始化（api lifespan / worker main 最早期调用）：

    config_center.enabled=True 时从配置中心（Apollo/Nacos）拉取 overlay 并入，
    替换进程级实例——此后所有 get_settings() 拿到的都是含远程配置的完整实例。
    未启用时等价于静态 load，零开销零行为变化。
    """
    global _settings_instance
    _settings_instance = await Settings.load_remote()  # type: ignore[assignment]
    return _settings_instance


def reset_settings_cache() -> None:
    global _settings_instance
    _settings_instance = None


def configure_app_logging(settings: Settings, service: str, *, early: bool = False) -> None:
    """按已安装的 lunz-logging 签名初始化日志。

    制品库已发布的 0.1.0.dev0 没有 logger_levels / sls；本地未发布的 dev1 才有。
    镜像按 uv.lock 装旧版，直接传新参数会在 import app 时启动失败。
    """
    import inspect
    import logging

    from lunz.logging.config import configure_logging

    kwargs: dict[str, object] = {
        "level": settings.logging.level,
        "service": service,
        "environment": settings.environment,
        "json_output": settings.logging.json_output,
    }
    params = inspect.signature(configure_logging).parameters
    if "logger_levels" in params:
        kwargs["logger_levels"] = settings.logging.levels
    else:
        for name, configured_level in settings.logging.levels.items():
            logging.getLogger(name).setLevel(configured_level.upper())
    if not early and "sls" in params:
        sls = settings.logging.sls_options(service)
        if sls is not None:
            kwargs["sls"] = sls
    elif not early and settings.logging.sls.enabled:
        logging.getLogger("aigw.config").warning("当前 lunz-logging 不支持 SLS，已跳过直传")
    configure_logging(**kwargs)
