"""0013 价格策略列表视图 + 模型/系统视图补强（DBFirst）

Revision ID: 0013

- v_price_policy_list 新建：model_count / current_version_no 内联，消除 service 层 N+1
- v_model_alias_list 重建：附 price_policy_id / price_policy_name（CREATE OR REPLACE 尾部加列）
- v_system_list 重建：附已登记 / 未登记模块计数
视图列备注逐列补齐（视图列不继承基表备注）。
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def _exec_batch(sql: str) -> None:
    for stmt in sql.strip().split(";"):
        stmt = stmt.strip()
        if stmt:
            op.execute(stmt)


def upgrade() -> None:
    # ---- v_price_policy_list（新建） ----
    op.execute("""
CREATE VIEW v_price_policy_list AS
SELECT
    p.id, p.name, p.status, p.current_version_id, p.remark, p.version,
    p.created_at, p.updated_at,
    v.version_no AS current_version_no,
    (SELECT count(*) FROM model_aliases a
      WHERE a.price_policy_id = p.id AND a.deleted IS FALSE) AS model_count,
    st.name AS created_by_name
FROM price_policies p
LEFT JOIN price_policy_versions v ON v.id = p.current_version_id
LEFT JOIN staff st ON st.id = p.created_by_id
WHERE p.deleted IS FALSE
""")
    op.execute("COMMENT ON VIEW v_price_policy_list IS '价格策略列表视图：附生效版本号、绑定模型数、创建人姓名'")

    # ---- v_model_alias_list 重建（尾部加列，原列备注保留） ----
    op.execute("DROP VIEW v_model_alias_list")
    op.execute("""
CREATE VIEW v_model_alias_list AS
SELECT
    a.id, a.alias, a.display_name, a.modality, a.status, a.remark, a.version,
    a.current_revision_id, a.published_at, a.created_at, a.updated_at,
    (SELECT count(*) FROM model_upstream_routes r WHERE r.alias_id = a.id AND r.deleted IS FALSE AND r.is_enabled) AS route_count,
    (SELECT max(revision_no) FROM model_alias_revisions v WHERE v.alias_id = a.id) AS latest_revision_no,
    a.price_policy_id,
    pp.name AS price_policy_name
FROM model_aliases a
LEFT JOIN price_policies pp ON pp.id = a.price_policy_id AND pp.deleted IS FALSE
WHERE a.deleted IS FALSE
""")
    op.execute("COMMENT ON VIEW v_model_alias_list IS '别名列表视图：附启用线路数、最新修订号、计价策略'")

    # ---- v_system_list 重建（加登记/未登记模块计数） ----
    op.execute("DROP VIEW v_system_list")
    op.execute("""
CREATE VIEW v_system_list AS
SELECT
    s.id, s.system_code, s.name, s.access_mode, s.min_sdk_version, s.required_fields,
    s.status, s.remark, s.version, s.created_at, s.updated_at,
    st.name AS owner_name,
    (SELECT count(*) FROM system_modules sm WHERE sm.system_code = s.system_code) AS module_count,
    (SELECT count(*) FROM system_modules sm WHERE sm.system_code = s.system_code AND sm.is_registered) AS registered_module_count,
    (SELECT count(*) FROM system_modules sm WHERE sm.system_code = s.system_code AND NOT sm.is_registered) AS unregistered_module_count,
    (SELECT count(*) FROM api_keys k WHERE k.bound_system_id = s.id AND k.deleted IS FALSE) AS key_count
