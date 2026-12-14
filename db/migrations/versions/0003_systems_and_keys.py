"""0003 系统对接 + API Key（integrated_systems / system_modules / api_keys）

Revision ID: 0003
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def exec_ddl(sql: str) -> None:
    """执行原生 DDL：走驱动直传，不做 SQLAlchemy 绑定参数解析。

    必须用本函数而不是 exec_ddl()：DDL 里 JSONB 默认值含 `":true"` 这类
    冒号序列会被 SQLAlchemy 误认成绑定参数。
    """

    op.get_bind().exec_driver_sql(sql)


def upgrade() -> None:
    exec_ddl("""
-- ============ integrated_systems ============
CREATE SEQUENCE integrated_systems_id_seq;
CREATE TABLE integrated_systems (
    id               CHAR(12)    PRIMARY KEY DEFAULT ('IS' || lpad(nextval('integrated_systems_id_seq')::text, 10, '0')),
    system_code      VARCHAR(32) NOT NULL,
    name             VARCHAR(64) NOT NULL,
    owner_staff_id   CHAR(12),
    access_mode      VARCHAR(16) NOT NULL,
    min_sdk_version  VARCHAR(32),
    required_fields  JSONB       NOT NULL DEFAULT '{"module": true, "user": true}',
    status           VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    version          INTEGER     NOT NULL DEFAULT 0,
    remark           VARCHAR(500),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id    CHAR(12),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id    CHAR(12),
    deleted          BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at       TIMESTAMPTZ,
    deleted_by_id    CHAR(12),
    CONSTRAINT ck_integrated_systems_code CHECK (system_code ~ '^[a-z][a-z0-9_]{1,31}$'),
    CONSTRAINT ck_integrated_systems_access_mode CHECK (access_mode IN ('SDK_PYTHON', 'SDK_JAVA', 'HTTP')),
    CONSTRAINT ck_integrated_systems_status CHECK (status IN ('ACTIVE', 'DISABLED'))
);
ALTER SEQUENCE integrated_systems_id_seq OWNED BY integrated_systems.id;
CREATE UNIQUE INDEX uk_integrated_systems_code ON integrated_systems (system_code) WHERE deleted IS FALSE;
CREATE TRIGGER trg_integrated_systems_updated BEFORE UPDATE ON integrated_systems FOR EACH ROW EXECUTE FUNCTION set_last_update();
CREATE TRIGGER trg_integrated_systems_notify AFTER INSERT OR UPDATE ON integrated_systems FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  integrated_systems IS '接入系统登记：Key 绑定、来源字段契约、SDK 最低版本';
COMMENT ON COLUMN integrated_systems.system_code IS '系统编码，小写字母数字下划线；创建后不可改';
COMMENT ON COLUMN integrated_systems.owner_staff_id IS '系统负责人，逻辑指向 staff.id';
COMMENT ON COLUMN integrated_systems.access_mode IS '接入方式：SDK_PYTHON / SDK_JAVA / HTTP';
COMMENT ON COLUMN integrated_systems.min_sdk_version IS 'SDK 最低版本（语义化），低于返回 426';
COMMENT ON COLUMN integrated_systems.required_fields IS '来源字段契约 {"module":true,"user":true}';

