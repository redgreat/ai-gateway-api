"""0018 预警规则：指标×维度×窗口×阈值自定义预警

Revision ID: 0018

背景（PRD req10「预警体系」2026-12-17 版）：
- 预警规则页自定义阈值预警：指标（限流命中/费用超限/熔断命中/上游失败率/上游超时率/用量告警触达）
  × 维度（全局/模型/渠道/系统，按指标兼容矩阵）× 统计窗口 × 阈值
- worker 每分钟评估一轮；命中且冷却期外向规则绑定对象推送（必选至少一个）
- 次数类指标无渠道维度（拒绝发生在选中上游之前）；率类样本量 ≥20 防抖动
- 路由 ALERT 规则命中经日志 ext.limit_alert 落标，由「用量告警触达」指标统计

变更：
1. 新表 alert_rules（AR 前缀序列主键、全套注释、软删/版本/审计列）
2. 字典种子：alert_metric（预警指标）/ alert_scope（作用维度）
"""

from alembic import op

revision = "0018"
down_revision = "0017"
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


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS alert_rules_id_seq")
    op.execute(
        """
CREATE TABLE IF NOT EXISTS alert_rules (
    id              CHAR(12)    PRIMARY KEY DEFAULT ('AR' || lpad(nextval('alert_rules_id_seq')::text, 10, '0')),
    name            VARCHAR(64) NOT NULL,
    metric          VARCHAR(32) NOT NULL,
    scope           VARCHAR(16) NOT NULL DEFAULT 'GLOBAL',
    target          VARCHAR(64),
    window_minutes  INTEGER     NOT NULL DEFAULT 10,
    threshold       NUMERIC(12,2) NOT NULL,
    cooldown_minutes INTEGER    NOT NULL DEFAULT 30,
    sender_ids      JSONB       NOT NULL,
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
    CONSTRAINT ck_alert_rules_metric CHECK (metric IN (
        'LIMIT_HIT', 'COST_LIMIT_HIT', 'CIRCUIT_HIT',
        'UPSTREAM_ERROR_RATE', 'UPSTREAM_TIMEOUT_RATE', 'ALERT_RULE_HIT'
    )),
    CONSTRAINT ck_alert_rules_scope CHECK (scope IN ('GLOBAL', 'ALIAS', 'CHANNEL', 'SYSTEM')),
    CONSTRAINT ck_alert_rules_window CHECK (window_minutes IN (5, 10, 30, 60)),
    CONSTRAINT ck_alert_rules_threshold_positive CHECK (threshold > 0),
    CONSTRAINT ck_alert_rules_cooldown CHECK (cooldown_minutes BETWEEN 5 AND 1440),
    CONSTRAINT ck_alert_rules_target_required CHECK (scope = 'GLOBAL' OR (target IS NOT NULL AND target <> ''))
)
"""
    )
    op.execute("ALTER SEQUENCE alert_rules_id_seq OWNED BY alert_rules.id")
    op.execute("COMMENT ON SEQUENCE alert_rules_id_seq IS 'alert_rules 主键发号（AR 前缀）'")
    op.execute("CREATE INDEX idx_alert_rules_enabled ON alert_rules (is_enabled) WHERE deleted IS FALSE")
    op.execute(
        "CREATE TRIGGER trg_alert_rules_updated BEFORE UPDATE ON alert_rules FOR EACH ROW EXECUTE FUNCTION set_last_update()"
    )
    op.execute("COMMENT ON TABLE alert_rules IS '预警规则：指标×维度×窗口×阈值自定义预警；每分钟评估，冷却期风暴抑制'")
    for stmt in (
        "COMMENT ON COLUMN alert_rules.id IS '主键：AR 前缀 + 10 位序列号'",
        "COMMENT ON COLUMN alert_rules.name IS '规则名称'",
        "COMMENT ON COLUMN alert_rules.metric IS '预警指标：LIMIT_HIT 限流命中 / COST_LIMIT_HIT 费用超限 / CIRCUIT_HIT 熔断命中 / UPSTREAM_ERROR_RATE 上游失败率 / UPSTREAM_TIMEOUT_RATE 上游超时率 / ALERT_RULE_HIT 用量告警触达'",
        "COMMENT ON COLUMN alert_rules.scope IS '作用维度：GLOBAL 全局 / ALIAS 模型 / CHANNEL 渠道 / SYSTEM 系统；次数类指标无 CHANNEL（兼容矩阵）'",
        "COMMENT ON COLUMN alert_rules.target IS '作用对象标识（ALIAS=别名 / CHANNEL=渠道 id / SYSTEM=系统编码）；GLOBAL 为空'",
        "COMMENT ON COLUMN alert_rules.window_minutes IS '统计窗口分钟数：5/10/30/60'",
        "COMMENT ON COLUMN alert_rules.threshold IS '阈值：次数类为整数次数，率类为百分比（1-100）'",
        "COMMENT ON COLUMN alert_rules.cooldown_minutes IS '冷却分钟数：命中后该时间内重复命中不重复推送（5-1440）'",
        "COMMENT ON COLUMN alert_rules.sender_ids IS '预警对象 id 数组（JSON）；必选至少一个，命中时向这些对象推送'",
        "COMMENT ON COLUMN alert_rules.is_enabled IS '启用状态：停用不评估但保留配置'",
        "COMMENT ON COLUMN alert_rules.remark IS '备注'",
        "COMMENT ON COLUMN alert_rules.version IS '乐观锁版本号'",
        "COMMENT ON COLUMN alert_rules.created_at IS '创建时间'",
        "COMMENT ON COLUMN alert_rules.created_by_id IS '创建人，逻辑指向 staff.id'",
        "COMMENT ON COLUMN alert_rules.updated_at IS '更新时间'",
        "COMMENT ON COLUMN alert_rules.updated_by_id IS '更新人'",
        "COMMENT ON COLUMN alert_rules.deleted IS '逻辑删除标记'",
        "COMMENT ON COLUMN alert_rules.deleted_at IS '删除时间'",
        "COMMENT ON COLUMN alert_rules.deleted_by_id IS '删除人'",
    ):
        op.execute(stmt)

    # ---- 字典种子 ----
    _ensure_type("alert_metric", "预警指标", "预警规则的统计指标口径")
    _insert_item("alert_metric", "LIMIT_HIT", "限流命中次数", 1)
    _insert_item("alert_metric", "COST_LIMIT_HIT", "费用超限次数", 2)
    _insert_item("alert_metric", "CIRCUIT_HIT", "熔断命中次数", 3)
    _insert_item("alert_metric", "UPSTREAM_ERROR_RATE", "上游失败率（%）", 4)
    _insert_item("alert_metric", "UPSTREAM_TIMEOUT_RATE", "上游超时率（%）", 5)
    _insert_item("alert_metric", "ALERT_RULE_HIT", "用量告警触达次数", 6)

    _ensure_type("alert_scope", "预警作用维度", "预警规则统计的对象维度")
    _insert_item("alert_scope", "GLOBAL", "全局", 1)
    _insert_item("alert_scope", "ALIAS", "模型", 2)
    _insert_item("alert_scope", "CHANNEL", "渠道", 3)
    _insert_item("alert_scope", "SYSTEM", "系统", 4)

    # 预警日志类型补充：规则预警；同时放宽 alert_send_logs 类型 CHECK
    _insert_item("alert_type", "RULE_ALERT", "规则预警", 4)
    op.execute("ALTER TABLE alert_send_logs DROP CONSTRAINT ck_alert_send_logs_type")
    op.execute(
        "ALTER TABLE alert_send_logs ADD CONSTRAINT ck_alert_send_logs_type "
        "CHECK (alert_type IN ('KEY_EXPIRY', 'PERSONAL_KEY_ABUSE', 'TEST_SEND', 'RULE_ALERT'))"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS alert_rules CASCADE")
    op.execute("DROP SEQUENCE IF EXISTS alert_rules_id_seq")
    op.execute("DELETE FROM sys_dict_items WHERE type_code IN ('alert_metric', 'alert_scope')")
    op.execute("DELETE FROM sys_dict_items WHERE type_code = 'alert_type' AND item_value = 'RULE_ALERT'")
    op.execute("DELETE FROM sys_dict_types WHERE type_code IN ('alert_metric', 'alert_scope')")
    op.execute("ALTER TABLE alert_send_logs DROP CONSTRAINT ck_alert_send_logs_type")
    op.execute(
        "ALTER TABLE alert_send_logs ADD CONSTRAINT ck_alert_send_logs_type "
        "CHECK (alert_type IN ('KEY_EXPIRY', 'PERSONAL_KEY_ABUSE', 'TEST_SEND'))"
    )
