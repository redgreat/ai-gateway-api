"""0005 调用日志（分区）+ 审计（model_call_logs / admin_operation_logs）

Revision ID: 0005
"""

from alembic import op

revision = "0005"
down_revision = "0004"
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
-- ============ model_call_logs（按月 RANGE 分区）============
CREATE TABLE model_call_logs (
    id               BIGINT GENERATED ALWAYS AS IDENTITY,
    created_at       TIMESTAMPTZ NOT NULL,
    request_id       VARCHAR(36) NOT NULL,
    finished_at      TIMESTAMPTZ,
    api_key_id       CHAR(12),
    key_prefix       VARCHAR(16),
    alias            VARCHAR(64),
    alias_revision_no INTEGER,
    channel_id       CHAR(12),
    channel_model_id CHAR(12),
    upstream_model   VARCHAR(128),
    attempts         JSONB,
    endpoint         VARCHAR(32) NOT NULL,
    is_stream        BOOLEAN     NOT NULL,
    system_code      VARCHAR(32),
    module           VARCHAR(64),
    user_login       VARCHAR(64),
    source_missing   VARCHAR(16)[],
    trace_id         VARCHAR(64),
    is_retry         BOOLEAN,
    sdk_version      VARCHAR(32),
    client_ip        INET,
    attachments      JSONB,
    ext              JSONB,
    status           VARCHAR(24) NOT NULL,
    http_status      SMALLINT,
    error_code       VARCHAR(64),
    error_message    VARCHAR(2000),
    reject_layer     VARCHAR(16),
    prompt_tokens    BIGINT,
    completion_tokens BIGINT,
    cached_tokens    BIGINT,
    total_tokens     BIGINT,
    usage_source     VARCHAR(16),
    latency_ms       INTEGER,
    ttft_ms          INTEGER,
    PRIMARY KEY (id, created_at),
    CONSTRAINT ck_model_call_logs_status CHECK (status IN (
        'SUCCESS', 'UPSTREAM_ERROR', 'REJECTED_AUTH', 'REJECTED_SOURCE',
        'REJECTED_LIMIT', 'REJECTED_KILL', 'CLIENT_ABORTED', 'GATEWAY_ERROR'
    )),
    CONSTRAINT ck_model_call_logs_usage_source CHECK (usage_source IS NULL OR usage_source IN ('UPSTREAM', 'ESTIMATED', 'MISSING'))
) PARTITION BY RANGE (created_at);

COMMENT ON TABLE  model_call_logs IS '模型调用日志（按月分区）；prompt/completion 内容不入库';
COMMENT ON COLUMN model_call_logs.request_id IS 'UUIDv7，对外关联键（X-Request-Id 回传）';
COMMENT ON COLUMN model_call_logs.attempts IS '各次尝试 [{"channel_model_id","status","http_status","latency_ms","error_code"}]';
COMMENT ON COLUMN model_call_logs.endpoint IS '端点：chat.completions / embeddings';
COMMENT ON COLUMN model_call_logs.source_missing IS '未传的必填来源字段列表，如 {module,user}';
COMMENT ON COLUMN model_call_logs.is_retry IS '是否重试（同 trace_id 非首次）';
COMMENT ON COLUMN model_call_logs.status IS '结果：SUCCESS / UPSTREAM_ERROR / REJECTED_AUTH / REJECTED_SOURCE / REJECTED_LIMIT / REJECTED_KILL / CLIENT_ABORTED / GATEWAY_ERROR';
COMMENT ON COLUMN model_call_logs.error_message IS '脱敏截断后的错误信息，不含密钥';
COMMENT ON COLUMN model_call_logs.reject_layer IS '限流 / 关停命中层级';
COMMENT ON COLUMN model_call_logs.usage_source IS 'token 来源：UPSTREAM 上游返回 / ESTIMATED 网关估算 / MISSING 缺失（后两者界面显示待核对）';
COMMENT ON COLUMN model_call_logs.ttft_ms IS '首 token 耗时（流式）';

CREATE INDEX idx_model_call_logs_created ON model_call_logs USING BRIN (created_at);
CREATE INDEX idx_model_call_logs_system ON model_call_logs (system_code, created_at);
CREATE INDEX idx_model_call_logs_key ON model_call_logs (api_key_id, created_at);
CREATE INDEX idx_model_call_logs_alias ON model_call_logs (alias, created_at);
CREATE INDEX idx_model_call_logs_user ON model_call_logs (user_login, created_at);
CREATE INDEX idx_model_call_logs_request ON model_call_logs (request_id);
CREATE INDEX idx_model_call_logs_trace ON model_call_logs (trace_id);

-- DEFAULT 分区兜底（worker 对其非空告警）
CREATE TABLE model_call_logs_default PARTITION OF model_call_logs DEFAULT;

-- ============ admin_operation_logs（只增不改）============
CREATE SEQUENCE admin_operation_logs_id_seq;
CREATE TABLE admin_operation_logs (
    id            CHAR(12)    PRIMARY KEY DEFAULT ('OL' || lpad(nextval('admin_operation_logs_id_seq')::text, 10, '0')),
    staff_id      CHAR(12)    NOT NULL,
    action        VARCHAR(64) NOT NULL,
    resource_type VARCHAR(32),
    resource_id   CHAR(12),
    before_data   JSONB,
    after_data    JSONB,
    request_id    VARCHAR(36),
    client_ip     INET,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER SEQUENCE admin_operation_logs_id_seq OWNED BY admin_operation_logs.id;
CREATE INDEX idx_admin_operation_logs_resource ON admin_operation_logs (resource_type, resource_id, created_at);
CREATE INDEX idx_admin_operation_logs_staff ON admin_operation_logs (staff_id, created_at);

COMMENT ON TABLE  admin_operation_logs IS '后台操作日志：与业务写操作同事务写入，只增不改';
COMMENT ON COLUMN admin_operation_logs.action IS '操作，如 channel.activate / model_alias.publish';
COMMENT ON COLUMN admin_operation_logs.before_data IS '操作前快照（脱敏；密钥字段只记 ***changed***）';
COMMENT ON COLUMN admin_operation_logs.after_data IS '操作后快照（脱敏）';
""")

    # 建立前两个月 / 当月 / 下两个月分区，保证上线即有分区可写；
    # 后续由 worker 每日滚动预建（app.workers.partitions）。
    exec_ddl("""
DO $$
DECLARE
    month_start DATE;
    month_end DATE;
    part_name TEXT;
    i INT;
BEGIN
    FOR i IN -2..2 LOOP
        month_start := date_trunc('month', now())::date + (i || ' months')::interval;
        month_end := month_start + interval '1 month';
        part_name := 'model_call_logs_y' || to_char(month_start, 'YYYY') || 'm' || lpad(extract(month from month_start)::int::text, 2, '0');
        EXECUTE format(
            'CREATE TABLE IF NOT EXISTS %%I PARTITION OF model_call_logs FOR VALUES FROM (%%L) TO (%%L)',
            part_name, month_start, month_end
        );
    END LOOP;
END $$;
""")


def downgrade() -> None:
    exec_ddl("""
DROP TABLE IF EXISTS admin_operation_logs;
DROP TABLE IF EXISTS model_call_logs;
""")
