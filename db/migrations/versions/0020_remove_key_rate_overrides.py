"""0020 Key 去限额覆盖 + 接入方式字典对齐 + 系统设置增补

Revision ID: 0020

背景（PRD req10 / 系统设置页 2026-12-17 评审口径）：
- Key 上不再有 RPM/TPM 覆盖字段：请求频率、Token 量、费用额度只在「路由策略」配置
- 字典 access_mode 与后端枚举对齐为三项（SDK_PYTHON / SDK_JAVA / HTTP）
- 系统设置页补齐站点与地址 / 监控与告警 / 日志与保留 / 时间与日历 / 运行默认值热调键

变更：
1. api_keys 删除 rpm_override / tpm_override 列；v_api_key_list 视图重建；
   删除 sys_settings 的 invoke.personal_key_default_rpm / _tpm
2. 字典 access_mode：删除 LANGCHAIN / PERSONAL_TOOL / DIRECT，补 HTTP；类型备注同步
3. sys_settings 增补 site.* / monitor.* / alert.quota_warn_ratio / log.* / time.* / invoke.* 键
"""

import json

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def _insert_item(type_code: str, value: str, label: str, sort: int) -> None:
    op.execute(
        f"""
INSERT INTO sys_dict_items (type_code, item_value, item_label, sort)
SELECT '{type_code}', '{value}', '{label}', {sort}
WHERE NOT EXISTS (
    SELECT 1 FROM sys_dict_items WHERE type_code = '{type_code}' AND item_value = '{value}' AND deleted IS FALSE
)
"""
    )


def _insert_setting(key: str, value_json: str, value_type: str, name: str, remark: str) -> None:
    """value_json：完整 JSON 文本（字符串值须含外层引号，用 json.dumps 生成）。"""
    op.execute(
        f"""
INSERT INTO sys_settings (setting_key, setting_value, value_type, setting_name, remark)
SELECT '{key}', '{value_json}'::jsonb, '{value_type}', '{name}', '{remark}'
WHERE NOT EXISTS (
    SELECT 1 FROM sys_settings WHERE setting_key = '{key}' AND deleted IS FALSE
)
"""
    )