FROM integrated_systems s
LEFT JOIN staff st ON st.id = s.owner_staff_id
WHERE s.deleted IS FALSE
""")
    op.execute("COMMENT ON VIEW v_system_list IS '系统列表视图：附负责人姓名、模块数（含登记/未登记）、Key 数'")

    # ---- 视图列备注（新增列 + 重建后丢失的原列备注全部重写） ----
    _exec_batch(_VIEW_COL_COMMENTS)


_VIEW_COL_COMMENTS = """
COMMENT ON COLUMN v_price_policy_list.id IS '主键：PP 前缀 + 10 位序列号';
COMMENT ON COLUMN v_price_policy_list.name IS '策略名称（未删除行内唯一）';
COMMENT ON COLUMN v_price_policy_list.status IS 'DRAFT 草稿 / PUBLISHED 已发布 / DISABLED 已停用';
COMMENT ON COLUMN v_price_policy_list.current_version_id IS '当前生效版本（price_policy_versions.id）';
COMMENT ON COLUMN v_price_policy_list.remark IS '备注';
COMMENT ON COLUMN v_price_policy_list.version IS '乐观锁版本号';
COMMENT ON COLUMN v_price_policy_list.created_at IS '创建时间';
COMMENT ON COLUMN v_price_policy_list.updated_at IS '更新时间';
COMMENT ON COLUMN v_price_policy_list.current_version_no IS '当前生效版本号（改价每次 +1）';
COMMENT ON COLUMN v_price_policy_list.model_count IS '绑定该策略的未删除模型数';
COMMENT ON COLUMN v_price_policy_list.created_by_name IS '创建人姓名';
COMMENT ON COLUMN v_model_alias_list.id IS '主键：前缀 + 10 位序列号';
COMMENT ON COLUMN v_model_alias_list.alias IS '模型别名（业务调用用名）';
COMMENT ON COLUMN v_model_alias_list.display_name IS '展示名';
COMMENT ON COLUMN v_model_alias_list.modality IS '模态：CHAT / EMBEDDING / RERANK 等';
COMMENT ON COLUMN v_model_alias_list.status IS 'DRAFT 草稿 / PUBLISHED 已发布 / DISABLED 已停用';
COMMENT ON COLUMN v_model_alias_list.remark IS '备注';
COMMENT ON COLUMN v_model_alias_list.version IS '乐观锁版本号';
COMMENT ON COLUMN v_model_alias_list.current_revision_id IS '当前生效修订';
COMMENT ON COLUMN v_model_alias_list.published_at IS '最近发布时间';
COMMENT ON COLUMN v_model_alias_list.created_at IS '创建时间';
COMMENT ON COLUMN v_model_alias_list.updated_at IS '更新时间';
COMMENT ON COLUMN v_model_alias_list.route_count IS '启用线路数';
COMMENT ON COLUMN v_model_alias_list.latest_revision_no IS '最新修订号';
COMMENT ON COLUMN v_model_alias_list.price_policy_id IS '绑定价格策略（price_policies.id）；发布强制非空';
COMMENT ON COLUMN v_model_alias_list.price_policy_name IS '价格策略名称';
COMMENT ON COLUMN v_system_list.id IS '主键：前缀 + 10 位序列号';
COMMENT ON COLUMN v_system_list.system_code IS '系统编码（小写字母开头，业务上报 X-GW-System 必须命中）';
COMMENT ON COLUMN v_system_list.name IS '系统名称';
COMMENT ON COLUMN v_system_list.access_mode IS '接入方式：SDK_PYTHON / SDK_JAVA / LANGCHAIN / PERSONAL_TOOL / DIRECT';
COMMENT ON COLUMN v_system_list.min_sdk_version IS '最低 SDK 版本契约；低于则 426 拒绝';
COMMENT ON COLUMN v_system_list.required_fields IS '来源字段契约：JSONB，缺省 {"system": true, "module": true, "user": true}';
COMMENT ON COLUMN v_system_list.status IS 'ACTIVE 启用 / DISABLED 停用';
COMMENT ON COLUMN v_system_list.remark IS '备注';
COMMENT ON COLUMN v_system_list.version IS '乐观锁版本号';
COMMENT ON COLUMN v_system_list.created_at IS '创建时间';
COMMENT ON COLUMN v_system_list.updated_at IS '更新时间';
COMMENT ON COLUMN v_system_list.owner_name IS '负责人姓名';
COMMENT ON COLUMN v_system_list.module_count IS '已上报模块总数';
COMMENT ON COLUMN v_system_list.registered_module_count IS '已登记模块数';
COMMENT ON COLUMN v_system_list.unregistered_module_count IS '未登记模块数（需跟进登记）';
COMMENT ON COLUMN v_system_list.key_count IS '绑定 Key 数'
"""


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS v_price_policy_list")
    # 回滚到 0006 原版视图（不含计价 / 登记计数列）
    op.execute("DROP VIEW v_model_alias_list")
    op.execute("""
CREATE VIEW v_model_alias_list AS
SELECT
    a.id, a.alias, a.display_name, a.modality, a.status, a.remark, a.version,
    a.current_revision_id, a.published_at, a.created_at, a.updated_at,
    (SELECT count(*) FROM model_upstream_routes r WHERE r.alias_id = a.id AND r.deleted IS FALSE AND r.is_enabled) AS route_count,
    (SELECT max(revision_no) FROM model_alias_revisions v WHERE v.alias_id = a.id) AS latest_revision_no
FROM model_aliases a
WHERE a.deleted IS FALSE
""")
    op.execute("DROP VIEW v_system_list")
    op.execute("""
CREATE VIEW v_system_list AS
SELECT
    s.id, s.system_code, s.name, s.access_mode, s.min_sdk_version, s.required_fields,
    s.status, s.remark, s.version, s.created_at, s.updated_at,
    st.name AS owner_name,
    (SELECT count(*) FROM system_modules sm WHERE sm.system_code = s.system_code) AS module_count,
    (SELECT count(*) FROM api_keys k WHERE k.bound_system_id = s.id AND k.deleted IS FALSE) AS key_count
FROM integrated_systems s
LEFT JOIN staff st ON st.id = s.owner_staff_id
WHERE s.deleted IS FALSE
""")
