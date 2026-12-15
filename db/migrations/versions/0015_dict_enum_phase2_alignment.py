"""0015 字典种子对齐二期枚举

Revision ID: 0015

二期费用落地后字典种子滞后，本迁移补齐（仿 0008 的 WHERE NOT EXISTS 防重模式——
唯一索引带 deleted 谓词，普通 ON CONFLICT 无法匹配）：

- rule_metric 补 REQUESTS/TOKENS/COST（原仅 RPM/TPM，路由策略页指标已支持全量）
- window_unit 补 MONTH（ schema CHECK 早已支持）
- 新增 rule_action（REJECT/CIRCUIT_BREAK/ALERT，动作语义已接线生效）
- 新增 cost_status（PRICED/NO_POLICY/NO_USAGE/PENDING_REVIEW，日志成本列枚举）
- 新增 usage_source（UPSTREAM/ESTIMATED，token 来源）
- 新增 price_policy_status（DRAFT/PUBLISHED/DISABLED 状态机）
- 新增 price_day_type（ALL/WORKDAY/WEEKEND 时段网格日类型）
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def _insert_item(type_code: str, value: str, label: str, sort: int) -> None:
    op.execute(
        f"""
INSERT INTO sys_dict_items (type_code, item_value, item_label, sort)
SELECT '{type_code}', '{value}', '{label}', {sort}
WHERE NOT EXISTS (
    SELECT 1 FROM sys_dict_items WHERE type_code = '{type_code}' AND item_value = '{value}' AND deleted IS FALSE
)
"""
    )


def _ensure_type(type_code: str, type_name: str, remark: str) -> None:
    op.execute(
        f"""
INSERT INTO sys_dict_types (type_code, type_name, is_system, remark)
SELECT '{type_code}', '{type_name}', TRUE, '{remark}'
WHERE NOT EXISTS (
    SELECT 1 FROM sys_dict_types WHERE type_code = '{type_code}' AND deleted IS FALSE
)
"""
    )


def upgrade() -> None:
    # ---- 存量类型补值 ----
    for value, label, sort in (
        ("REQUESTS", "窗口请求数", 3),
        ("TOKENS", "窗口 token 数", 4),
        ("COST", "窗口费用（元）", 5),
    ):
        _insert_item("rule_metric", value, label, sort)
    op.execute("UPDATE sys_dict_types SET remark = 'RPM/TPM/REQUESTS/TOKENS/COST' WHERE type_code = 'rule_metric'")

    _insert_item("window_unit", "MONTH", "每月（自然月）", 4)
    op.execute(
        "UPDATE sys_dict_types SET remark = 'MINUTE/HOUR/DAY/MONTH，按 Asia/Shanghai 对齐' WHERE type_code = 'window_unit'"
    )

    # ---- 新增类型 ----
    _ensure_type("rule_action", "限流超限动作", "REJECT 拒绝 / CIRCUIT_BREAK 熔断（仅模型层） / ALERT 告警放行")
    for value, label, sort in (("REJECT", "拒绝", 1), ("CIRCUIT_BREAK", "熔断", 2), ("ALERT", "告警放行", 3)):
        _insert_item("rule_action", value, label, sort)

    _ensure_type(
        "cost_status",
        "成本计价状态",
        "PRICED 已计价 / NO_POLICY 未绑策略 / NO_USAGE 无用量 / PENDING_REVIEW 待核对（估算或中断）",
    )
    for value, label, sort in (
        ("PRICED", "已计价", 1),
        ("NO_POLICY", "未绑策略", 2),
        ("NO_USAGE", "无用量", 3),
        ("PENDING_REVIEW", "待核对", 4),
    ):
        _insert_item("cost_status", value, label, sort)

    _ensure_type("usage_source", "token 用量来源", "UPSTREAM 上游返回 / ESTIMATED 网关估算（tiktoken） / MISSING 缺失")
    for value, label, sort in (("UPSTREAM", "上游返回", 1), ("ESTIMATED", "网关估算", 2), ("MISSING", "缺失", 3)):
        _insert_item("usage_source", value, label, sort)

    _ensure_type("price_policy_status", "价格策略状态", "DRAFT 草稿 / PUBLISHED 已发布 / DISABLED 已停用")
    for value, label, sort in (("DRAFT", "草稿", 1), ("PUBLISHED", "已发布", 2), ("DISABLED", "已停用", 3)):
        _insert_item("price_policy_status", value, label, sort)

    _ensure_type("price_day_type", "价格时段日类型", "ALL 每日 / WORKDAY 工作日（周一至周五） / WEEKEND 周末")
    for value, label, sort in (("ALL", "每日", 1), ("WORKDAY", "工作日", 2), ("WEEKEND", "周末", 3)):
        _insert_item("price_day_type", value, label, sort)


def downgrade() -> None:
    op.execute(
        "DELETE FROM sys_dict_items WHERE type_code = 'rule_metric' AND item_value IN ('REQUESTS', 'TOKENS', 'COST')"
    )
    op.execute("DELETE FROM sys_dict_items WHERE type_code = 'window_unit' AND item_value = 'MONTH'")
    for type_code in ("rule_action", "cost_status", "usage_source", "price_policy_status", "price_day_type"):
        op.execute(f"DELETE FROM sys_dict_items WHERE type_code = '{type_code}'")
        op.execute(f"DELETE FROM sys_dict_types WHERE type_code = '{type_code}'")
