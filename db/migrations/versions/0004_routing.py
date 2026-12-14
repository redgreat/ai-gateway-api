"""0004 路由域（routing_rules / routing_kills）

Revision ID: 0004
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def exec_ddl(sql: str) -> None:
    """执行原生 DDL：走驱动直传，不做 SQLAlchemy 绑定参数解析。

    必须用本函数而不是 exec_ddl()：DDL 里 JSONB 默认值含 `":true"` 这类
    冒号序列会被 SQLAlchemy 误认成绑定参数。
    """

    op.get_bind().exec_driver_sql(sql)


def upgrade() -> None:
    exec_ddl("""
-- ============ routing_rules ============
CREATE SEQUENCE routing_rules_id_seq;
CREATE TABLE routing_rules (
    id          CHAR(12)     PRIMARY KEY DEFAULT ('RR' || lpad(nextval('routing_rules_id_seq')::text, 10, '0')),
    layer       VARCHAR(16)  NOT NULL,
    target      JSONB        NOT NULL,
    target_key  VARCHAR(256) NOT NULL,
    metric      VARCHAR(16)  NOT NULL,
    window_unit VARCHAR(16)  NOT NULL,
    threshold   NUMERIC(20,4) NOT NULL,
    action      VARCHAR(16)  NOT NULL DEFAULT 'REJECT',
    is_enabled  BOOLEAN      NOT NULL DEFAULT TRUE,
    version     INTEGER      NOT NULL DEFAULT 0,
    remark      VARCHAR(500),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    created_by_id CHAR(12),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_by_id CHAR(12),
    deleted     BOOLEAN      NOT NULL DEFAULT FALSE,
    deleted_at  TIMESTAMPTZ,
    deleted_by_id CHAR(12),
    CONSTRAINT ck_routing_rules_layer CHECK (layer IN ('GLOBAL_DEFAULT', 'MODEL', 'API', 'SYSTEM', 'MODULE', 'USER')),
    CONSTRAINT ck_routing_rules_metric CHECK (metric IN ('RPM', 'TPM', 'REQUESTS', 'TOKENS', 'COST')),
    CONSTRAINT ck_routing_rules_window CHECK (window_unit IN ('MINUTE', 'HOUR', 'DAY', 'MONTH')),
    CONSTRAINT ck_routing_rules_threshold CHECK (threshold > 0),
    CONSTRAINT ck_routing_rules_action CHECK (action IN ('REJECT', 'CIRCUIT_BREAK', 'ALERT')),
    CONSTRAINT ck_routing_rules_breaker CHECK (action <> 'CIRCUIT_BREAK' OR layer = 'MODEL')
);
ALTER SEQUENCE routing_rules_id_seq OWNED BY routing_rules.id;
CREATE UNIQUE INDEX uk_routing_rules_target ON routing_rules (target_key, metric, window_unit) WHERE deleted IS FALSE;
CREATE TRIGGER trg_routing_rules_updated BEFORE UPDATE ON routing_rules FOR EACH ROW EXECUTE FUNCTION set_last_update();
CREATE TRIGGER trg_routing_rules_notify AFTER INSERT OR UPDATE ON routing_rules FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  routing_rules IS '限额规则：按层级定义窗口内阈值，超限动作拒绝 / 熔断 / 告警';
COMMENT ON COLUMN routing_rules.layer IS '层级：GLOBAL_DEFAULT 全局默认 / MODEL 模型 / API 单 Key / SYSTEM 系统 / MODULE 模块 / USER 使用人';
COMMENT ON COLUMN routing_rules.target IS '结构化标识，如 {"alias":"gpt-4o"} {"system_code":"crm","module":"visit"}';
COMMENT ON COLUMN routing_rules.target_key IS '由 target 规范化的查找键，如 MODULE:crm:visit_summary';
COMMENT ON COLUMN routing_rules.metric IS '指标：RPM 每分钟请求 / TPM 每分钟 token / REQUESTS 窗口请求数 / TOKENS 窗口 token / COST 窗口成本';
COMMENT ON COLUMN routing_rules.window_unit IS '窗口：MINUTE / HOUR / DAY（北京自然日）/ MONTH（北京自然月）';
COMMENT ON COLUMN routing_rules.action IS '超限动作：REJECT 拒绝 / CIRCUIT_BREAK 熔断（仅 MODEL 层）/ ALERT 告警放行';

-- ============ routing_kills ============
CREATE SEQUENCE routing_kills_id_seq;
CREATE TABLE routing_kills (
    id          CHAR(12)     PRIMARY KEY DEFAULT ('RK' || lpad(nextval('routing_kills_id_seq')::text, 10, '0')),
    layer       VARCHAR(16)  NOT NULL,
    target      JSONB        NOT NULL,
    target_key  VARCHAR(256) NOT NULL,
    reason      VARCHAR(500) NOT NULL,
    status      VARCHAR(16)  NOT NULL DEFAULT 'ACTIVE',
    expires_at  TIMESTAMPTZ,
    lifted_at   TIMESTAMPTZ,
    lifted_by_id CHAR(12),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now(),
    created_by_id CHAR(12),
    CONSTRAINT ck_routing_kills_layer CHECK (layer IN ('MODEL', 'SYSTEM', 'MODULE', 'USER', 'API_KEY')),
    CONSTRAINT ck_routing_kills_status CHECK (status IN ('ACTIVE', 'LIFTED'))
);
ALTER SEQUENCE routing_kills_id_seq OWNED BY routing_kills.id;
CREATE INDEX idx_routing_kills_target ON routing_kills (target_key) WHERE status = 'ACTIVE';
CREATE TRIGGER trg_routing_kills_notify AFTER INSERT OR UPDATE ON routing_kills FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  routing_kills IS '立即关停：生效行快照进内存，调用面毫秒级拦截';
COMMENT ON COLUMN routing_kills.layer IS '层级：MODEL / SYSTEM / MODULE / USER / API_KEY';
COMMENT ON COLUMN routing_kills.status IS '状态：ACTIVE 生效 / LIFTED 已解除';
COMMENT ON COLUMN routing_kills.expires_at IS '到期自动失效；空须手动解除';
COMMENT ON COLUMN routing_kills.reason IS '关停原因（必填，展示给调用方）';
""")


def downgrade() -> None:
    exec_ddl("""
DROP TABLE IF EXISTS routing_kills;
DROP TABLE IF EXISTS routing_rules;
""")