def upgrade() -> None:
    # ---- 1. Key 限额覆盖字段下线（PRD：Key 上不设限额/费用） ----
    op.execute("DROP VIEW IF EXISTS v_api_key_list")
    op.execute("ALTER TABLE api_keys DROP COLUMN IF EXISTS rpm_override")
    op.execute("ALTER TABLE api_keys DROP COLUMN IF EXISTS tpm_override")
    op.execute(
        """
CREATE VIEW v_api_key_list AS
SELECT
    k.id, k.name, k.key_type, k.owner_type, k.key_prefix, k.status,
    k.expires_at, k.last_used_at,
    k.allowed_ips,
    k.remark, k.version, k.created_at,
    k.bound_staff_id,
    st.name AS bound_staff_name
FROM api_keys k
LEFT JOIN staff st ON st.id = k.bound_staff_id
WHERE k.deleted IS FALSE
"""
    )
    op.execute("COMMENT ON VIEW v_api_key_list IS 'API Key 列表视图：附归属人姓名；已排除逻辑删除；绝不含 key_hash'")
    for stmt in (
        "COMMENT ON COLUMN v_api_key_list.id IS '主键：AK 前缀 + 10 位序列号'",
        "COMMENT ON COLUMN v_api_key_list.name IS 'Key 名称'",
        "COMMENT ON COLUMN v_api_key_list.key_type IS '类型：MODEL 模型调用 / INTERNAL_SERVICE 内部服务'",
        "COMMENT ON COLUMN v_api_key_list.owner_type IS '归属：SYSTEM 系统 / PERSONAL 个人 / CUSTOMER 客户'",
        "COMMENT ON COLUMN v_api_key_list.key_prefix IS 'Key 前缀（展示与日志定位）'",
        "COMMENT ON COLUMN v_api_key_list.status IS '状态：ACTIVE / DISABLED'",
        "COMMENT ON COLUMN v_api_key_list.expires_at IS '过期时间（空为无限期）'",
        "COMMENT ON COLUMN v_api_key_list.last_used_at IS '最近调用时间（日志写入器批量回写）'",
        "COMMENT ON COLUMN v_api_key_list.allowed_ips IS '来源 IP 白名单（JSON 数组，支持 CIDR）；空不限制'",
        "COMMENT ON COLUMN v_api_key_list.remark IS '备注'",
        "COMMENT ON COLUMN v_api_key_list.version IS '乐观锁版本号'",
        "COMMENT ON COLUMN v_api_key_list.created_at IS '创建时间'",
        "COMMENT ON COLUMN v_api_key_list.bound_staff_id IS '归属人（owner_type=PERSONAL 时必填），逻辑指向 staff.id'",
        "COMMENT ON COLUMN v_api_key_list.bound_staff_name IS '归属人姓名（join staff）'",
    ):
        op.execute(stmt)
    op.execute(
        "DELETE FROM sys_settings WHERE setting_key IN ('invoke.personal_key_default_rpm', 'invoke.personal_key_default_tpm')"
    )

    # 系统列表视图补 owner_staff_id（编辑表单回显负责人）
    op.execute("DROP VIEW IF EXISTS v_system_list")
    op.execute(
        """
CREATE VIEW v_system_list AS
SELECT
    s.id, s.system_code, s.name, s.access_mode, s.min_sdk_version, s.required_fields,
    s.status, s.remark, s.version, s.created_at, s.updated_at,
    s.owner_staff_id,
    st.name AS owner_name,
    (SELECT count(*) FROM system_modules sm WHERE sm.system_code = s.system_code) AS module_count,
    (SELECT count(*) FROM system_users su WHERE su.system_code = s.system_code) AS user_count
FROM integrated_systems s
LEFT JOIN staff st ON st.id = s.owner_staff_id
WHERE s.deleted IS FALSE
"""
    )
    op.execute("COMMENT ON VIEW v_system_list IS '系统列表视图：附负责人、模块数、使用人数（Key 不再绑定系统）'")
    for stmt in (
        "COMMENT ON COLUMN v_system_list.id IS '系统主键'",
        "COMMENT ON COLUMN v_system_list.system_code IS '系统编码'",
        "COMMENT ON COLUMN v_system_list.name IS '系统名称'",
        "COMMENT ON COLUMN v_system_list.access_mode IS '接入方式'",
        "COMMENT ON COLUMN v_system_list.min_sdk_version IS '最低 SDK 版本（空不校验）'",
        "COMMENT ON COLUMN v_system_list.required_fields IS '必传字段契约（字典 source_field 多选）'",
        "COMMENT ON COLUMN v_system_list.status IS '状态：ACTIVE/DISABLED'",
        "COMMENT ON COLUMN v_system_list.remark IS '备注'",
        "COMMENT ON COLUMN v_system_list.version IS '乐观锁版本号'",
        "COMMENT ON COLUMN v_system_list.created_at IS '创建时间'",
        "COMMENT ON COLUMN v_system_list.updated_at IS '更新时间'",
        "COMMENT ON COLUMN v_system_list.owner_staff_id IS '负责人（staff.id）'",
        "COMMENT ON COLUMN v_system_list.owner_name IS '负责人姓名'",
        "COMMENT ON COLUMN v_system_list.module_count IS '已捕获模块数（日志自动聚合）'",
        "COMMENT ON COLUMN v_system_list.user_count IS '已捕获使用人数（日志自动聚合）'",
    ):
        op.execute(stmt)

    # ---- 2. access_mode 字典对齐后端枚举三项 ----
    op.execute(
        """
DELETE FROM sys_dict_items
WHERE type_code = 'access_mode' AND item_value IN ('LANGCHAIN', 'PERSONAL_TOOL', 'DIRECT') AND deleted IS FALSE
"""
    )
    _insert_item("access_mode", "HTTP", "HTTP 直连", 4)
    op.execute("UPDATE sys_dict_types SET remark = 'SDK_PYTHON/SDK_JAVA/HTTP' WHERE type_code = 'access_mode'")

    # ---- 3. 系统设置增补（运行期热调；部署硬性配置仍在 config.yml） ----
    _insert_setting(
        "site.gateway_name",
        json.dumps("企业 AI 网关", ensure_ascii=False),
        "string",
        "网关名称",
        "管理台/文档展示用的网关名称",
    )
    _insert_setting(
        "site.public_api_url",
        json.dumps("https://gw.example.internal/v1"),
        "string",
        "对外 API 地址",
        "对外文档与客户端配置展示的对外地址",
    )
    _insert_setting(
        "site.console_url", json.dumps("https://gw.example.internal/admin"), "string", "管理后台地址", "管理台访问地址"
    )
    _insert_setting("site.status_page_url", json.dumps(""), "string", "服务状态页地址", "对外状态页链接，空为不展示")
    _insert_setting(
        "monitor.metrics_endpoint",
        json.dumps(""),
        "string",
        "指标端点",
        "监控指标抓取端点（Prometheus 风格），空为未接",
    )
    _insert_setting("monitor.channel_probe_seconds", "60", "number", "渠道探测间隔（秒）", "渠道连通性周期探测间隔")
    _insert_setting("alert.notify_enabled", "true", "boolean", "告警通知开关", "关闭后预警规则与内置预警均不推送")
    _insert_setting(
        "alert.quota_warn_ratio", "80", "number", "额度预警阈值（%）", "调用方用量达到费用/次数额度该比例时预警"
    )
    _insert_setting(
        "log.retention_days", "180", "number", "日志保留天数", "模型调用日志/预警日志/后台操作日志统一保留期"
    )
    _insert_setting(
        "log.capture_prompt", "false", "boolean", "提示词采集", "false 时提示词正文不入日志（附件正文同口径）"
    )
    _insert_setting("log.mask_secret", "true", "boolean", "密钥脱敏", "密钥明文不入日志与审计快照")
    _insert_setting("time.timezone", json.dumps("Asia/Shanghai"), "string", "业务时区", "计价时段与时间展示按此时区")
    _insert_setting("time.holiday_calendar", json.dumps(""), "string", "节假日日历", "预留：节假日调休日历标识")
    _insert_setting("invoke.request_timeout_seconds", "120", "number", "请求超时（秒）", "调用面单次请求整体超时")
    _insert_setting("invoke.stream_keepalive_seconds", "15", "number", "流式保活（秒）", "流式响应无数据时的保活间隔")
    _insert_setting("invoke.body_max_mb", "8", "number", "请求体上限（MB）", "调用面请求体大小上限")


