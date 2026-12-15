"""0012 价格策略域注释补全 + 调用日志成本列分区注释同步

Revision ID: 0012

PG 分区不自动继承「分区创建后」父表新增列的备注，须逐分区拷贝（模式同 0006）。
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

# 公共审计列备注口径与 0006 保持一致
_AUDIT_COMMENTS = {
    "id": "主键：前缀 + 10 位序列号（见各表序列）",
    "version": "乐观锁版本号：更新时必须携带，不一致则并发冲突",
    "created_at": "创建时间",
    "created_by_id": "创建人（staff.id）",
    "updated_at": "更新时间（set_last_update 触发器维护，应用不得手写）",
    "updated_by_id": "更新人（staff.id）",
    "deleted": "逻辑删除标记；唯一索引均带 WHERE deleted IS FALSE",
    "deleted_at": "逻辑删除时间",
    "deleted_by_id": "删除人（staff.id）",
    "remark": "备注",
}

_POLICY_COMMENTS = {
    "name": "策略名称（未删除行内唯一）",
    "version_no": "版本号：发布为 1，之后每次改价 +1；同策略内唯一",
    "policy_id": "所属价格策略（price_policies.id）",
}


def upgrade() -> None:
    bind = op.get_bind()

    # ---- 表列注释：price_policies / price_policy_versions ----
    cols_result = bind.exec_driver_sql(
        "SELECT attrelid::regclass::text AS tbl, attname AS col FROM pg_attribute "
        "WHERE attnum > 0 AND NOT attisdropped "
        "AND attrelid IN ('price_policies'::regclass, 'price_policy_versions'::regclass)"
    ).fetchall()
    existing = {(row[0], row[1]) for row in cols_result}

    wanted = dict(_AUDIT_COMMENTS)
    wanted.update(_POLICY_COMMENTS)
    for tbl in ("price_policies", "price_policy_versions"):
        for col, text in wanted.items():
            if (tbl, col) in existing:
                bind.exec_driver_sql(f"COMMENT ON COLUMN {tbl}.{col} IS '{text}'")

    # ---- 序列注释 ----
    bind.exec_driver_sql("COMMENT ON SEQUENCE price_policies_id_seq IS 'price_policies 主键序列（PP 前缀 + 10 位）'")
    bind.exec_driver_sql(
        "COMMENT ON SEQUENCE price_policy_versions_id_seq IS 'price_policy_versions 主键序列（PV 前缀 + 10 位）'"
    )

    # ---- model_call_logs 成本列父表注释（total_cost/cost_status 已在 0011） ----
    cost_comments = {
        "price_version_id": "命中的价格策略版本（price_policy_versions.id）；费用按该版本冻结口径计算",
        "input_cost": "输入 Token 成本（元）：prompt_tokens × 命中时段输入单价 / 1e6",
        "output_cost": "输出 Token 成本（元）：completion_tokens × 命中时段输出单价 / 1e6",
    }
    for col, text in cost_comments.items():
        bind.exec_driver_sql(f"COMMENT ON COLUMN model_call_logs.{col} IS '{text}'")

    # ---- 分区逐列拷贝：PG 不继承分区创建后父表新增列的备注 ----
    parts = bind.exec_driver_sql(
        "SELECT inhrelid::regclass::text FROM pg_inherits WHERE inhparent = 'model_call_logs'::regclass"
    ).fetchall()
    parent_comments = bind.exec_driver_sql(
        "SELECT a.attname, col_description('model_call_logs'::regclass, a.attnum) "
        "FROM pg_attribute a WHERE a.attrelid = 'model_call_logs'::regclass AND a.attnum > 0 AND NOT a.attisdropped"
    ).fetchall()
    for row in parts:
        for col, comment in parent_comments:
            if comment:
                escaped = comment.replace("'", "''")
                bind.exec_driver_sql(f"COMMENT ON COLUMN {row[0]}.{col} IS '{escaped}'")


def downgrade() -> None:
    # 备注不回滚（同 0009 口径：回滚备注无意义且成本不对称）
    pass
