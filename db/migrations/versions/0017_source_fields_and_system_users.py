"""0017 来源字段契约改版 + 使用人自动捕获 + USER 限额全局化

Revision ID: 0017

背景（PRD 对齐）：
- 使用人升级为双字段：X-GW-User（登录账号）+ X-GW-User-Name（姓名），只验空与长度（≤100，对齐 UCS VARCHAR(100)）
- 必传字段契约改为字典多选：source_field 字典（module/user/user_name/trace_id）；system 与 sdk_version 永远必传不进字典
- 模块/使用人统一自动捕获：取消人工登记（is_registered 废除），首见即入表、路由策略直接可选
- USER 层限额全局化：target_key 由 USER:{system}:{login} 改为 USER:{login}——个人 Key 与对接系统上报的同一登录名合并计数

变更：
1. 新表 system_users：日志聚合的 (system_code, login_name) 去重维表，user_name 取最新上报
2. model_call_logs 增加 user_name 列
3. system_modules 废除 is_registered（人工登记取消）；v_system_list 视图去掉登记计数、补使用人计数
4. 字典：新增 source_field 类型与四项；owner_type 补 CUSTOMER（客户 Key 预留）
5. 存量 USER 层规则/关停 target_key 迁移为全局形态（冲突行跳过保留原样，dev 阶段可接受）
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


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


def upgrade() -> None:
    # ---- 1. system_users：使用人去重维表 ----
    op.execute("CREATE SEQUENCE IF NOT EXISTS system_users_id_seq")
    op.execute(
        """
CREATE TABLE IF NOT EXISTS system_users (
    id             CHAR(12)    PRIMARY KEY DEFAULT ('SU' || lpad(nextval('system_users_id_seq')::text, 10, '0')),
    system_code    VARCHAR(32) NOT NULL,
    login_name     VARCHAR(100) NOT NULL,
    user_name      VARCHAR(100),
    first_seen_at  TIMESTAMPTZ NOT NULL,
    last_seen_at   TIMESTAMPTZ NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
)
"""
    )
    op.execute("ALTER SEQUENCE system_users_id_seq OWNED BY system_users.id")
    op.execute(
        """
CREATE UNIQUE INDEX IF NOT EXISTS uk_system_users_pair ON system_users (system_code, login_name)
"""
    )
    op.execute("CREATE INDEX IF NOT EXISTS idx_system_users_login ON system_users (login_name)")
    op.execute(
        """
COMMENT ON TABLE system_users IS '系统使用人统计：日志管道自动聚合 upsert（去重维表），供路由策略下拉；无需人工登记';
COMMENT ON COLUMN system_users.system_code IS '上报来源系统编码';
COMMENT ON COLUMN system_users.login_name IS '使用人登录账号（X-GW-User）：身份键，限流人员维度按它计数';
COMMENT ON COLUMN system_users.user_name IS '使用人姓名（X-GW-User-Name）：展示用，取最新上报值';
COMMENT ON COLUMN system_users.id IS '主键：SU 前缀 + 10 位序列号';
COMMENT ON COLUMN system_users.first_seen_at IS '首次上报时间（7 天内界面标记「新发现」）';
COMMENT ON COLUMN system_users.last_seen_at IS '最近上报时间';
COMMENT ON COLUMN system_users.created_at IS '入表时间'
"""
    )

    # ---- 2. 调用日志补 user_name ----
    op.execute("ALTER TABLE model_call_logs ADD COLUMN IF NOT EXISTS user_name VARCHAR(100)")
    op.execute("COMMENT ON COLUMN model_call_logs.user_name IS '使用人姓名（X-GW-User-Name 原样留痕）'")

    # user_name 列注释显式同步到既有分区（父表注释不回溯既有分区）
    op.execute(
        """
DO $$
DECLARE
    part text;
BEGIN
    FOR part IN
        SELECT inhrelid::regclass::text FROM pg_inherits WHERE inhparent = 'model_call_logs'::regclass
    LOOP
        EXECUTE format(
            'COMMENT ON COLUMN %I.user_name IS %L',
            part,
            '使用人姓名（X-GW-User-Name 原样留痕）'
        );
    END LOOP;
END $$
"""
    )

    # ---- 3. 模块去人工登记 + 视图重建 ----
    op.execute("DROP VIEW IF EXISTS v_system_list")
    op.execute("ALTER TABLE system_modules DROP COLUMN IF EXISTS is_registered")
    op.execute(
        """
COMMENT ON TABLE system_modules IS '系统模块统计：日志管道自动聚合 upsert（去重维表），供路由策略下拉；无需人工登记';
COMMENT ON COLUMN system_modules.first_seen_at IS '首次上报时间（7 天内界面标记「新发现」）'
"""
    )
    op.execute(
        """
