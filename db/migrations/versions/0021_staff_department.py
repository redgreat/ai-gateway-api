"""0021 人员表补部门字段（用户中心 departmentName 同步）

Revision ID: 0021

背景：用户管理页要展示部门。本地 staff 表原本没有部门列，
部门从用户中心用户详情（GET /v1/user/users/{id} 的 departmentName）拉取落库。

约定：
- staff.department IS NULL = 尚未同步过
- staff.department = '' = 已同步但用户中心无部门（避免每次列表都重复拉取）

变更：
1. staff 补 department 列
2. v_staff_list 视图补 department 列（列表页回填后直接可见）
"""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE staff ADD COLUMN IF NOT EXISTS department VARCHAR(128)")
    op.execute(
        "COMMENT ON COLUMN staff.department IS '部门名称（用户中心 departmentName 同步；NULL=未同步，空串=已同步无部门）'"
    )
    op.execute("DROP VIEW IF EXISTS v_staff_list")
    op.execute(
        """
CREATE VIEW v_staff_list AS
SELECT
    s.id, s.zr_employee_no, s.name, s.status, s.last_login_at, s.version, s.created_at,
    s.department,
    b.external_login AS ucs_login, b.last_synced_at AS ucs_synced_at
FROM staff s
LEFT JOIN identity_bindings b ON b.staff_id = s.id AND b.provider = 'UCS' AND b.deleted IS FALSE
WHERE s.deleted IS FALSE
"""
    )
    op.execute("COMMENT ON VIEW v_staff_list IS '人员列表视图：附部门与 UCS 绑定登录名'")
    for stmt in (
        "COMMENT ON COLUMN v_staff_list.id IS '主键：前缀 + 10 位序列号（见各表序列）'",
        "COMMENT ON COLUMN v_staff_list.zr_employee_no IS '工号（= UCS login_name），ZR + 8 位数字'",
        "COMMENT ON COLUMN v_staff_list.name IS '姓名（UCS 同步快照）'",
        "COMMENT ON COLUMN v_staff_list.status IS '状态：ACTIVE 在职 / DISABLED 停用'",
        "COMMENT ON COLUMN v_staff_list.last_login_at IS '最近一次登录管理台时间'",
        "COMMENT ON COLUMN v_staff_list.version IS '乐观锁版本号：更新时必须携带，不一致则并发冲突'",
        "COMMENT ON COLUMN v_staff_list.created_at IS '创建时间'",
        "COMMENT ON COLUMN v_staff_list.department IS '部门名称（用户中心同步；NULL=未同步）'",
        "COMMENT ON COLUMN v_staff_list.ucs_login IS 'UCS 登录账号（join identity_bindings）'",
        "COMMENT ON COLUMN v_staff_list.ucs_synced_at IS 'UCS 信息最近同步时间（join identity_bindings）'",
    ):
        op.execute(stmt)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS v_staff_list")
    op.execute(
        """
CREATE VIEW v_staff_list AS
SELECT
    s.id, s.zr_employee_no, s.name, s.status, s.last_login_at, s.version, s.created_at,
    b.external_login AS ucs_login, b.last_synced_at AS ucs_synced_at
FROM staff s
LEFT JOIN identity_bindings b ON b.staff_id = s.id AND b.provider = 'UCS' AND b.deleted IS FALSE
WHERE s.deleted IS FALSE
"""
    )
    op.execute("COMMENT ON VIEW v_staff_list IS '人员列表视图：附 UCS 绑定登录名'")
    op.execute("ALTER TABLE staff DROP COLUMN IF EXISTS department")
