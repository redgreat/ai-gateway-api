"""0026 冷数据 OSS 归档（清单表）+ 容量预估设置

Revision ID: 0026
Down revision: 0025

变更：
1. 新增 call_log_archive_manifest：每个归档时间段一条记录（OSS 对象键、行数、字节数、
   状态 ARCHIVED/RESTORED、最近恢复时间）。按 (segment_start, segment_end) 唯一，
   worker 与查询侧靠它判断"哪些数据已冷备 / 哪些恢复后该回冷"。
2. sys_settings 新增：
   - storage.capacity_gb                 容量上限（0=用应用主机磁盘剩余空间）
   - archive.enabled                     冷数据是否自动归档 OSS（默认关）
   - archive.cold_after_days             多少天前的数据算冷数据（默认 90）
   - archive.segment_days                每段打包天数（默认 7）
   - archive.auto_restore                按时间范围查询时自动恢复（默认开）
   - archive.restore_ttl_hours           恢复后在库内保留小时数（默认 24）

生效方式：worker 每日任务读 sys_settings 最新值；查询侧从 settings 快照读取开关，
不查热路径数据库（归档清单查询本身走请求连接，属于管理台/日志查询路径）。
"""

from __future__ import annotations

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

_SETTINGS = (
    (
        "storage.capacity_gb",
        "存储容量上限（GB）",
        "0=按应用主机磁盘剩余空间估算；>0=按该容量估算（托管数据库推荐）",
        "number",
        "0",
    ),
    (
        "archive.enabled",
        "冷数据自动归档 OSS",
        "开启后 worker 每日把超过冷数据天数的数据分时间段打包上传 OSS，并从 hypertable 删除；关闭则不归档",
        "boolean",
        "false",
    ),
    (
        "archive.cold_after_days",
        "冷数据天数",
        "最近多少天的数据保留在 hypertable（热数据），更早的数据由 worker 归档到 OSS",
        "number",
        "90",
    ),
    (
        "archive.segment_days",
        "归档分段天数",
        "冷数据按多少天一段打包成一个文件存入 OSS；1-90 天，改小则文件更多、恢复更精准",
        "number",
        "7",
    ),
    (
        "archive.auto_restore",
        "查询时自动恢复归档数据",
        "按时间范围查询调用日志时，若命中已归档时间段则自动从 OSS 恢复到 hypertable 后展示",
        "boolean",
        "true",
    ),
    (
        "archive.restore_ttl_hours",
        "恢复数据保留小时数",
        "恢复的归档数据在 hypertable 保留多久；超时后由 worker 重新归档回冷数据",
        "number",
        "24",
    ),
)


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS call_log_archive_manifest (
            id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            segment_start   TIMESTAMPTZ NOT NULL,
            segment_end     TIMESTAMPTZ NOT NULL,
            oss_key         TEXT NOT NULL,
            row_count       BIGINT NOT NULL,
            file_bytes      BIGINT NOT NULL,
            state           VARCHAR(16) NOT NULL DEFAULT 'ARCHIVED',
            archived_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
            restored_at     TIMESTAMPTZ,
            restore_count   INTEGER NOT NULL DEFAULT 0,
            archive_count   INTEGER NOT NULL DEFAULT 1,
            CONSTRAINT uq_call_log_archive_segment UNIQUE (segment_start, segment_end),
            CONSTRAINT ck_call_log_archive_state CHECK (state IN ('ARCHIVED', 'RESTORED'))
        )
        """
    )
    op.execute(
        """CREATE INDEX IF NOT EXISTS idx_call_log_archive_window
           ON call_log_archive_manifest (segment_start, segment_end)"""
    )
    op.execute(
        """COMMENT ON TABLE call_log_archive_manifest IS
           '调用日志冷数据 OSS 归档清单：ARCHIVED=仅在 OSS；RESTORED=已恢复到 hypertable'"""
    )
    for column, comment in (
        ("id", "自增主键"),
        ("segment_start", "归档时间段起始（含，UTC）"),
        ("segment_end", "归档时间段结束（不含，UTC）"),
        ("oss_key", "OSS 对象键（CSV.gz）"),
        ("row_count", "归档行数"),
        ("file_bytes", "OSS 文件字节数"),
        ("state", "状态：ARCHIVED=仅在 OSS；RESTORED=已恢复到 hypertable"),
        ("archived_at", "首次归档时间"),
        ("restored_at", "最近恢复时间；恢复超时后由 worker 回冷"),
        ("restore_count", "累计恢复次数"),
        ("archive_count", "累计归档次数（含恢复后回冷）"),
    ):
        op.execute(f"COMMENT ON COLUMN call_log_archive_manifest.{column} IS '{comment}'")
    op.execute("COMMENT ON SEQUENCE call_log_archive_manifest_id_seq IS '归档清单自增序列'")

    for key, name, remark, value_type, value in _SETTINGS:
        op.execute(
            f"""
        INSERT INTO sys_settings (setting_key, setting_value, value_type, setting_name, remark)
        SELECT '{key}', '{value}'::jsonb, '{value_type}', '{name}', '{remark}'
        WHERE NOT EXISTS (
            SELECT 1 FROM sys_settings WHERE setting_key = '{key}' AND deleted IS FALSE
        )
        """
        )


def downgrade() -> None:
    for key, *_ in _SETTINGS:
        op.execute(f"DELETE FROM sys_settings WHERE setting_key = '{key}'")
    op.execute("DROP TABLE IF EXISTS call_log_archive_manifest")
