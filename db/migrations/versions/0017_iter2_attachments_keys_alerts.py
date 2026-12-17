"""0017 迭代二三：扩展字段留痕 + Key 增强 + 复制配置 + 预警体系

Revision ID: 0017

背景（PRD 对齐）：
- 附件链路改「透传 data URI + Redis 暂存异步归档 OSS」，日志引用确定性摘要键，无需新列
- X-GW-Ext-* 扩展字段全量入日志既有 ext 列（0005 预留扩展列）
- Key 归属模型调整：不再绑定系统（同一 Key 多系统上报均可调用），废除 bound_system_id
- Key 增强：来源 IP 白名单（鉴权首道）
- 复制配置：base_url 与片段模板进 sys_settings（运行期热调）
- 预警体系：预警对象（企业微信群机器人）+ 预警日志两张表；Key 到期提醒与个人 Key 滥用预警出口

变更：
1. 调用日志复用既有 ext JSONB 列承载 X-GW-Ext-*（不再新增列）
2. api_keys：增加 allowed_ips JSONB；废除 bound_system_id 列与索引；v_api_key_list 视图重建
3. 新表 alert_senders / alert_send_logs（CHAR(12) 前缀主键、全套注释、软删/版本/审计列）
4. sys_settings 种子：integration.base_url.*/snippet.*、alert.*、invoke.personal_key_default_*
5. 字典：alert_type / alert_send_status
"""

import json

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def _ensure_type(type_code: str, type_name: str, remark: str) -> None:
    op.execute(
        f"""
INSERT INTO sys_dict_types (type_code, type_name, is_system, remark)
SELECT '{type_code}', '{type_name}', TRUE, '{remark}'
WHERE NOT EXISTS (
    SELECT 1 FROM sys_dict_types WHERE type_code = '{type_code}' AND deleted IS FALSE
)
"""
    )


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


_MODEL_TPL = (
    "# 模型接入配置（OpenAI 兼容）\n"
    "base_url: {base_url}\n"
    "api_key: {key}\n"
    "# 可用模型（调用时填入 model 字段）\n"
    "{models}\n"
)
_MCP_TPL = (
    "{\n"
    '  "mcpServers": {\n'
    '    "ai-gateway": {\n'
    '      "url": "{base_url}",\n'
    '      "headers": { "Authorization": "Bearer {key}" }\n'
    "    }\n"
    "  }\n"
    "}\n"
)
_CUSTOMER_TPL = "# API 接入配置（OpenAI 兼容）\nbase_url: {base_url}\napi_key: {key}\n"


