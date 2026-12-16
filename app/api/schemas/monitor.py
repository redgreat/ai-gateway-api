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


class MonitorSnapshot(ApiModel):
    """系统监控快照。"""

    time_unix: float
    process: ProcessInfo
    host: HostInfo
    dependencies: Dependencies
    snapshot: SnapshotInfo
    runtime: RuntimeInfo
