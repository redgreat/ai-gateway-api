"""0001 公共函数 + 身份域（staff / identity_bindings）

Revision ID: 0001
"""

from alembic import op

revision = "0001"
down_revision = None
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
-- ============ 通用函数 ============
CREATE OR REPLACE FUNCTION set_last_update() RETURNS trigger AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END $$ LANGUAGE plpgsql;

COMMENT ON FUNCTION set_last_update() IS 'BEFORE UPDATE 触发器：维护 updated_at，应用不得手写该列';

CREATE OR REPLACE FUNCTION notify_config_changed() RETURNS trigger AS $$
BEGIN
    PERFORM pg_notify('config_changed', TG_TABLE_NAME || ':' || NEW.id);
    RETURN NULL;
END $$ LANGUAGE plpgsql;

COMMENT ON FUNCTION notify_config_changed() IS 'AFTER INSERT/UPDATE 触发器：配置变更通知（快照监听 config_changed）';

-- ============ staff ============
CREATE SEQUENCE staff_id_seq;
CREATE TABLE staff (
    id              CHAR(12)    PRIMARY KEY DEFAULT ('ST' || lpad(nextval('staff_id_seq')::text, 10, '0')),
    zr_employee_no  VARCHAR(10) NOT NULL,
    name            VARCHAR(64) NOT NULL,
    status          VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    last_login_at   TIMESTAMPTZ,
    version         INTEGER     NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id   CHAR(12),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id   CHAR(12),
    deleted         BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at      TIMESTAMPTZ,
    deleted_by_id   CHAR(12),
    CONSTRAINT ck_staff_status CHECK (status IN ('ACTIVE', 'DISABLED')),
    CONSTRAINT ck_staff_zr_employee_no CHECK (zr_employee_no ~ '^ZR[0-9]{8}$')
);
ALTER SEQUENCE staff_id_seq OWNED BY staff.id;
CREATE UNIQUE INDEX uk_staff_zr_employee_no ON staff (zr_employee_no) WHERE deleted IS FALSE;
CREATE TRIGGER trg_staff_updated BEFORE UPDATE ON staff FOR EACH ROW EXECUTE FUNCTION set_last_update();

COMMENT ON TABLE  staff IS '本系统人员：口令在 UCS，本地仅存映射与状态';
COMMENT ON COLUMN staff.zr_employee_no IS '工号（= UCS login_name），ZR + 8 位数字';
COMMENT ON COLUMN staff.status IS '状态：ACTIVE 在职 / DISABLED 停用';
COMMENT ON COLUMN staff.last_login_at IS '最近一次登录管理台时间';

-- ============ identity_bindings ============
CREATE SEQUENCE identity_bindings_id_seq;
CREATE TABLE identity_bindings (
    id              CHAR(12)    PRIMARY KEY DEFAULT ('XB' || lpad(nextval('identity_bindings_id_seq')::text, 10, '0')),
    staff_id        CHAR(12)    NOT NULL,
    provider        VARCHAR(16) NOT NULL,
    external_id     VARCHAR(64) NOT NULL,
    external_login  VARCHAR(64),
    last_synced_at  TIMESTAMPTZ,
    version         INTEGER     NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id   CHAR(12),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id   CHAR(12),
    deleted         BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at      TIMESTAMPTZ,
    deleted_by_id   CHAR(12),
    CONSTRAINT ck_identity_bindings_provider CHECK (provider IN ('UCS'))
);
ALTER SEQUENCE identity_bindings_id_seq OWNED BY identity_bindings.id;
CREATE UNIQUE INDEX uk_identity_bindings_external ON identity_bindings (provider, external_id) WHERE deleted IS FALSE;
CREATE INDEX idx_identity_bindings_staff ON identity_bindings (staff_id);
CREATE TRIGGER trg_identity_bindings_updated BEFORE UPDATE ON identity_bindings FOR EACH ROW EXECUTE FUNCTION set_last_update();

COMMENT ON TABLE  identity_bindings IS '外部身份绑定：staff 与 UCS 用户的映射';
COMMENT ON COLUMN identity_bindings.staff_id IS '逻辑指向 staff.id';
COMMENT ON COLUMN identity_bindings.provider IS '身份来源：UCS';
COMMENT ON COLUMN identity_bindings.external_id IS 'UCS 用户 id';
COMMENT ON COLUMN identity_bindings.external_login IS 'UCS 登录名快照（展示用）';
COMMENT ON COLUMN identity_bindings.last_synced_at IS '最近一次与 UCS 同步时间';
""")


def downgrade() -> None:
    exec_ddl(
        "DROP TABLE IF EXISTS identity_bindings; DROP TABLE IF EXISTS staff; DROP FUNCTION IF EXISTS notify_config_changed; DROP FUNCTION IF EXISTS set_last_update;"
    )
