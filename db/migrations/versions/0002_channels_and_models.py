"""0002 渠道域 + 模型域（channels / channel_models / model_aliases / model_upstream_routes / model_alias_revisions）

Revision ID: 0002
"""

from alembic import op

revision = "0002"
down_revision = "0001"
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
-- ============ channels ============
CREATE SEQUENCE channels_id_seq;
CREATE TABLE channels (
    id                  CHAR(12)    PRIMARY KEY DEFAULT ('CH' || lpad(nextval('channels_id_seq')::text, 10, '0')),
    name                VARCHAR(64) NOT NULL,
    protocol            VARCHAR(32) NOT NULL,
    base_url            VARCHAR(512) NOT NULL,
    secret_ciphertext   BYTEA       NOT NULL,
    secret_key_version  SMALLINT    NOT NULL DEFAULT 1,
    secret_fingerprint  VARCHAR(32) NOT NULL,
    admin_status        VARCHAR(16) NOT NULL DEFAULT 'PENDING_VERIFY',
    ever_activated      BOOLEAN     NOT NULL DEFAULT FALSE,
    billing_mode        VARCHAR(16),
    timeout_config      JSONB,
    extra_headers       JSONB,
    last_test_at        TIMESTAMPTZ,
    last_test_ok        BOOLEAN,
    last_test_error     VARCHAR(2000),
    balance_snapshot    NUMERIC(20,6),
    balance_synced_at   TIMESTAMPTZ,
    version             INTEGER     NOT NULL DEFAULT 0,
    remark              VARCHAR(500),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id       CHAR(12),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id       CHAR(12),
    deleted             BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at          TIMESTAMPTZ,
    deleted_by_id       CHAR(12),
    CONSTRAINT ck_channels_protocol CHECK (protocol IN ('OPENAI_COMPATIBLE', 'AZURE_OPENAI', 'ANTHROPIC', 'GEMINI', 'BEDROCK')),
    CONSTRAINT ck_channels_admin_status CHECK (admin_status IN ('PENDING_VERIFY', 'ACTIVE', 'DISABLED')),
    CONSTRAINT ck_channels_billing_mode CHECK (billing_mode IS NULL OR billing_mode IN ('PREPAID', 'MONTHLY', 'PAYG'))
);
ALTER SEQUENCE channels_id_seq OWNED BY channels.id;
CREATE UNIQUE INDEX uk_channels_name ON channels (name) WHERE deleted IS FALSE;
CREATE TRIGGER trg_channels_updated BEFORE UPDATE ON channels FOR EACH ROW EXECUTE FUNCTION set_last_update();
CREATE TRIGGER trg_channels_notify AFTER INSERT OR UPDATE ON channels FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  channels IS '上游渠道：一个端点 + 一个凭据；测连通过才可启用';
COMMENT ON COLUMN channels.protocol IS '协议：OPENAI_COMPATIBLE / AZURE_OPENAI / ANTHROPIC / GEMINI / BEDROCK；创建后不可改';
COMMENT ON COLUMN channels.base_url IS '上游端点；仅 https（内网白名单除外）';
COMMENT ON COLUMN channels.secret_ciphertext IS '凭据密文 AES-256-GCM（nonce‖密文‖tag）';
COMMENT ON COLUMN channels.secret_key_version IS '加密主密钥版本（轮换用）';
COMMENT ON COLUMN channels.secret_fingerprint IS '凭据指纹（展示核对用）';
COMMENT ON COLUMN channels.admin_status IS '管理状态：PENDING_VERIFY 待验证 / ACTIVE 启用 / DISABLED 已停用';
COMMENT ON COLUMN channels.ever_activated IS '启用过后不可回待验证、不可删除';
COMMENT ON COLUMN channels.billing_mode IS '计费模式：PREPAID 预付 / MONTHLY 包月 / PAYG 按量';
COMMENT ON COLUMN channels.timeout_config IS '超时覆盖 {"connect_ms","first_token_ms","idle_ms"}，空用网关默认';
COMMENT ON COLUMN channels.extra_headers IS '上游附加请求头（不得含密钥）';
COMMENT ON COLUMN channels.last_test_error IS '最近测连错误（脱敏截断）';
COMMENT ON COLUMN channels.balance_snapshot IS '剩余额度快照（后台任务同步，预留）';

