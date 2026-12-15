"""0014 成本统计可编程对象（DBFirst）

Revision ID: 0014

- fn_getstatsbysince 重建：追加 total_cost / cost_pending_review 列（费用已落地，概览应覆盖）
- fn_getcostbydim 新建：按维度（系统/别名/使用人/Key前缀）聚合成本与调用量，费用对账雏形
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 返回列变更必须 DROP 重建（CREATE OR REPLACE 不允许改 TABLE 返回类型）
    op.execute("DROP FUNCTION fn_getstatsbysince(TIMESTAMPTZ)")
    op.execute("""
CREATE FUNCTION fn_getstatsbysince(p_since TIMESTAMPTZ)
RETURNS TABLE (
    total BIGINT,
    success BIGINT,
    failed BIGINT,
    rejected BIGINT,
    total_tokens BIGINT,
    avg_latency_ms NUMERIC,
    total_cost NUMERIC,
    cost_pending_review BIGINT
) AS $$
    SELECT
        count(*),
        count(*) FILTER (WHERE status = 'SUCCESS'),
        count(*) FILTER (WHERE status IN ('UPSTREAM_ERROR', 'GATEWAY_ERROR')),
        count(*) FILTER (WHERE starts_with(status, 'REJECTED_')),
        COALESCE(sum(model_call_logs.total_tokens), 0),
        round(avg(latency_ms)::numeric, 1),
        COALESCE(sum(model_call_logs.total_cost), 0),
        count(*) FILTER (WHERE cost_status = 'PENDING_REVIEW')
    FROM model_call_logs
    WHERE created_at >= p_since;
$$ LANGUAGE sql STABLE
""")
    op.execute(
        "COMMENT ON FUNCTION fn_getstatsbysince(TIMESTAMPTZ) IS "
        "'概览统计：按起始时间聚合调用量/成功率/token/延迟/成本（FILTER 单扫描）；"
        "total_cost 单位元，cost_pending_review 为估算或中断待核对笔数'"
    )

    op.execute("""
CREATE FUNCTION fn_getcostbydim(p_since TIMESTAMPTZ, p_dim VARCHAR)
RETURNS TABLE (
    dim_value VARCHAR,
    calls BIGINT,
    success_calls BIGINT,
    total_tokens BIGINT,
    input_cost NUMERIC,
    output_cost NUMERIC,
    total_cost NUMERIC,
    pending_review BIGINT
) AS $$
    SELECT
        CAST((CASE p_dim
            WHEN 'system' THEN model_call_logs.system_code
            WHEN 'alias'  THEN model_call_logs.alias
            WHEN 'user'   THEN model_call_logs.user_login
            WHEN 'key'    THEN model_call_logs.key_prefix
            WHEN 'module' THEN model_call_logs.system_code || ':' || COALESCE(model_call_logs.module, '')
        END) AS VARCHAR),
        count(*),
        count(*) FILTER (WHERE status = 'SUCCESS'),
        COALESCE(sum(model_call_logs.total_tokens), 0),
        COALESCE(sum(model_call_logs.input_cost), 0),
        COALESCE(sum(model_call_logs.output_cost), 0),
        COALESCE(sum(model_call_logs.total_cost), 0),
        count(*) FILTER (WHERE cost_status = 'PENDING_REVIEW')
    FROM model_call_logs
    WHERE created_at >= p_since
      AND p_dim IN ('system', 'alias', 'user', 'key', 'module')
    GROUP BY 1
    ORDER BY COALESCE(sum(model_call_logs.total_cost), 0) DESC NULLS LAST, count(*) DESC;
$$ LANGUAGE sql STABLE
""")
    op.execute(
        "COMMENT ON FUNCTION fn_getcostbydim(TIMESTAMPTZ, VARCHAR) IS "
        "'成本分维度聚合：p_dim ∈ system/alias/user/key/module（module 为 system:module 复合）；"
        "按成本降序，费用对账与成本来源追踪（req7）的数据基础'"
    )

    # 待核对队列部分索引：PENDING_REVIEW 是极少数行，索引体积极小；
    # 建在分区父表上自动传播到现有与未来分区
    op.execute(
        "CREATE INDEX idx_model_call_logs_pending_review ON model_call_logs (created_at DESC, id) "
        "WHERE cost_status = 'PENDING_REVIEW'"
    )
    op.execute(
        "COMMENT ON INDEX idx_model_call_logs_pending_review IS "
        "'费用待核对队列（cost_status=PENDING_REVIEW 部分索引）：估算/中断记录复核扫描用'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_model_call_logs_pending_review")
    op.execute("DROP FUNCTION IF EXISTS fn_getcostbydim(TIMESTAMPTZ, VARCHAR)")
    op.execute("DROP FUNCTION fn_getstatsbysince(TIMESTAMPTZ)")
    op.execute("""
CREATE FUNCTION fn_getstatsbysince(p_since TIMESTAMPTZ)
RETURNS TABLE (
    total BIGINT,
    success BIGINT,
    failed BIGINT,
    rejected BIGINT,
    total_tokens BIGINT,
    avg_latency_ms NUMERIC
) AS $$
    SELECT
        count(*),
        count(*) FILTER (WHERE status = 'SUCCESS'),
        count(*) FILTER (WHERE status IN ('UPSTREAM_ERROR', 'GATEWAY_ERROR')),
        count(*) FILTER (WHERE starts_with(status, 'REJECTED_')),
        COALESCE(sum(model_call_logs.total_tokens), 0),
        round(avg(latency_ms)::numeric, 1)
    FROM model_call_logs
    WHERE created_at >= p_since;
$$ LANGUAGE sql STABLE
""")
