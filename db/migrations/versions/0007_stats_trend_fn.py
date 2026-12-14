"""0007 概览趋势统计函数（DBFirst 可编程对象）

Revision ID: 0007

- fn_getcalltrendbysince：按固定桶宽聚合调用量趋势，供概览页分钟级/小时级图表；
  空桶补零（generate_series 左连接），前端无需补点。
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 修正 0006 概览函数：状态枚举为细分值（UPSTREAM_ERROR/GATEWAY_ERROR/REJECTED_*），
    # 原 FAILED/REJECTED 单值匹配全落空——按前缀与枚举集重定义口径
    op.execute("""
CREATE OR REPLACE FUNCTION fn_getstatsbysince(p_since TIMESTAMPTZ)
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
$$ LANGUAGE sql STABLE;

COMMENT ON FUNCTION fn_getstatsbysince(TIMESTAMPTZ) IS '概览统计：按起始时间聚合调用量/成功率/token/延迟；failed=上游+网关错误，rejected=各类拒绝';
""")

    op.execute("""
CREATE OR REPLACE FUNCTION fn_getcalltrendbysince(p_since TIMESTAMPTZ, p_bucket_secs INT)
RETURNS TABLE (
    bucket TIMESTAMPTZ,
    total BIGINT,
    success BIGINT,
    failed BIGINT,
    rejected BIGINT,
    total_tokens BIGINT
) AS $$
    SELECT
        s.bucket_start AS bucket,
        COALESCE(count(l.request_id), 0),
        COALESCE(count(l.request_id) FILTER (WHERE l.status = 'SUCCESS'), 0),
        COALESCE(count(l.request_id) FILTER (WHERE l.status IN ('UPSTREAM_ERROR', 'GATEWAY_ERROR')), 0),
        COALESCE(count(l.request_id) FILTER (WHERE starts_with(l.status, 'REJECTED_')), 0),
        COALESCE(sum(l.total_tokens), 0)
    FROM generate_series(
        to_timestamp(floor(extract(epoch FROM p_since) / p_bucket_secs) * p_bucket_secs),
        now(),
        make_interval(secs => p_bucket_secs)
    ) AS s(bucket_start)
    LEFT JOIN model_call_logs l
        ON l.created_at >= s.bucket_start
       AND l.created_at <  s.bucket_start + make_interval(secs => p_bucket_secs)
    GROUP BY s.bucket_start
    ORDER BY s.bucket_start;
$$ LANGUAGE sql STABLE;

COMMENT ON FUNCTION fn_getcalltrendbysince(TIMESTAMPTZ, INT) IS '概览趋势：按桶宽聚合调用量/成功/失败/拒绝/token（generate_series 补空桶）';
""")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS fn_getcalltrendbysince(TIMESTAMPTZ, INT)")
