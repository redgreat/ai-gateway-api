"""0025 各类日志保留期限（默认永久，可在系统设置修改）

Revision ID: 0025
Down revision: 0024

变更：
1. sys_settings 新增 4 个保留天数设置项（number，默认 0 = 永久保留）：
   - log_retention.model_call_logs_days      模型调用日志
   - log_retention.admin_operation_logs_days 后台操作日志
   - log_retention.alert_send_logs_days      预警发送日志
   - log_retention.sys_procedurelog_days     系统过程日志
   0 或负数表示永久保留（worker 跳过清理）；正数表示保留 N 天。
2. 撤销 0023 在 hypertable 上配置的 add_retention_policy(180 days)，
   改由 worker 统一按上面的系统设置清理，保证「默认永久」语义一致。
   remove_retention_policy 在 Apache 版可能不可用，包在 DO 异常块里幂等跳过。

生效方式：worker 的 maintain_partitions 每日任务从 sys_settings 读取最新值，
设置变更后下一个清理周期生效（批量任务，非调用热路径，无需秒级 NOTIFY）。
"""

from __future__ import annotations

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

# (key, 展示名, 备注)
_SETTINGS = (
    (
        "log_retention.model_call_logs_days",
        "模型调用日志保留天数",
        "调用日志保留天数；0 或负数=永久保留，正数=保留 N 天，到期由 worker 每日清理",
    ),
    (
        "log_retention.admin_operation_logs_days",
        "后台操作日志保留天数",
        "后台操作审计日志保留天数；0 或负数=永久保留，正数=保留 N 天",
    ),
    (
        "log_retention.alert_send_logs_days",
        "预警发送日志保留天数",
        "预警发送记录保留天数；0 或负数=永久保留，正数=保留 N 天",
    ),
    (
        "log_retention.sys_procedurelog_days",
        "系统过程日志保留天数",
        "系统过程日志保留天数；0 或负数=永久保留，正数=保留 N 天",
    ),
)


def upgrade() -> None:
    for key, name, remark in _SETTINGS:
        op.execute(
            f"""
INSERT INTO sys_settings (setting_key, setting_value, value_type, setting_name, remark)
SELECT '{key}', '0'::jsonb, 'number', '{name}', '{remark}'
WHERE NOT EXISTS (
    SELECT 1 FROM sys_settings WHERE setting_key = '{key}' AND deleted IS FALSE
)
"""
        )

    # 撤销 0023 配置的 180 天自动保留策略；改由 worker 按 sys_settings 统一清理。
    # Apache 版 TimescaleDB 不支持该函数 / 策略可能不存在，均幂等跳过。
    op.execute("""
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE p.proname = 'remove_retention_policy' AND n.nspname = 'public'
    ) THEN
        BEGIN
            PERFORM remove_retention_policy('model_call_logs', if_exists => true);
        EXCEPTION WHEN OTHERS THEN
            RAISE NOTICE 'remove_retention_policy 跳过：%', SQLERRM;
        END;
    END IF;
END $$;
""")


def downgrade() -> None:
    for key, _name, _remark in _SETTINGS:
        op.execute(f"DELETE FROM sys_settings WHERE setting_key = '{key}'")

    # 恢复 0023 的 180 天保留策略（TSL 许可下生效，Apache 版跳过）
    op.execute("""
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE p.proname = 'add_retention_policy' AND n.nspname = 'public'
    ) THEN
        BEGIN
            PERFORM add_retention_policy('model_call_logs', INTERVAL '180 days', if_not_exists => true);
        EXCEPTION WHEN OTHERS THEN
            RAISE NOTICE 'add_retention_policy 跳过：%', SQLERRM;
        END;
    END IF;
END $$;
""")
