"""系统监控响应模型。"""

from __future__ import annotations

from app.api.schemas.common import ApiModel


class ProcessInfo(ApiModel):
    """进程指标。"""

    pid: int
    cpu_percent: float
    rss_bytes: int
    vms_bytes: int
    threads: int
    uptime_seconds: float
    python: str
    executable: str


class DiskInfo(ApiModel):
    """磁盘指标；读取失败时各字段为空。"""

    total_bytes: int | None = None
    used_bytes: int | None = None
    free_bytes: int | None = None
    percent: float | None = None


class HostInfo(ApiModel):
    """主机指标。"""

    cpu_percent: float
    cpu_count_logical: int | None = None
    cpu_count_physical: int | None = None
    mem_total_bytes: int
    mem_used_bytes: int
    mem_percent: float
    boot_time_unix: float
    platform: str
    disk: DiskInfo


class DependencyProbe(ApiModel):
    """依赖探测结果。"""

    ok: bool
    latency_ms: float | None = None
    error: str | None = None


class Dependencies(ApiModel):
    """依赖健康。"""

    postgres: DependencyProbe
    redis: DependencyProbe


class SnapshotInfo(ApiModel):
    """运行时快照规模（未装配时只有 loaded=false）。"""

    loaded: bool
    generation: int | None = None
    config_version: str | None = None
    active_versions: dict[str, int] | None = None
    channels: int | None = None
    channel_models: int | None = None
    aliases: int | None = None
    rules: int | None = None
    kills: int | None = None
    systems: int | None = None
    keys: int | None = None
    price_policies: int | None = None
    settings: int | None = None


class RuntimeInfo(ApiModel):
    """运行角色与日志级别。"""

    role: str
    log_level: str


class StorageUsage(ApiModel):
    """存储资源监控：日志表占用、近 7 天写入速率、按容量预估可用时长。

    容量来源：系统设置 storage.capacity_gb（>0 优先，适合托管数据库）；
    未设置时用应用主机磁盘剩余空间（单机部署）。查询失败时 available=false。
    """

    available: bool
    error: str | None = None
    log_table_bytes: int = 0
    log_table_rows: int = 0
    recent_days: int = 7
    recent_rows: int = 0
    daily_rows: float = 0
    daily_bytes: float = 0
    avg_row_bytes: float = 0
    capacity_bytes: int | None = None
    capacity_source: str = ""
    used_percent: float | None = None
    estimated_days: float | None = None
    archived_bytes: int = 0
    archived_rows: int = 0


class MonitorSnapshot(ApiModel):
    """系统监控快照。"""

    time_unix: float
    process: ProcessInfo
    host: HostInfo
    dependencies: Dependencies
    snapshot: SnapshotInfo
    runtime: RuntimeInfo
    storage: StorageUsage