-- ============ system_modules ============
CREATE SEQUENCE system_modules_id_seq;
CREATE TABLE system_modules (
    id             CHAR(12)    PRIMARY KEY DEFAULT ('SM' || lpad(nextval('system_modules_id_seq')::text, 10, '0')),
    system_code    VARCHAR(32) NOT NULL,
    module         VARCHAR(64) NOT NULL,
    first_seen_at  TIMESTAMPTZ NOT NULL,
    last_seen_at   TIMESTAMPTZ NOT NULL,
    is_registered  BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER SEQUENCE system_modules_id_seq OWNED BY system_modules.id;
CREATE UNIQUE INDEX uk_system_modules_pair ON system_modules (system_code, module);

COMMENT ON TABLE  system_modules IS '系统模块统计：worker 从调用日志聚合 upsert，供下拉与未登记标记';
COMMENT ON COLUMN system_modules.is_registered IS '是否已登记（人工确认）；未登记模块界面标记';

-- ============ api_keys ============
CREATE SEQUENCE api_keys_id_seq;
CREATE TABLE api_keys (
    id              CHAR(12)    PRIMARY KEY DEFAULT ('AK' || lpad(nextval('api_keys_id_seq')::text, 10, '0')),
    name            VARCHAR(64) NOT NULL,
    key_type        VARCHAR(16) NOT NULL,
    owner_type      VARCHAR(16) NOT NULL DEFAULT 'SYSTEM',
    bound_system_id CHAR(12),
    bound_staff_id  CHAR(12),
    key_prefix      VARCHAR(16) NOT NULL,
    key_hash        CHAR(64)    NOT NULL,
    status          VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    expires_at      TIMESTAMPTZ,
    rpm_override    INTEGER,
    tpm_override    INTEGER,
    last_used_at    TIMESTAMPTZ,
    version         INTEGER     NOT NULL DEFAULT 0,
    remark          VARCHAR(500),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id   CHAR(12),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id   CHAR(12),
    deleted         BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at      TIMESTAMPTZ,
    deleted_by_id   CHAR(12),
    CONSTRAINT ck_api_keys_key_type CHECK (key_type IN ('MODEL', 'INTERNAL_SERVICE')),
    CONSTRAINT ck_api_keys_owner_type CHECK (owner_type IN ('SYSTEM', 'PERSONAL', 'CUSTOMER')),
    CONSTRAINT ck_api_keys_status CHECK (status IN ('ACTIVE', 'DISABLED'))
);
ALTER SEQUENCE api_keys_id_seq OWNED BY api_keys.id;
-- key_hash 全表唯一（含已删除行）：哈希撞了说明明文撞了
CREATE UNIQUE INDEX uk_api_keys_hash ON api_keys (key_hash);
CREATE INDEX idx_api_keys_bound_system ON api_keys (bound_system_id);
CREATE TRIGGER trg_api_keys_updated BEFORE UPDATE ON api_keys FOR EACH ROW EXECUTE FUNCTION set_last_update();
CREATE TRIGGER trg_api_keys_notify AFTER INSERT OR UPDATE ON api_keys FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  api_keys IS 'API Key：只存 HMAC 哈希与前缀，明文只在创建时返回一次';
COMMENT ON COLUMN api_keys.key_type IS '类型：MODEL 模型转发 / INTERNAL_SERVICE 内部服务（二期 MCP）';
COMMENT ON COLUMN api_keys.owner_type IS '归属：SYSTEM 系统 / PERSONAL 个人 / CUSTOMER 客户';
COMMENT ON COLUMN api_keys.bound_system_id IS '绑定系统，逻辑指向 integrated_systems.id，可空';
COMMENT ON COLUMN api_keys.bound_staff_id IS '个人 Key 所属人，逻辑指向 staff.id';
COMMENT ON COLUMN api_keys.key_prefix IS '明文前 12 位（展示与日志）';
COMMENT ON COLUMN api_keys.key_hash IS 'HMAC-SHA256(pepper, 明文) hex';
COMMENT ON COLUMN api_keys.rpm_override IS '覆盖网关默认 RPM，空继承';
COMMENT ON COLUMN api_keys.tpm_override IS '覆盖网关默认 TPM，空继承';
COMMENT ON COLUMN api_keys.last_used_at IS '最近调用时间（日志写入器批量回写）';
""")


def downgrade() -> None:
    exec_ddl("""
DROP TABLE IF EXISTS api_keys;
DROP TABLE IF EXISTS system_modules;
DROP TABLE IF EXISTS integrated_systems;
""")
