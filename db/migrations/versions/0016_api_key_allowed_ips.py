"""0016 API Key 来源 IP 白名单

Revision ID: 0016

req2 / req10：Key 签发字段含来源 IP。空数组表示不额外限制；调用面命中白名单才放行。
不接受 0.0.0.0/0、::/0（产品原型约束，写入时由服务层校验）。
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
ALTER TABLE api_keys
    ADD COLUMN IF NOT EXISTS allowed_ips JSONB NOT NULL DEFAULT '[]'::jsonb;

COMMENT ON COLUMN api_keys.allowed_ips IS '来源 IP 白名单（CIDR 或单地址字符串数组）；空数组表示不限制';

-- CREATE OR REPLACE 不能在中间插入列改名；先 DROP 再建
DROP VIEW IF EXISTS v_api_key_list;
CREATE VIEW v_api_key_list AS
SELECT
    k.id, k.name, k.key_type, k.owner_type, k.key_prefix, k.status,
    k.expires_at, k.rpm_override, k.tpm_override, k.last_used_at,
    k.remark, k.version, k.created_at,
    k.bound_system_id, k.bound_staff_id, k.allowed_ips,
    s.system_code AS bound_system_code, s.name AS bound_system_name,
    st.name AS bound_staff_name
FROM api_keys k
LEFT JOIN integrated_systems s ON s.id = k.bound_system_id
LEFT JOIN staff st ON st.id = k.bound_staff_id
WHERE k.deleted IS FALSE;

COMMENT ON VIEW v_api_key_list IS 'Key 列表视图：关联系统/人员名与 allowed_ips；绝不含 key_hash';
"""
    )


def downgrade() -> None:
    op.execute(
        """
DROP VIEW IF EXISTS v_api_key_list;
CREATE VIEW v_api_key_list AS
SELECT
    k.id, k.name, k.key_type, k.owner_type, k.key_prefix, k.status,
    k.expires_at, k.rpm_override, k.tpm_override, k.last_used_at,
    k.remark, k.version, k.created_at,
    k.bound_system_id, k.bound_staff_id,
    s.system_code AS bound_system_code, s.name AS bound_system_name,
    st.name AS bound_staff_name
FROM api_keys k
LEFT JOIN integrated_systems s ON s.id = k.bound_system_id
LEFT JOIN staff st ON st.id = k.bound_staff_id
WHERE k.deleted IS FALSE;

ALTER TABLE api_keys DROP COLUMN IF EXISTS allowed_ips;
"""
    )
