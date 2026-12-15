"""0008 字典种子与后端枚举对齐（DBFirst：字典即枚举文档）

Revision ID: 0008

- call_status：3 个粗粒度值（SUCCESS/FAILED/REJECTED）从未匹配真实细分枚举，
  列表筛选永远查不到数据——替换为 CallStatus 枚举的 8 个细分值；
- owner_type：补 CUSTOMER（客户，二期预留但枚举已存在）；
- 同步修正类型备注。
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # call_status 细分化（与 app/domain/enums.py CallStatus 一一对应）
    op.execute(
        "DELETE FROM sys_dict_items WHERE type_code = 'call_status' AND item_value IN ('SUCCESS', 'FAILED', 'REJECTED')"
    )
    op.execute("""
INSERT INTO sys_dict_items (type_code, item_value, item_label, sort) VALUES
    ('call_status', 'SUCCESS',         '成功',       1),
    ('call_status', 'UPSTREAM_ERROR',  '上游错误',   2),
    ('call_status', 'GATEWAY_ERROR',   '网关错误',   3),
    ('call_status', 'REJECTED_AUTH',   '拒绝-认证',  4),
    ('call_status', 'REJECTED_SOURCE', '拒绝-溯源',  5),
    ('call_status', 'REJECTED_LIMIT',  '拒绝-限流',  6),
    ('call_status', 'REJECTED_KILL',   '拒绝-关停',  7),
    ('call_status', 'CLIENT_ABORTED',  '客户端中断', 8)
""")
    op.execute(
        "UPDATE sys_dict_types SET remark = 'SUCCESS/UPSTREAM_ERROR/GATEWAY_ERROR/REJECTED_*/CLIENT_ABORTED' WHERE type_code = 'call_status'"
    )

    # owner_type 补 CUSTOMER（枚举已存在，字典遗漏）
    # 唯一索引带 deleted 谓词，普通 ON CONFLICT 无法匹配——用 WHERE NOT EXISTS 防重
    op.execute("""
INSERT INTO sys_dict_items (type_code, item_value, item_label, sort)
SELECT 'owner_type', 'CUSTOMER', '客户', 3
WHERE NOT EXISTS (
    SELECT 1 FROM sys_dict_items WHERE type_code = 'owner_type' AND item_value = 'CUSTOMER' AND deleted IS FALSE
)
""")
    op.execute("UPDATE sys_dict_types SET remark = 'SYSTEM/PERSONAL/CUSTOMER' WHERE type_code = 'owner_type'")


def downgrade() -> None:
    op.execute(
        "DELETE FROM sys_dict_items WHERE type_code = 'call_status' AND item_value NOT IN ('SUCCESS', 'FAILED', 'REJECTED')"
    )
    op.execute("""
INSERT INTO sys_dict_items (type_code, item_value, item_label, sort) VALUES
    ('call_status', 'FAILED', '失败', 2),
    ('call_status', 'REJECTED', '被拒绝', 3)
""")
    op.execute("DELETE FROM sys_dict_items WHERE type_code = 'owner_type' AND item_value = 'CUSTOMER'")
