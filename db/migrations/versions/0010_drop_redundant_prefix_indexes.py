"""0010 清理前缀冗余索引（强制测试哨兵捕获）

Revision ID: 0010

- idx_channel_models_channel(channel_id)：被 uk_channel_models_upstream(channel_id, upstream_model)
  最左前缀覆盖；全部查询路径都带 deleted IS FALSE 过滤（与部分索引谓词一致），可安全使用唯一索引；
- idx_model_upstream_routes_alias(alias_id)：被 0009 新增 uk_model_upstream_routes_pair
  (alias_id, channel_model_id) 最左前缀覆盖。
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_channel_models_channel")
    op.execute("DROP INDEX IF EXISTS idx_model_upstream_routes_alias")


def downgrade() -> None:
    op.execute("CREATE INDEX idx_channel_models_channel ON channel_models (channel_id)")
    op.execute("CREATE INDEX idx_model_upstream_routes_alias ON model_upstream_routes (alias_id)")
