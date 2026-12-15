"""0011 价格策略域（price_policies / price_policy_versions）+ 调用日志成本列

Revision ID: 0011
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def exec_ddl(sql: str) -> None:
    op.get_bind().exec_driver_sql(sql)


def upgrade() -> None:
    exec_ddl("""
-- ============ price_policies ============
CREATE SEQUENCE price_policies_id_seq;
CREATE TABLE price_policies (
    id                 CHAR(12)     PRIMARY KEY DEFAULT ('PP' || lpad(nextval('price_policies_id_seq')::text, 10, '0')),
    name               VARCHAR(64)  NOT NULL,
    status             VARCHAR(16)  NOT NULL DEFAULT 'DRAFT',
    current_version_id CHAR(12),
    remark             VARCHAR(500),
    version            INTEGER      NOT NULL DEFAULT 0,
    created_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    created_by_id      CHAR(12),
    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_by_id      CHAR(12),
    deleted            BOOLEAN      NOT NULL DEFAULT FALSE,
    deleted_at         TIMESTAMPTZ,
    deleted_by_id      CHAR(12),
    CONSTRAINT ck_price_policies_status CHECK (status IN ('DRAFT', 'PUBLISHED', 'DISABLED'))
);
ALTER SEQUENCE price_policies_id_seq OWNED BY price_policies.id;
CREATE UNIQUE INDEX uk_price_policies_name ON price_policies (name) WHERE deleted IS FALSE;
CREATE TRIGGER trg_price_policies_updated BEFORE UPDATE ON price_policies FOR EACH ROW EXECUTE FUNCTION set_last_update();
CREATE TRIGGER trg_price_policies_notify AFTER INSERT OR UPDATE ON price_policies FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  price_policies IS '价格策略：按 Token 峰谷计价；已发布每次改价生成新版本，历史费用按命中版本冻结';
COMMENT ON COLUMN price_policies.status IS 'DRAFT 草稿（模型不可选）/ PUBLISHED 已发布 / DISABLED 已停用（有模型使用时不可停用）';
COMMENT ON COLUMN price_policies.current_version_id IS '当前生效版本；仅已发布策略有值';

-- ============ price_policy_versions（不可变）============
CREATE SEQUENCE price_policy_versions_id_seq;
CREATE TABLE price_policy_versions (
    id            CHAR(12)     PRIMARY KEY DEFAULT ('PV' || lpad(nextval('price_policy_versions_id_seq')::text, 10, '0')),
    policy_id     CHAR(12)     NOT NULL,
    version_no    INTEGER      NOT NULL,
    periods       JSONB        NOT NULL,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    created_by_id CHAR(12),
    CONSTRAINT uk_price_policy_versions_no UNIQUE (policy_id, version_no),
    CONSTRAINT ck_price_policy_versions_periods CHECK (jsonb_typeof(periods) = 'array')
);
ALTER SEQUENCE price_policy_versions_id_seq OWNED BY price_policy_versions.id;
CREATE INDEX idx_price_policy_versions_policy ON price_policy_versions (policy_id, version_no DESC);
CREATE TRIGGER trg_price_policy_versions_notify AFTER INSERT ON price_policy_versions FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  price_policy_versions IS '价格策略版本：发布后不可变；periods 为时段单价网格';
COMMENT ON COLUMN price_policy_versions.periods IS '时段网格 [{"day_type":"ALL|WORKDAY|WEEKEND","start_min":0,"end_min":480,"input_price":10.0,"output_price":30.0}]；start/end 为北京时间分钟内边界左闭右开，单价单位 元/百万Token；每个日类型须无重叠无空档覆盖 0-1440';

-- ============ model_call_logs 成本列 ============
ALTER TABLE model_call_logs ADD COLUMN price_version_id CHAR(12);
ALTER TABLE model_call_logs ADD COLUMN input_cost  NUMERIC(20,8);
ALTER TABLE model_call_logs ADD COLUMN output_cost NUMERIC(20,8);
ALTER TABLE model_call_logs ADD COLUMN total_cost  NUMERIC(20,8);
ALTER TABLE model_call_logs ADD COLUMN cost_status VARCHAR(16);
ALTER TABLE model_call_logs ADD CONSTRAINT ck_model_call_logs_cost_status
    CHECK (cost_status IS NULL OR cost_status IN ('PRICED', 'NO_POLICY', 'NO_USAGE', 'PENDING_REVIEW'));

COMMENT ON COLUMN model_call_logs.price_version_id IS '命中计价版本：费用按该版本单价冻结口径';
COMMENT ON COLUMN model_call_logs.total_cost IS '本次调用成本（元）：input/output 分别按命中时段单价折算合计';
COMMENT ON COLUMN model_call_logs.cost_status IS 'PRICED 已计价 / NO_POLICY 未绑价格策略 / NO_USAGE 无用量不计费 / PENDING_REVIEW 流中断按已产出计费待核对';
""")


def downgrade() -> None:
    exec_ddl("""
ALTER TABLE model_call_logs DROP CONSTRAINT IF EXISTS ck_model_call_logs_cost_status;
ALTER TABLE model_call_logs DROP COLUMN IF EXISTS cost_status;
ALTER TABLE model_call_logs DROP COLUMN IF EXISTS total_cost;
ALTER TABLE model_call_logs DROP COLUMN IF EXISTS output_cost;
ALTER TABLE model_call_logs DROP COLUMN IF EXISTS input_cost;
ALTER TABLE model_call_logs DROP COLUMN IF EXISTS price_version_id;
DROP TABLE IF EXISTS price_policy_versions;
DROP TABLE IF EXISTS price_policies;
DROP SEQUENCE IF EXISTS price_policy_versions_id_seq;
DROP SEQUENCE IF EXISTS price_policies_id_seq;
""")