def upgrade() -> None:
    # ---- 1. ext_fields 不新增列：复用 0005 既有 ext JSONB 列（注释口径即「扩展字段 JSON」）----

    # ---- 2. api_keys：IP 白名单 + 去系统绑定 ----
    op.execute("ALTER TABLE api_keys ADD COLUMN IF NOT EXISTS allowed_ips JSONB")
    op.execute(
        "COMMENT ON COLUMN api_keys.allowed_ips IS '来源 IP 白名单（JSON 数组，支持 CIDR）；空/NULL 不限制；鉴权首道校验'"
    )
    op.execute("DROP INDEX IF EXISTS idx_api_keys_bound_system")
    # 依赖列的视图先于列删除重建：v_system_list 的 key_count 口径随绑定取消而废止
    op.execute("DROP VIEW IF EXISTS v_api_key_list")
    op.execute("DROP VIEW IF EXISTS v_system_list")
    op.execute("ALTER TABLE api_keys DROP COLUMN IF EXISTS bound_system_id")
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
    op.execute(
        "COMMENT ON VIEW v_system_list IS '系统列表视图：附负责人姓名、模块数、使用人数（Key 不再绑定系统，key_count 废止）'"
    )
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
        "COMMENT ON COLUMN v_system_list.owner_name IS '负责人姓名'",
        "COMMENT ON COLUMN v_system_list.module_count IS '已捕获模块数（日志自动聚合）'",
        "COMMENT ON COLUMN v_system_list.user_count IS '已捕获使用人数（日志自动聚合）'",
    ):
        op.execute(stmt)
    op.execute(
        """
CREATE OR REPLACE VIEW v_api_key_list AS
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
    op.execute("COMMENT ON VIEW v_api_key_list IS 'API Key 列表视图：附归属人姓名；已排除逻辑删除；绝不含 key_hash'")
    for stmt in (
        "COMMENT ON COLUMN v_api_key_list.id IS '主键：AK 前缀 + 10 位序列号'",
        "COMMENT ON COLUMN v_api_key_list.name IS 'Key 名称'",
        "COMMENT ON COLUMN v_api_key_list.key_type IS '类型：MODEL 模型调用 / INTERNAL_SERVICE 内部服务'",
        "COMMENT ON COLUMN v_api_key_list.owner_type IS '归属：SYSTEM 系统 / PERSONAL 个人 / CUSTOMER 客户'",
        "COMMENT ON COLUMN v_api_key_list.key_prefix IS 'Key 前缀（展示与日志定位）'",
        "COMMENT ON COLUMN v_api_key_list.status IS '状态：ACTIVE / DISABLED'",
        "COMMENT ON COLUMN v_api_key_list.expires_at IS '过期时间（空为无限期）'",
        "COMMENT ON COLUMN v_api_key_list.rpm_override IS '单 Key 每分钟限额覆盖（空继承网关默认）'",
        "COMMENT ON COLUMN v_api_key_list.tpm_override IS '单 Key 每分钟 token 限额覆盖'",
        "COMMENT ON COLUMN v_api_key_list.last_used_at IS '最近调用时间（日志写入器批量回写）'",
        "COMMENT ON COLUMN v_api_key_list.allowed_ips IS '来源 IP 白名单（JSON 数组，支持 CIDR）；空不限制'",
        "COMMENT ON COLUMN v_api_key_list.remark IS '备注'",
        "COMMENT ON COLUMN v_api_key_list.version IS '乐观锁版本号'",
        "COMMENT ON COLUMN v_api_key_list.created_at IS '创建时间'",
        "COMMENT ON COLUMN v_api_key_list.bound_staff_id IS '归属人（owner_type=PERSONAL 时必填），逻辑指向 staff.id'",
        "COMMENT ON COLUMN v_api_key_list.bound_staff_name IS '归属人姓名（join staff）'",
    ):
        op.execute(stmt)

    # ---- 3. 预警体系两表 ----
    op.execute("CREATE SEQUENCE IF NOT EXISTS alert_senders_id_seq")
    op.execute(
        """
CREATE TABLE IF NOT EXISTS alert_senders (
    id              CHAR(12)    PRIMARY KEY DEFAULT ('AS' || lpad(nextval('alert_senders_id_seq')::text, 10, '0')),
    name            VARCHAR(64) NOT NULL,
    channel_type    VARCHAR(16) NOT NULL DEFAULT 'WECOM_GROUP',
    target          VARCHAR(500) NOT NULL,
    is_enabled      BOOLEAN     NOT NULL DEFAULT TRUE,
    remark          VARCHAR(500),
    version         INTEGER     NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id   CHAR(12),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id   CHAR(12),
    deleted         BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at      TIMESTAMPTZ,
    deleted_by_id   CHAR(12),
    CONSTRAINT ck_alert_senders_channel_type CHECK (channel_type IN ('WECOM_GROUP'))
)
"""
    )
    op.execute("ALTER SEQUENCE alert_senders_id_seq OWNED BY alert_senders.id")
    op.execute("COMMENT ON SEQUENCE alert_senders_id_seq IS 'alert_senders 主键发号（AS 前缀）'")
    op.execute("CREATE UNIQUE INDEX uk_alert_senders_name ON alert_senders (name) WHERE deleted IS FALSE")
    op.execute(
        "CREATE TRIGGER trg_alert_senders_updated BEFORE UPDATE ON alert_senders FOR EACH ROW EXECUTE FUNCTION set_last_update()"
    )
    op.execute(
        """
COMMENT ON TABLE alert_senders IS '预警对象：告警消息接收渠道配置（一期仅企业微信群机器人）';
COMMENT ON COLUMN alert_senders.id IS '主键：AS 前缀 + 10 位序列号';
COMMENT ON COLUMN alert_senders.name IS '对象名称（如「网关运维群」），唯一';
COMMENT ON COLUMN alert_senders.channel_type IS '渠道类型：WECOM_GROUP 企业微信群机器人（一期唯一）';
COMMENT ON COLUMN alert_senders.target IS '渠道目标：群机器人 webhook key（不含完整 URL，发送时拼固定域名）';
COMMENT ON COLUMN alert_senders.is_enabled IS '启用状态：停用的对象不接收任何预警';
COMMENT ON COLUMN alert_senders.remark IS '备注';
COMMENT ON COLUMN alert_senders.version IS '乐观锁版本号';
COMMENT ON COLUMN alert_senders.created_at IS '创建时间';
COMMENT ON COLUMN alert_senders.created_by_id IS '创建人 staff.id';
COMMENT ON COLUMN alert_senders.updated_at IS '更新时间';
COMMENT ON COLUMN alert_senders.updated_by_id IS '更新人 staff.id';
COMMENT ON COLUMN alert_senders.deleted IS '逻辑删除标记';
COMMENT ON COLUMN alert_senders.deleted_at IS '删除时间';
COMMENT ON COLUMN alert_senders.deleted_by_id IS '删除人 staff.id'
"""
    )

    op.execute("CREATE SEQUENCE IF NOT EXISTS alert_send_logs_id_seq")
    op.execute(
        """
CREATE TABLE IF NOT EXISTS alert_send_logs (
    id              CHAR(12)    PRIMARY KEY DEFAULT ('AL' || lpad(nextval('alert_send_logs_id_seq')::text, 10, '0')),
    sender_id       CHAR(12),
    sender_name     VARCHAR(64) NOT NULL,
    channel_type    VARCHAR(16) NOT NULL,
    alert_type      VARCHAR(32) NOT NULL,
    content         TEXT        NOT NULL,
    status          VARCHAR(16) NOT NULL,
    response        VARCHAR(1000),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_alert_send_logs_status CHECK (status IN ('SUCCESS', 'FAILED')),
    CONSTRAINT ck_alert_send_logs_type CHECK (alert_type IN ('KEY_EXPIRY', 'PERSONAL_KEY_ABUSE', 'TEST_SEND'))
)
"""
    )
    op.execute("ALTER SEQUENCE alert_send_logs_id_seq OWNED BY alert_send_logs.id")
    op.execute("COMMENT ON SEQUENCE alert_send_logs_id_seq IS 'alert_send_logs 主键发号（AL 前缀）'")
    op.execute("CREATE INDEX idx_alert_send_logs_created ON alert_send_logs (created_at DESC)")
    op.execute("CREATE INDEX idx_alert_send_logs_type ON alert_send_logs (alert_type, created_at DESC)")
    op.execute(
        """
COMMENT ON TABLE alert_send_logs IS '预警发送日志：每次发送快照留痕（对象/类型/内容/状态/渠道响应），无更新只插入';
COMMENT ON COLUMN alert_send_logs.id IS '主键：AL 前缀 + 10 位序列号';
COMMENT ON COLUMN alert_send_logs.sender_id IS '发送对象 alert_senders.id（对象删除后仍留痕，可空）';
COMMENT ON COLUMN alert_send_logs.sender_name IS '发送对象名称快照（对象改名/删除后日志仍可读）';
COMMENT ON COLUMN alert_send_logs.channel_type IS '渠道类型快照';
COMMENT ON COLUMN alert_send_logs.alert_type IS '预警类型：KEY_EXPIRY Key 到期提醒 / PERSONAL_KEY_ABUSE 个人 Key 滥用预警 / TEST_SEND 测试发送';
COMMENT ON COLUMN alert_send_logs.content IS '发送文本全文';
COMMENT ON COLUMN alert_send_logs.status IS '发送状态：SUCCESS / FAILED';
COMMENT ON COLUMN alert_send_logs.response IS '渠道响应摘要（企业微信返回 errmsg 等，截断 1000 字符）';
COMMENT ON COLUMN alert_send_logs.created_at IS '发送时间'
"""
    )

    # ---- 4. sys_settings 种子 ----
    _insert_setting(
        "integration.base_url.openai",
        json.dumps("https://gw.example.internal/v1"),
        "string",
        "内网 OpenAI 兼容端点",
        "复制配置片段中模型类 Key 的 base_url（对内）",
    )
    _insert_setting(
        "integration.base_url.customer",
        json.dumps("https://gw-open.example.com/v1"),
        "string",
        "对外 OpenAI 兼容端点",
        "复制配置片段中客户 Key 的 base_url（对外域名/后缀可不同）",
    )
    _insert_setting(
        "integration.base_url.mcp",
        json.dumps("https://gw.example.internal/mcp"),
        "string",
        "MCP 接入端点",
        "复制配置片段中 MCP 配置的 server url（二期 MCP 落地后生效）",
    )
    _insert_setting(
        "integration.snippet.model",
        json.dumps(_MODEL_TPL, ensure_ascii=False),
        "string",
        "模型类接入片段模板",
        "复制配置渲染模板，占位符 {base_url} {key} {models}",
    )
    _insert_setting(
        "integration.snippet.mcp",
        json.dumps(_MCP_TPL, ensure_ascii=False),
        "string",
        "MCP 接入片段模板",
        "复制配置渲染模板，占位符 {base_url} {key}",
    )
    _insert_setting(
        "integration.snippet.customer",
        json.dumps(_CUSTOMER_TPL, ensure_ascii=False),
        "string",
        "客户接入片段模板",
        "复制配置渲染模板，占位符 {base_url} {key}",
    )
    _insert_setting(
        "alert.key_expiry_days",
        "14",
        "number",
        "Key 到期提醒天数",
        "有效期剩余不足该天数的 ACTIVE Key 触发到期预警（每日扫描，同 Key 每日去重）",
    )
    _insert_setting(
        "alert.personal_key_abuse_ratio",
        "0.2",
        "number",
        "个人 Key 滥用占比阈值",
        "个人 Key 携带系统来源字段的调用占比超过该值（近 7 天，0-1 小数）触发滥用预警",
    )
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

    # ---- 5. 预警字典 ----
    _ensure_type("alert_type", "预警类型", "预警发送日志的类型枚举")
    _insert_item("alert_type", "KEY_EXPIRY", "Key 到期提醒", 1)
    _insert_item("alert_type", "PERSONAL_KEY_ABUSE", "个人 Key 滥用预警", 2)
    _insert_item("alert_type", "TEST_SEND", "测试发送", 3)
    _ensure_type("alert_send_status", "预警发送状态", "预警发送结果枚举")
    _insert_item("alert_send_status", "SUCCESS", "成功", 1)
    _insert_item("alert_send_status", "FAILED", "失败", 2)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS alert_send_logs")
    op.execute("DROP TABLE IF EXISTS alert_senders")
    op.execute("ALTER TABLE api_keys DROP COLUMN IF EXISTS allowed_ips")