-- ============ channel_models ============
CREATE SEQUENCE channel_models_id_seq;
CREATE TABLE channel_models (
    id              CHAR(12)     PRIMARY KEY DEFAULT ('CM' || lpad(nextval('channel_models_id_seq')::text, 10, '0')),
    channel_id      CHAR(12)     NOT NULL,
    upstream_model  VARCHAR(128) NOT NULL,
    modality        VARCHAR(16)  NOT NULL,
    capabilities    JSONB        NOT NULL DEFAULT '{}',
    context_window  INTEGER,
    is_enabled      BOOLEAN      NOT NULL DEFAULT TRUE,
    version         INTEGER      NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    created_by_id   CHAR(12),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_by_id   CHAR(12),
    deleted         BOOLEAN      NOT NULL DEFAULT FALSE,
    deleted_at      TIMESTAMPTZ,
    deleted_by_id   CHAR(12),
    CONSTRAINT ck_channel_models_modality CHECK (modality IN ('CHAT', 'EMBEDDING', 'AUDIO'))
);
ALTER SEQUENCE channel_models_id_seq OWNED BY channel_models.id;
CREATE UNIQUE INDEX uk_channel_models_upstream ON channel_models (channel_id, upstream_model) WHERE deleted IS FALSE;
CREATE INDEX idx_channel_models_channel ON channel_models (channel_id);
CREATE TRIGGER trg_channel_models_updated BEFORE UPDATE ON channel_models FOR EACH ROW EXECUTE FUNCTION set_last_update();
CREATE TRIGGER trg_channel_models_notify AFTER INSERT OR UPDATE ON channel_models FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  channel_models IS '渠道下的上游模型清单；运行状态（健康/熔断）在 Redis 不落表';
COMMENT ON COLUMN channel_models.channel_id IS '逻辑指向 channels.id';
COMMENT ON COLUMN channel_models.upstream_model IS '上游模型 / 部署名';
COMMENT ON COLUMN channel_models.modality IS '类型：CHAT / EMBEDDING / AUDIO';
COMMENT ON COLUMN channel_models.capabilities IS '能力集 {"stream","tools","json_schema","vision"}';