CREATE VIEW v_system_list AS
SELECT
    s.id, s.system_code, s.name, s.access_mode, s.min_sdk_version, s.required_fields,
    s.status, s.remark, s.version, s.created_at, s.updated_at,
    st.name AS owner_name,
    (SELECT count(*) FROM system_modules sm WHERE sm.system_code = s.system_code) AS module_count,
    (SELECT count(*) FROM system_users su WHERE su.system_code = s.system_code) AS user_count,
    (SELECT count(*) FROM api_keys k WHERE k.bound_system_id = s.id AND k.deleted IS FALSE) AS key_count
FROM integrated_systems s
LEFT JOIN staff st ON st.id = s.owner_staff_id
WHERE s.deleted IS FALSE
"""
    )
    op.execute("COMMENT ON VIEW v_system_list IS '系统列表视图：附负责人姓名、模块数、使用人数、Key 数'")

    # ---- 4. 字典：source_field + owner_type 补 CUSTOMER ----
    _ensure_type(
        "source_field",
        "来源必传字段",
        "系统契约多选项：module/user/user_name/trace_id；system 与 sdk_version 永远必传不进字典",
    )
    for value, label, sort in (
        ("module", "模块", 1),
        ("user", "使用人登录账号", 2),
        ("user_name", "使用人姓名", 3),
        ("trace_id", "链路追踪 ID", 4),
    ):
        _insert_item("source_field", value, label, sort)
    _insert_item("owner_type", "CUSTOMER", "客户", 3)
    op.execute("UPDATE sys_dict_types SET remark = 'SYSTEM/PERSONAL/CUSTOMER' WHERE type_code = 'owner_type'")

    # ---- 4.5 注释合规（db_comments 契约测试硬要求） ----
    op.execute("COMMENT ON SEQUENCE system_users_id_seq IS 'system_users 主键发号（SU 前缀）'")
    for stmt in (
        "COMMENT ON COLUMN v_system_list.id IS '系统主键'",
        "COMMENT ON COLUMN v_system_list.system_code IS '系统编码'",
        "COMMENT ON COLUMN v_system_list.name IS '系统名称'",
        "COMMENT ON COLUMN v_system_list.access_mode IS '接入方式'",
        "COMMENT ON COLUMN v_system_list.min_sdk_version IS '最低 SDK 版本（空不校验）'",
        "COMMENT ON COLUMN v_system_list.required_fields IS '必传字段契约（字典 source_field 多选）'",
        "COMMENT ON COLUMN v_system_list.status IS '状态：ACTIVE/DISABLED'",
        "COMMENT ON COLUMN v_system_list.remark IS '备注'",
        "COMMENT ON COLUMN v_system_list.version IS '乐观锁版本号'",
        "COMMENT ON COLUMN v_system_list.created_at IS '创建时间'",
        "COMMENT ON COLUMN v_system_list.updated_at IS '更新时间'",
        "COMMENT ON COLUMN v_system_list.owner_name IS '负责人姓名'",
        "COMMENT ON COLUMN v_system_list.module_count IS '已捕获模块数（日志自动聚合）'",
        "COMMENT ON COLUMN v_system_list.user_count IS '已捕获使用人数（日志自动聚合）'",
        "COMMENT ON COLUMN v_system_list.key_count IS '绑定 Key 数'",
    ):
        op.execute(stmt)

    # ---- 5. 存量 USER 层规则/关停迁移为全局形态 ----
    # USER:{system}:{login} -> USER:{login}；冲突行（同 login 已在多系统出现）跳过半自动，dev 阶段可接受
    op.execute(
        """
UPDATE routing_rules r
SET target_key = 'USER:' || split_part(r.target_key, ':', 3),
    target = jsonb_build_object('user', split_part(r.target_key, ':', 3))
WHERE r.layer = 'USER'
  AND r.target_key LIKE 'USER:%:%'
  AND split_part(r.target_key, ':', 3) <> ''
  AND NOT EXISTS (
      SELECT 1 FROM routing_rules x
      WHERE x.deleted IS FALSE
        AND x.target_key = 'USER:' || split_part(r.target_key, ':', 3)
        AND x.metric = r.metric AND x.window_unit = r.window_unit
  )
"""
    )
    op.execute(
        """
UPDATE routing_kills k
SET target_key = 'USER:' || split_part(k.target_key, ':', 3),
    target = jsonb_build_object('user', split_part(k.target_key, ':', 3))
WHERE k.layer = 'USER'
  AND k.target_key LIKE 'USER:%:%'
  AND split_part(k.target_key, ':', 3) <> ''
"""
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS v_system_list")
    op.execute("ALTER TABLE system_modules ADD COLUMN IF NOT EXISTS is_registered BOOLEAN NOT NULL DEFAULT TRUE")
    op.execute("DROP TABLE IF EXISTS system_users")
    op.execute("DROP SEQUENCE IF EXISTS system_users_id_seq")
    op.execute("ALTER TABLE model_call_logs DROP COLUMN IF EXISTS user_name")
