"""Redis 补记失败的用量与调用日志同事务落库。"""

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE usage_retries (
            event_id UUID PRIMARY KEY,
            occurred_at TIMESTAMPTZ NOT NULL,
            rules JSONB NOT NULL,
            tokens BIGINT NOT NULL,
            cost NUMERIC NOT NULL,
            retry_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX idx_usage_retries_due ON usage_retries (retry_at);
        COMMENT ON TABLE usage_retries IS '待补记的 Redis 用量，成功或窗口过期后删除';
        COMMENT ON COLUMN usage_retries.event_id IS '单次网关结算的幂等编号';
        COMMENT ON COLUMN usage_retries.occurred_at IS '原始结算时刻，决定所属窗口';
        COMMENT ON COLUMN usage_retries.rules IS '准入时匹配的用量规则';
        COMMENT ON COLUMN usage_retries.tokens IS '本次应补记的 Token 数';
        COMMENT ON COLUMN usage_retries.cost IS '本次应补记的费用';
        COMMENT ON COLUMN usage_retries.retry_at IS '下次允许领取时间，领取后短暂租约防止并发重复执行';
    """)


def downgrade() -> None:
    op.execute("DROP TABLE usage_retries")