-- ============ model_aliases ============
CREATE SEQUENCE model_aliases_id_seq;
CREATE TABLE model_aliases (
    id                    CHAR(12)     PRIMARY KEY DEFAULT ('MA' || lpad(nextval('model_aliases_id_seq')::text, 10, '0')),
    alias                 VARCHAR(64)  NOT NULL,
    display_name          VARCHAR(128),
    modality              VARCHAR(16)  NOT NULL,
    required_capabilities JSONB        NOT NULL DEFAULT '{}',
    status                VARCHAR(16)  NOT NULL DEFAULT 'DRAFT',
    current_revision_id   CHAR(12),
    published_at          TIMESTAMPTZ,
    price_policy_id       CHAR(12),
    version               INTEGER      NOT NULL DEFAULT 0,
    remark                VARCHAR(500),
    created_at            TIMESTAMPTZ  NOT NULL DEFAULT now(),
    created_by_id         CHAR(12),
    updated_at            TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_by_id         CHAR(12),
    deleted               BOOLEAN      NOT NULL DEFAULT FALSE,
    deleted_at            TIMESTAMPTZ,
    deleted_by_id         CHAR(12),
    CONSTRAINT ck_model_aliases_modality CHECK (modality IN ('CHAT', 'EMBEDDING', 'AUDIO')),
    CONSTRAINT ck_model_aliases_status CHECK (status IN ('DRAFT', 'PUBLISHED', 'DISABLED')),
    CONSTRAINT ck_model_aliases_alias CHECK (alias ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$')
);
ALTER SEQUENCE model_aliases_id_seq OWNED BY model_aliases.id;
CREATE UNIQUE INDEX uk_model_aliases_alias ON model_aliases (alias) WHERE deleted IS FALSE;
CREATE TRIGGER trg_model_aliases_updated BEFORE UPDATE ON model_aliases FOR EACH ROW EXECUTE FUNCTION set_last_update();
CREATE TRIGGER trg_model_aliases_notify AFTER INSERT OR UPDATE ON model_aliases FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  model_aliases IS '模型别名：对外模型名；运行时以 current_revision_id 指向的修订为准';
COMMENT ON COLUMN model_aliases.alias IS '对外模型名；发布后不可改';
COMMENT ON COLUMN model_aliases.status IS '状态：DRAFT 草稿 / PUBLISHED 已发布 / DISABLED 已停用';
COMMENT ON COLUMN model_aliases.current_revision_id IS '逻辑指向 model_alias_revisions.id';
COMMENT ON COLUMN model_aliases.price_policy_id IS '二期价格策略，一期为空';

-- ============ model_upstream_routes ============
CREATE SEQUENCE model_upstream_routes_id_seq;
CREATE TABLE model_upstream_routes (
    id               CHAR(12)    PRIMARY KEY DEFAULT ('MR' || lpad(nextval('model_upstream_routes_id_seq')::text, 10, '0')),
    alias_id         CHAR(12)    NOT NULL,
    channel_model_id CHAR(12)    NOT NULL,
    priority         SMALLINT    NOT NULL DEFAULT 0,
    weight           SMALLINT    NOT NULL DEFAULT 100,
    is_enabled       BOOLEAN     NOT NULL DEFAULT TRUE,
    version          INTEGER     NOT NULL DEFAULT 0,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id    CHAR(12),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id    CHAR(12),
    deleted          BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at       TIMESTAMPTZ,
    deleted_by_id    CHAR(12),
    CONSTRAINT ck_model_upstream_routes_weight CHECK (weight BETWEEN 1 AND 1000)
);
ALTER SEQUENCE model_upstream_routes_id_seq OWNED BY model_upstream_routes.id;
CREATE INDEX idx_model_upstream_routes_alias ON model_upstream_routes (alias_id);
CREATE INDEX idx_model_upstream_routes_channel_model ON model_upstream_routes (channel_model_id);
CREATE TRIGGER trg_model_upstream_routes_updated BEFORE UPDATE ON model_upstream_routes FOR EACH ROW EXECUTE FUNCTION set_last_update();

COMMENT ON TABLE  model_upstream_routes IS '别名候选线路（编辑态）；发布后快照进修订，编辑态不再参与运行';
COMMENT ON COLUMN model_upstream_routes.alias_id IS '逻辑指向 model_aliases.id';
COMMENT ON COLUMN model_upstream_routes.channel_model_id IS '逻辑指向 channel_models.id';
COMMENT ON COLUMN model_upstream_routes.priority IS '优先级，小者优先';
COMMENT ON COLUMN model_upstream_routes.weight IS '同优先级内权重 1-1000';

-- ============ model_alias_revisions ============
CREATE SEQUENCE model_alias_revisions_id_seq;
CREATE TABLE model_alias_revisions (
    id                  CHAR(12)    PRIMARY KEY DEFAULT ('MV' || lpad(nextval('model_alias_revisions_id_seq')::text, 10, '0')),
    alias_id            CHAR(12)    NOT NULL,
    revision_no         INTEGER     NOT NULL,
    candidates          JSONB       NOT NULL,
    source_revision_id  CHAR(12),
    published_by_id     CHAR(12),
    published_at        TIMESTAMPTZ NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER SEQUENCE model_alias_revisions_id_seq OWNED BY model_alias_revisions.id;
CREATE UNIQUE INDEX uk_model_alias_revisions_no ON model_alias_revisions (alias_id, revision_no);
CREATE INDEX idx_model_alias_revisions_alias ON model_alias_revisions (alias_id);
CREATE TRIGGER trg_model_alias_revisions_notify AFTER INSERT OR UPDATE ON model_alias_revisions FOR EACH ROW EXECUTE FUNCTION notify_config_changed();

COMMENT ON TABLE  model_alias_revisions IS '别名发布修订（不可变）；回滚 = 以历史 candidates 生成新修订';
COMMENT ON COLUMN model_alias_revisions.candidates IS '发布时候选快照 [{"channel_model_id","channel_id","upstream_model","priority","weight"}]';
COMMENT ON COLUMN model_alias_revisions.source_revision_id IS '回滚来源修订';
COMMENT ON COLUMN model_alias_revisions.revision_no IS '别名内递增';
""")


def downgrade() -> None:
    exec_ddl("""
DROP TABLE IF EXISTS model_alias_revisions;
DROP TABLE IF EXISTS model_upstream_routes;
DROP TABLE IF EXISTS model_aliases;
DROP TABLE IF EXISTS channel_models;
DROP TABLE IF EXISTS channels;
""")