def downgrade() -> None:
    keys = (
        "site.gateway_name",
        "site.public_api_url",
        "site.console_url",
        "site.status_page_url",
        "monitor.metrics_endpoint",
        "monitor.channel_probe_seconds",
        "alert.notify_enabled",
        "alert.quota_warn_ratio",
        "log.retention_days",
        "log.capture_prompt",
        "log.mask_secret",
        "time.timezone",
        "time.holiday_calendar",
        "invoke.request_timeout_seconds",
        "invoke.stream_keepalive_seconds",
        "invoke.body_max_mb",
    )
    op.execute(f"DELETE FROM sys_settings WHERE setting_key IN ({', '.join(chr(39) + k + chr(39) for k in keys)})")
    op.execute(
        "DELETE FROM sys_dict_items WHERE type_code = 'access_mode' AND item_value = 'HTTP' AND deleted IS FALSE"
    )
    op.execute(
        """
UPDATE sys_dict_types SET remark = 'SDK_PYTHON/SDK_JAVA/LANGCHAIN/PERSONAL_TOOL/DIRECT'
WHERE type_code = 'access_mode'
"""
    )
    _insert_item("access_mode", "LANGCHAIN", "LangChain", 3)
    _insert_item("access_mode", "PERSONAL_TOOL", "个人工具", 4)
    _insert_item("access_mode", "DIRECT", "其他直连", 5)
    _insert_setting(
        "invoke.personal_key_default_rpm",
        "30",
        "number",
        "个人 Key 默认 RPM",
        "签发个人 Key 时 rpm_override 默认值（表单可改）",
    )
    _insert_setting(
        "invoke.personal_key_default_tpm",
        "100000",
        "number",
        "个人 Key 默认 TPM",
        "签发个人 Key 时 tpm_override 默认值（表单可改）",
    )
    op.execute("DROP VIEW IF EXISTS v_api_key_list")
    op.execute("ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS rpm_override INTEGER")
    op.execute("ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS tpm_override INTEGER")
    op.execute(
        """
CREATE VIEW v_api_key_list AS
SELECT
    k.id, k.name, k.key_type, k.owner_type, k.key_prefix, k.status,
    k.expires_at, k.rpm_override, k.tpm_override, k.last_used_at,
    k.allowed_ips,
    k.remark, k.version, k.created_at,
    k.bound_staff_id,
    st.name AS bound_staff_name
FROM api_keys k
LEFT JOIN staff st ON st.id = k.bound_staff_id
WHERE k.deleted IS FALSE
"""
    )
    op.execute("DROP VIEW IF EXISTS v_system_list")
    op.execute(
        """
CREATE VIEW v_system_list AS
SELECT
    s.id, s.system_code, s.name, s.access_mode, s.min_sdk_version, s.required_fields,
    s.status, s.remark, s.version, s.created_at, s.updated_at,
    st.name AS owner_name,
    (SELECT count(*) FROM system_modules sm WHERE sm.system_code = s.system_code) AS module_count,
    (SELECT count(*) FROM system_users su WHERE su.system_code = s.system_code) AS user_count
FROM integrated_systems s
LEFT JOIN staff st ON st.id = s.owner_staff_id
WHERE s.deleted IS FALSE
"""
    )
