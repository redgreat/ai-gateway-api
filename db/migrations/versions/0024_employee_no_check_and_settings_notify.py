"""0024 工号格式校验开关 + sys_settings 变更即时通知

Revision ID: 0024
Down revision: 0023

变更：
1. sys_settings 新增 gateway.user_employee_no_format_required（boolean，默认 false）：
   开启后网关校验对接系统上报的 user（使用人登录工号）是否为 ZR + 8 位数字（大小写不敏感）。
2. sys_settings 补 AFTER INSERT OR UPDATE 的 notify_config_changed 触发器：
   此前系统设置变更无 NOTIFY，快照只能靠 60s 轮询兜底；补齐后秒级热生效，
   与其他 10 张配置表对齐。
"""

from __future__ import annotations

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

_SETTING_KEY = "gateway.user_employee_no_format_required"


def upgrade() -> None:
    # 1. 工号格式校验开关（默认关闭）
    op.execute(
        f"""
INSERT INTO sys_settings (setting_key, setting_value, value_type, setting_name, remark)
SELECT '{_SETTING_KEY}', 'false'::jsonb, 'boolean', '使用人工号格式校验',
       '开启后网关校验对接系统上报的使用人登录工号须为 ZR + 8 位数字（大小写不敏感），不符合则拒绝调用'
WHERE NOT EXISTS (
    SELECT 1 FROM sys_settings WHERE setting_key = '{_SETTING_KEY}' AND deleted IS FALSE
)
"""
    )

    # 2. sys_settings 变更即时通知（幂等）
    op.execute("DROP TRIGGER IF EXISTS trg_sys_settings_notify ON sys_settings")
    op.execute("""
CREATE TRIGGER trg_sys_settings_notify
AFTER INSERT OR UPDATE ON sys_settings
FOR EACH ROW EXECUTE FUNCTION notify_config_changed()
""")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_sys_settings_notify ON sys_settings")
    op.execute(
        f"DELETE FROM sys_settings WHERE setting_key = '{_SETTING_KEY}'"
    )
