"""0006 全量备注 + 字典表 + 系统设置 + 列表视图（DBFirst 可编程对象）

Revision ID: 0006
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _split_statements(sql: str) -> list[str]:
    """按分号拆语句，跳过 $$ 美元引用块内的分号。

    psycopg 扩展协议下，含 PL/pgSQL 变量替换的多语句一次性执行会报
    syntax error at or near $1——必须逐条执行（0006 实测验证）。
    """
    stmts: list[str] = []
    buf: list[str] = []
    in_dollar = False
    i = 0
    while i < len(sql):
        if sql[i : i + 2] == "$$":
            in_dollar = not in_dollar
            buf.append("$$")
            i += 2
            continue
        if sql[i] == ";" and not in_dollar:
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(sql[i])
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def exec_ddl(sql: str) -> None:
    bind = op.get_bind()
    for stmt in _split_statements(sql):
        bind.exec_driver_sql(stmt)


def upgrade() -> None:
    exec_ddl("""
-- ============================================================
-- 第一部分：公共审计列备注——由 Python 侧静态生成（upgrade 尾部统一执行）
-- 不用 PL/pgSQL 动态 EXECUTE：psycopg 扩展协议下 DO+FOREACH+format 报 $1 语法错误（实测）
-- ============================================================
SELECT 1;

-- ============================================================
-- 第二部分：业务列备注补齐（枚举值必须列全）
-- ============================================================
-- staff / identity_bindings
COMMENT ON COLUMN staff.name IS '姓名（UCS 同步快照）';
COMMENT ON COLUMN identity_bindings.version IS '乐观锁版本号';

-- channels
COMMENT ON COLUMN channels.name IS '渠道名称（租户内唯一）';
COMMENT ON COLUMN channels.secret_fingerprint IS '凭据指纹 sha256 前 8 位（排障对照用，不泄密）';
COMMENT ON COLUMN channels.admin_status IS '管理状态：PENDING_VERIFY 待验证 / ACTIVE 启用 / DISABLED 停用';
COMMENT ON COLUMN channels.ever_activated IS '是否启用过：首次启用后恒 true（状态机用）';
COMMENT ON COLUMN channels.billing_mode IS '计费模式：PREPAID 预付费 / MONTHLY 月结 / PAYG 按量';
COMMENT ON COLUMN channels.timeout_config IS '超时配置 JSON：{connect_ms, first_token_ms, idle_ms}';
COMMENT ON COLUMN channels.extra_headers IS '自定义请求头 JSON（转发时附加）';
COMMENT ON COLUMN channels.last_test_at IS '最近一次测连时间';
COMMENT ON COLUMN channels.last_test_ok IS '最近一次测连结果';
COMMENT ON COLUMN channels.last_test_error IS '最近一次测连失败原因（截断 2000 字符）';
COMMENT ON COLUMN channels.balance_snapshot IS '余额快照（上游支持查询时；二期）';
COMMENT ON COLUMN channels.balance_synced_at IS '余额快照同步时间';

-- channel_models
COMMENT ON COLUMN channel_models.upstream_model IS '上游真实模型名（如 qwen-max）';
COMMENT ON COLUMN channel_models.modality IS '模态：CHAT 对话 / EMBEDDING 向量 / AUDIO 语音';
COMMENT ON COLUMN channel_models.capabilities IS '能力声明 JSON：{stream, vision, function_call, json_mode}';
COMMENT ON COLUMN channel_models.context_window IS '上下文窗口 token 数';
COMMENT ON COLUMN channel_models.is_enabled IS '是否参与选路（停用不删行）';

-- model_aliases
COMMENT ON COLUMN model_aliases.alias IS '业务调用别名（小写字母数字中划线；发布后对业务不变）';
COMMENT ON COLUMN model_aliases.display_name IS '展示名';
COMMENT ON COLUMN model_aliases.modality IS '模态：CHAT 对话 / EMBEDDING 向量 / AUDIO 语音';
COMMENT ON COLUMN model_aliases.required_capabilities IS '别名要求的能力 JSON：候选线路必须满足';
COMMENT ON COLUMN model_aliases.status IS '状态机：DRAFT 草稿 / PUBLISHED 已发布 / DISABLED 已停用';
COMMENT ON COLUMN model_aliases.current_revision_id IS '当前生效修订（model_alias_revisions.id）';
COMMENT ON COLUMN model_aliases.published_at IS '首次发布时间';
COMMENT ON COLUMN model_aliases.price_policy_id IS '价格策略（二期）';

-- model_upstream_routes
COMMENT ON COLUMN model_upstream_routes.alias_id IS '逻辑指向 model_aliases.id';
COMMENT ON COLUMN model_upstream_routes.channel_model_id IS '逻辑指向 channel_models.id';
COMMENT ON COLUMN model_upstream_routes.priority IS '优先级：小者优先；同优先级按 weight 加权';
COMMENT ON COLUMN model_upstream_routes.weight IS '同优先级内流量权重（1-100）';
COMMENT ON COLUMN model_upstream_routes.is_enabled IS '是否参与选路';

-- model_alias_revisions
COMMENT ON COLUMN model_alias_revisions.revision_no IS '修订号（别名内单调递增）';
COMMENT ON COLUMN model_alias_revisions.candidates IS '发布时线路快照 JSON（回滚依据）';
COMMENT ON COLUMN model_alias_revisions.source_revision_id IS '回滚来源修订（本次为回滚产生时记录）';
COMMENT ON COLUMN model_alias_revisions.published_by_id IS '发布人（staff.id）';
COMMENT ON COLUMN model_alias_revisions.published_at IS '发布时间';

-- integrated_systems
COMMENT ON COLUMN integrated_systems.system_code IS '系统编码（小写字母开头，业务上报 X-GW-System 必须命中）';
COMMENT ON COLUMN integrated_systems.name IS '系统名称';
COMMENT ON COLUMN integrated_systems.owner_staff_id IS '对接负责人（staff.id）';
COMMENT ON COLUMN integrated_systems.access_mode IS '接入方式：SDK_PYTHON / SDK_JAVA / LANGCHAIN / PERSONAL_TOOL / DIRECT';
COMMENT ON COLUMN integrated_systems.min_sdk_version IS '最低 SDK 版本（低于则 400；空不校验）';
COMMENT ON COLUMN integrated_systems.required_fields IS '必传来源字段 JSON：{module:bool, user:bool, trace_id:bool}';
COMMENT ON COLUMN integrated_systems.status IS '状态：ACTIVE 启用 / DISABLED 停用（停用即拒绝该系统全部调用）';

-- system_modules
COMMENT ON COLUMN system_modules.system_code IS '所属系统编码';
COMMENT ON COLUMN system_modules.module IS '模块名（业务上报 X-GW-Module）';
COMMENT ON COLUMN system_modules.first_seen_at IS '首次出现时间（调用日志自动登记）';
COMMENT ON COLUMN system_modules.last_seen_at IS '最近出现时间';
COMMENT ON COLUMN system_modules.is_registered IS '是否人工登记确认（未登记的模块仅记录）';

-- api_keys
COMMENT ON COLUMN api_keys.name IS 'Key 名称（用途说明）';
COMMENT ON COLUMN api_keys.key_type IS '类型：MODEL 模型调用 / INTERNAL_SERVICE 内部服务';
COMMENT ON COLUMN api_keys.owner_type IS '归属：SYSTEM 系统 / PERSONAL 个人';
COMMENT ON COLUMN api_keys.bound_system_id IS '绑定系统（owner_type=SYSTEM 时必填）';
COMMENT ON COLUMN api_keys.bound_staff_id IS '归属人（owner_type=PERSONAL 时必填）';
COMMENT ON COLUMN api_keys.key_prefix IS 'Key 前缀（展示与关停定位用；aigw- 开头前 12 位）';
COMMENT ON COLUMN api_keys.key_hash IS 'Key 散列 argon2id（明文只在签发时展示一次）';
COMMENT ON COLUMN api_keys.status IS '状态：ACTIVE 启用 / DISABLED 停用';
COMMENT ON COLUMN api_keys.expires_at IS '过期时间（空为永久）';
COMMENT ON COLUMN api_keys.rpm_override IS '单 Key 每分钟限额覆盖（空走路由规则）';
COMMENT ON COLUMN api_keys.tpm_override IS '单 Key 每分钟 token 限额覆盖';
COMMENT ON COLUMN api_keys.last_used_at IS '最近调用时间（异步刷新）';

-- routing_rules
COMMENT ON COLUMN routing_rules.layer IS '层级：GLOBAL_DEFAULT 全局 / MODEL 别名 / API 接口 / SYSTEM 系统 / MODULE 模块 / USER 人员';
COMMENT ON COLUMN routing_rules.target IS '结构化限流对象 JSON，如 {system_code:"crm"}';
COMMENT ON COLUMN routing_rules.target_key IS '规范化查找键（target 生成），如 SYSTEM:crm';
COMMENT ON COLUMN routing_rules.metric IS '指标：RPM 请求数 / TPM token 数';
COMMENT ON COLUMN routing_rules.window_unit IS '窗口：MINUTE 分钟 / HOUR 小时 / DAY 天';
COMMENT ON COLUMN routing_rules.threshold IS '阈值（窗口内允许量）';
COMMENT ON COLUMN routing_rules.action IS '命中动作：REJECT 拒绝';
COMMENT ON COLUMN routing_rules.is_enabled IS '是否生效';

-- routing_kills
COMMENT ON COLUMN routing_kills.layer IS '层级：MODEL / SYSTEM / MODULE / USER / API_KEY';
COMMENT ON COLUMN routing_kills.target IS '结构化关停对象 JSON';
COMMENT ON COLUMN routing_kills.target_key IS '规范化查找键，秒级生效的判断依据';
COMMENT ON COLUMN routing_kills.reason IS '关停原因（必填，审计留档）';
COMMENT ON COLUMN routing_kills.status IS '状态：ACTIVE 生效中 / LIFTED 已解除 / EXPIRED 已过期';
COMMENT ON COLUMN routing_kills.expires_at IS '自动解除时间（空为手动解除）';
COMMENT ON COLUMN routing_kills.lifted_at IS '解除时间';
COMMENT ON COLUMN routing_kills.lifted_by_id IS '解除人（staff.id）';

-- admin_operation_logs
COMMENT ON COLUMN admin_operation_logs.staff_id IS '操作人（staff.id）';
COMMENT ON COLUMN admin_operation_logs.action IS '操作：如 channel.create / model.publish';
COMMENT ON COLUMN admin_operation_logs.resource_type IS '资源类型：channel / model_alias / system / api_key / routing_rule / routing_kill';
COMMENT ON COLUMN admin_operation_logs.resource_id IS '资源 id';
COMMENT ON COLUMN admin_operation_logs.before_data IS '变更前快照 JSON';
COMMENT ON COLUMN admin_operation_logs.after_data IS '变更后快照 JSON';
COMMENT ON COLUMN admin_operation_logs.request_id IS '请求 id（X-Request-Id 关联）';
COMMENT ON COLUMN admin_operation_logs.client_ip IS '操作来源 IP';

COMMENT ON COLUMN model_call_logs.id IS '自增主键（分区内序列）';
COMMENT ON COLUMN model_alias_revisions.alias_id IS '逻辑指向 model_aliases.id';
-- model_call_logs（分区父表；子分区由 maintenance 函数同步备注）
COMMENT ON TABLE model_call_logs IS '模型调用日志（按月分区）：写入走批量 sink，查询走 v_call_log_list';
COMMENT ON COLUMN model_call_logs.created_at IS '请求进入网关时间（分区键）';
COMMENT ON COLUMN model_call_logs.request_id IS '请求 id（X-Request-Id 全链关联）';
COMMENT ON COLUMN model_call_logs.finished_at IS '响应完成时间';
COMMENT ON COLUMN model_call_logs.api_key_id IS '使用的 Key（api_keys.id）';
COMMENT ON COLUMN model_call_logs.key_prefix IS 'Key 前缀快照';
COMMENT ON COLUMN model_call_logs.alias IS '请求模型别名';
COMMENT ON COLUMN model_call_logs.alias_revision_no IS '命中修订号';
COMMENT ON COLUMN model_call_logs.channel_id IS '命中渠道';
COMMENT ON COLUMN model_call_logs.channel_model_id IS '命中渠道模型';
COMMENT ON COLUMN model_call_logs.upstream_model IS '实际上游模型名';
COMMENT ON COLUMN model_call_logs.attempts IS '上游尝试明细 JSON（故障转移链）';
COMMENT ON COLUMN model_call_logs.endpoint IS '上游接口：/v1/chat/completions 等';
COMMENT ON COLUMN model_call_logs.is_stream IS '是否流式';
COMMENT ON COLUMN model_call_logs.system_code IS '来源系统编码';
COMMENT ON COLUMN model_call_logs.module IS '来源模块';
COMMENT ON COLUMN model_call_logs.user_login IS '使用人（UCS 登录名）';
COMMENT ON COLUMN model_call_logs.source_missing IS '缺失的来源字段 JSON（契约校验结果）';
COMMENT ON COLUMN model_call_logs.trace_id IS '业务链路追踪 id';
COMMENT ON COLUMN model_call_logs.is_retry IS '是否 SDK 内部重试的请求';
COMMENT ON COLUMN model_call_logs.sdk_version IS '调用方 SDK 版本';
COMMENT ON COLUMN model_call_logs.client_ip IS '调用来源 IP';
COMMENT ON COLUMN model_call_logs.attachments IS '附件元数据 JSON（不落内容）';
COMMENT ON COLUMN model_call_logs.ext IS '扩展字段 JSON（预留）';
COMMENT ON COLUMN model_call_logs.status IS '结果：SUCCESS 成功 / FAILED 失败 / REJECTED 拒绝（限流/关停/鉴权）';
COMMENT ON COLUMN model_call_logs.http_status IS '网关对调用方的 HTTP 状态码';
COMMENT ON COLUMN model_call_logs.error_code IS '错误码（失败/拒绝时）';
COMMENT ON COLUMN model_call_logs.error_message IS '错误摘要（截断；不含密钥与 prompt）';
COMMENT ON COLUMN model_call_logs.reject_layer IS '拒绝来源层级（限流/关停命中时）';
COMMENT ON COLUMN model_call_logs.prompt_tokens IS '输入 token';
COMMENT ON COLUMN model_call_logs.completion_tokens IS '输出 token';
COMMENT ON COLUMN model_call_logs.cached_tokens IS '缓存命中 token';
COMMENT ON COLUMN model_call_logs.total_tokens IS '总 token';
COMMENT ON COLUMN model_call_logs.usage_source IS 'token 来源：UPSTREAM 上游返回 / ESTIMATED 估算';
COMMENT ON COLUMN model_call_logs.latency_ms IS '总延迟毫秒';
COMMENT ON COLUMN model_call_logs.ttft_ms IS '首 token 延迟毫秒（流式）';

-- 分区子表备注同由 Python 侧静态生成（upgrade 尾部）

-- ============================================================
-- 第三部分：字典表 + 系统设置
-- ============================================================
CREATE SEQUENCE sys_dict_types_id_seq;
CREATE TABLE sys_dict_types (
    id              CHAR(12)    PRIMARY KEY DEFAULT ('DT' || lpad(nextval('sys_dict_types_id_seq')::text, 10, '0')),
    type_code       VARCHAR(64) NOT NULL,
    type_name       VARCHAR(64) NOT NULL,
    is_system       BOOLEAN     NOT NULL DEFAULT FALSE,
    status          VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    remark          VARCHAR(500),
    version         INTEGER     NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id   CHAR(12),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id   CHAR(12),
    deleted         BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at      TIMESTAMPTZ,
    deleted_by_id   CHAR(12),
    CONSTRAINT ck_sys_dict_types_code CHECK (type_code ~ '^[a-z][a-z0-9_]{1,63}$'),
    CONSTRAINT ck_sys_dict_types_status CHECK (status IN ('ACTIVE', 'DISABLED'))
);
ALTER SEQUENCE sys_dict_types_id_seq OWNED BY sys_dict_types.id;
CREATE UNIQUE INDEX uk_sys_dict_types_code ON sys_dict_types (type_code) WHERE deleted IS FALSE;
CREATE TRIGGER trg_sys_dict_types_updated BEFORE UPDATE ON sys_dict_types FOR EACH ROW EXECUTE FUNCTION set_last_update();

COMMENT ON TABLE  sys_dict_types IS '字典类型：枚举的可配置化载体；is_system=true 为内置（代码引用，禁删）';
COMMENT ON COLUMN sys_dict_types.type_code IS '类型编码（小写蛇形），如 channel_protocol';
COMMENT ON COLUMN sys_dict_types.type_name IS '类型名称（展示）';
COMMENT ON COLUMN sys_dict_types.is_system IS '内置字典：代码引用的枚举，只允许改 label 不允许删项';
COMMENT ON COLUMN sys_dict_types.status IS '状态：ACTIVE 启用 / DISABLED 停用';

CREATE SEQUENCE sys_dict_items_id_seq;
CREATE TABLE sys_dict_items (
    id              CHAR(12)    PRIMARY KEY DEFAULT ('DI' || lpad(nextval('sys_dict_items_id_seq')::text, 10, '0')),
    type_code       VARCHAR(64) NOT NULL,
    item_value      VARCHAR(64) NOT NULL,
    item_label      VARCHAR(64) NOT NULL,
    sort            SMALLINT    NOT NULL DEFAULT 0,
    status          VARCHAR(16) NOT NULL DEFAULT 'ACTIVE',
    remark          VARCHAR(500),
    version         INTEGER     NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id   CHAR(12),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id   CHAR(12),
    deleted         BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at      TIMESTAMPTZ,
    deleted_by_id   CHAR(12),
    CONSTRAINT ck_sys_dict_items_status CHECK (status IN ('ACTIVE', 'DISABLED'))
);
ALTER SEQUENCE sys_dict_items_id_seq OWNED BY sys_dict_items.id;
CREATE UNIQUE INDEX uk_sys_dict_items_value ON sys_dict_items (type_code, item_value) WHERE deleted IS FALSE;
CREATE INDEX idx_sys_dict_items_type ON sys_dict_items (type_code) WHERE deleted IS FALSE;
CREATE TRIGGER trg_sys_dict_items_updated BEFORE UPDATE ON sys_dict_items FOR EACH ROW EXECUTE FUNCTION set_last_update();

COMMENT ON TABLE  sys_dict_items IS '字典项：type_code + item_value 唯一；label 用于展示';
COMMENT ON COLUMN sys_dict_items.type_code IS '所属字典类型（逻辑指向 sys_dict_types.type_code）';
COMMENT ON COLUMN sys_dict_items.item_value IS '值（存库/代码引用用，如 ACTIVE）';
COMMENT ON COLUMN sys_dict_items.item_label IS '展示文案（如 启用）';
COMMENT ON COLUMN sys_dict_items.sort IS '排序号（小者在前）';
COMMENT ON COLUMN sys_dict_items.status IS '状态：ACTIVE 启用 / DISABLED 停用';

CREATE SEQUENCE sys_settings_id_seq;
CREATE TABLE sys_settings (
    id              CHAR(12)    PRIMARY KEY DEFAULT ('SS' || lpad(nextval('sys_settings_id_seq')::text, 10, '0')),
    setting_key     VARCHAR(64) NOT NULL,
    setting_value   JSONB       NOT NULL,
    value_type      VARCHAR(16) NOT NULL DEFAULT 'string',
    setting_name    VARCHAR(64) NOT NULL,
    is_secret       BOOLEAN     NOT NULL DEFAULT FALSE,
    remark          VARCHAR(500),
    version         INTEGER     NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by_id   CHAR(12),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_by_id   CHAR(12),
    deleted         BOOLEAN     NOT NULL DEFAULT FALSE,
    deleted_at      TIMESTAMPTZ,
    deleted_by_id   CHAR(12),
    CONSTRAINT ck_sys_settings_key CHECK (setting_key ~ '^[a-z][a-z0-9_.]{1,63}$'),
    CONSTRAINT ck_sys_settings_value_type CHECK (value_type IN ('string', 'number', 'boolean', 'json'))
);
ALTER SEQUENCE sys_settings_id_seq OWNED BY sys_settings.id;
CREATE UNIQUE INDEX uk_sys_settings_key ON sys_settings (setting_key) WHERE deleted IS FALSE;
CREATE TRIGGER trg_sys_settings_updated BEFORE UPDATE ON sys_settings FOR EACH ROW EXECUTE FUNCTION set_last_update();

COMMENT ON TABLE  sys_settings IS '系统设置：运行期可读写的后台配置（区别于环境变量——环境变量管部署，这里管业务调参）';
COMMENT ON COLUMN sys_settings.setting_key IS '配置键（小写蛇形可带点点分层），如 invoke.default_timeout_ms';
COMMENT ON COLUMN sys_settings.setting_value IS '配置值 JSONB（按 value_type 解释）';
COMMENT ON COLUMN sys_settings.value_type IS '值类型：string / number / boolean / json';
COMMENT ON COLUMN sys_settings.setting_name IS '配置名称（展示）';
COMMENT ON COLUMN sys_settings.is_secret IS '敏感配置：读取接口对非特权角色脱敏';

-- 过程日志表（规范 §8.3）：无公共审计列，纯流水
CREATE TABLE sys_procedurelog (
    id          BIGINT       GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    procname    VARCHAR(64)  NOT NULL,
    timespan    INTEGER,
    is_success  BOOLEAN      NOT NULL,
    errcode     VARCHAR(10),
    errmessage  VARCHAR(500),
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);
CREATE INDEX idx_sys_procedurelog_time ON sys_procedurelog (created_at DESC);
CREATE INDEX idx_sys_procedurelog_proc ON sys_procedurelog (procname, created_at DESC);

COMMENT ON TABLE  sys_procedurelog IS '过程执行日志：proc_* 模版强制写入（规范 §8.2）';
COMMENT ON COLUMN sys_procedurelog.procname IS '过程名';
COMMENT ON COLUMN sys_procedurelog.timespan IS '耗时秒';
COMMENT ON COLUMN sys_procedurelog.is_success IS '是否成功';
COMMENT ON COLUMN sys_procedurelog.errcode IS '失败时 SQLSTATE';
COMMENT ON COLUMN sys_procedurelog.errmessage IS '失败时错误文本';
COMMENT ON COLUMN sys_procedurelog.created_at IS '执行时间';
""")

    # ---------------- 字典种子数据（与代码枚举严格对齐） ----------------
    exec_ddl("""
INSERT INTO sys_dict_types (type_code, type_name, is_system, remark) VALUES
    ('channel_protocol',   '渠道协议',     TRUE,  '与 domain.enums.Protocol 对齐'),
    ('channel_status',     '渠道状态',     TRUE,  '与 ck_channels_admin_status 对齐'),
    ('billing_mode',       '计费模式',     TRUE,  'PREPAID/MONTHLY/PAYG'),
    ('modality',           '模型模态',     TRUE,  'CHAT/EMBEDDING/AUDIO'),
    ('alias_status',       '别名状态',     TRUE,  'DRAFT/PUBLISHED/DISABLED'),
    ('key_type',           'Key 类型',     TRUE,  'MODEL/INTERNAL_SERVICE'),
    ('owner_type',         'Key 归属',     TRUE,  'SYSTEM/PERSONAL'),
    ('access_mode',        '系统接入方式', TRUE,  'SDK_PYTHON/SDK_JAVA/LANGCHAIN/PERSONAL_TOOL/DIRECT'),
    ('rule_layer',         '限流层级',     TRUE,  'GLOBAL_DEFAULT/MODEL/API/SYSTEM/MODULE/USER'),
    ('rule_metric',        '限流指标',     TRUE,  'RPM/TPM'),
    ('window_unit',        '限流窗口',     TRUE,  'MINUTE/HOUR/DAY'),
    ('call_status',        '调用结果',     TRUE,  'SUCCESS/FAILED/REJECTED'),
    ('staff_status',       '人员状态',     TRUE,  'ACTIVE/DISABLED');

INSERT INTO sys_dict_items (type_code, item_value, item_label, sort) VALUES
    ('channel_protocol', 'OPENAI_COMPATIBLE', 'OpenAI 兼容', 1),
    ('channel_protocol', 'AZURE_OPENAI', 'Azure OpenAI', 2),
    ('channel_protocol', 'ANTHROPIC', 'Anthropic', 3),
    ('channel_protocol', 'GEMINI', 'Gemini', 4),
    ('channel_protocol', 'BEDROCK', 'Bedrock', 5),
    ('channel_status', 'PENDING_VERIFY', '待验证', 1),
    ('channel_status', 'ACTIVE', '已启用', 2),
    ('channel_status', 'DISABLED', '已停用', 3),
    ('billing_mode', 'PREPAID', '预付费', 1),
    ('billing_mode', 'MONTHLY', '月结', 2),
    ('billing_mode', 'PAYG', '按量付费', 3),
    ('modality', 'CHAT', '对话', 1),
    ('modality', 'EMBEDDING', '向量', 2),
    ('modality', 'AUDIO', '语音', 3),
    ('alias_status', 'DRAFT', '草稿', 1),
    ('alias_status', 'PUBLISHED', '已发布', 2),
    ('alias_status', 'DISABLED', '已停用', 3),
    ('key_type', 'MODEL', '模型 Key', 1),
    ('key_type', 'INTERNAL_SERVICE', '内部服务 Key', 2),
    ('owner_type', 'SYSTEM', '系统', 1),
    ('owner_type', 'PERSONAL', '个人', 2),
    ('access_mode', 'SDK_PYTHON', 'Python SDK', 1),
    ('access_mode', 'SDK_JAVA', 'Java SDK', 2),
    ('access_mode', 'LANGCHAIN', 'LangChain', 3),
    ('access_mode', 'PERSONAL_TOOL', '个人工具', 4),
    ('access_mode', 'DIRECT', '其他直连', 5),
    ('rule_layer', 'GLOBAL_DEFAULT', '全局默认', 1),
    ('rule_layer', 'MODEL', '模型别名', 2),
    ('rule_layer', 'API', 'API 接口', 3),
    ('rule_layer', 'SYSTEM', '系统', 4),
    ('rule_layer', 'MODULE', '模块', 5),
    ('rule_layer', 'USER', '人员', 6),
    ('rule_metric', 'RPM', '每分钟请求数', 1),
    ('rule_metric', 'TPM', '每分钟 token 数', 2),
    ('window_unit', 'MINUTE', '每分钟', 1),
    ('window_unit', 'HOUR', '每小时', 2),
    ('window_unit', 'DAY', '每天', 3),
    ('call_status', 'SUCCESS', '成功', 1),
    ('call_status', 'FAILED', '失败', 2),
    ('call_status', 'REJECTED', '被拒绝', 3),
    ('staff_status', 'ACTIVE', '在职', 1),
    ('staff_status', 'DISABLED', '停用', 2);

-- 种子纪律：sys_settings 只放「运行期可热调的业务参数」；凡 config.yml 已有的键禁止重复（配置分层见技术文档）
INSERT INTO sys_settings (setting_key, setting_value, value_type, setting_name, remark) VALUES
    ('invoke.attachment_max_mb', '20', 'number', '附件大小上限', '单个附件 data URI 解码后大小上限（MB），超限拒绝请求'),
    ('invoke.attachment_allowed_prefixes', '["image/", "audio/"]', 'json', '附件允许的 Content-Type 前缀', '多模态附件类型白名单（前缀匹配）');
""")

    # ---------------- 第四部分：列表视图（DBFirst 手写 SQL 主阵地） ----------------
    exec_ddl("""
-- 渠道列表：关联模型数、测连摘要；列表查询 SQL 只允许在视图/仓储两处之一优化
CREATE OR REPLACE VIEW v_channel_list AS
SELECT
    c.id, c.name, c.protocol, c.base_url, c.admin_status, c.ever_activated,
    c.billing_mode, c.timeout_config, c.extra_headers, c.remark, c.version,
    c.last_test_at, c.last_test_ok, c.last_test_error,
    c.balance_snapshot, c.balance_synced_at,
    c.created_at, c.updated_at,
    (SELECT count(*) FROM channel_models m WHERE m.channel_id = c.id AND m.deleted IS FALSE) AS model_count,
    (SELECT count(*) FROM channel_models m WHERE m.channel_id = c.id AND m.deleted IS FALSE AND m.is_enabled) AS enabled_model_count
FROM channels c
WHERE c.deleted IS FALSE;

COMMENT ON VIEW v_channel_list IS '渠道列表视图：附模型统计；已排除逻辑删除';

-- 渠道模型清单
CREATE OR REPLACE VIEW v_channel_model_list AS
SELECT
    m.id, m.channel_id, m.upstream_model, m.modality, m.capabilities,
    m.context_window, m.is_enabled, m.version, m.created_at,
    c.name AS channel_name, c.admin_status AS channel_status
FROM channel_models m
JOIN channels c ON c.id = m.channel_id AND c.deleted IS FALSE
WHERE m.deleted IS FALSE;

COMMENT ON VIEW v_channel_model_list IS '渠道模型列表视图：关联渠道名与状态';

-- 模型别名列表：线路数、修订号
CREATE OR REPLACE VIEW v_model_alias_list AS
SELECT
    a.id, a.alias, a.display_name, a.modality, a.status, a.remark, a.version,
    a.current_revision_id, a.published_at, a.created_at, a.updated_at,
    (SELECT count(*) FROM model_upstream_routes r WHERE r.alias_id = a.id AND r.deleted IS FALSE AND r.is_enabled) AS route_count,
    (SELECT max(revision_no) FROM model_alias_revisions v WHERE v.alias_id = a.id) AS latest_revision_no
FROM model_aliases a
WHERE a.deleted IS FALSE;

COMMENT ON VIEW v_model_alias_list IS '别名列表视图：附启用线路数与最新修订号';

-- 别名线路（含渠道/上游模型名）
CREATE OR REPLACE VIEW v_alias_route_list AS
SELECT
    r.id, r.alias_id, r.channel_model_id, r.priority, r.weight, r.is_enabled, r.version,
    m.upstream_model, m.modality,
    c.id AS channel_id, c.name AS channel_name, c.admin_status AS channel_status
FROM model_upstream_routes r
JOIN channel_models m ON m.id = r.channel_model_id AND m.deleted IS FALSE
JOIN channels c ON c.id = m.channel_id AND c.deleted IS FALSE
WHERE r.deleted IS FALSE;

COMMENT ON VIEW v_alias_route_list IS '别名线路视图：冗余渠道名与上游模型名，详情页免二次查询';

-- 系统列表：模块统计
CREATE OR REPLACE VIEW v_system_list AS
SELECT
    s.id, s.system_code, s.name, s.access_mode, s.min_sdk_version, s.required_fields,
    s.status, s.remark, s.version, s.created_at, s.updated_at,
    st.name AS owner_name,
    (SELECT count(*) FROM system_modules sm WHERE sm.system_code = s.system_code) AS module_count,
    (SELECT count(*) FROM api_keys k WHERE k.bound_system_id = s.id AND k.deleted IS FALSE) AS key_count
FROM integrated_systems s
LEFT JOIN staff st ON st.id = s.owner_staff_id
WHERE s.deleted IS FALSE;

COMMENT ON VIEW v_system_list IS '系统列表视图：附负责人姓名、模块数、Key 数';

-- Key 列表：绑定系统名（不落敏感字段）
CREATE OR REPLACE VIEW v_api_key_list AS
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

COMMENT ON VIEW v_api_key_list IS 'Key 列表视图：关联系统/人员名；绝不含 key_hash';

-- 人员列表：绑定登录名
CREATE OR REPLACE VIEW v_staff_list AS
SELECT
    s.id, s.zr_employee_no, s.name, s.status, s.last_login_at, s.version, s.created_at,
    b.external_login AS ucs_login, b.last_synced_at AS ucs_synced_at
FROM staff s
LEFT JOIN identity_bindings b ON b.staff_id = s.id AND b.provider = 'UCS' AND b.deleted IS FALSE
WHERE s.deleted IS FALSE;

COMMENT ON VIEW v_staff_list IS '人员列表视图：附 UCS 绑定登录名';

-- 路由规则 / 关停（直通 + 操作人姓名）
CREATE OR REPLACE VIEW v_routing_rule_list AS
SELECT
    r.id, r.layer, r.target, r.target_key, r.metric, r.window_unit, r.threshold,
    r.action, r.is_enabled, r.remark, r.version, r.created_at, r.updated_at,
    st.name AS created_by_name
FROM routing_rules r
LEFT JOIN staff st ON st.id = r.created_by_id
WHERE r.deleted IS FALSE;

COMMENT ON VIEW v_routing_rule_list IS '限流规则列表视图';

CREATE OR REPLACE VIEW v_routing_kill_list AS
SELECT
    k.id, k.layer, k.target, k.target_key, k.reason, k.status, k.expires_at,
    k.lifted_at, k.created_at,
    st.name AS created_by_name, lt.name AS lifted_by_name
FROM routing_kills k
LEFT JOIN staff st ON st.id = k.created_by_id
LEFT JOIN staff lt ON lt.id = k.lifted_by_id;

COMMENT ON VIEW v_routing_kill_list IS '关停列表视图（含已解除，审计用）';

-- 调用日志列表：展示列裁剪 + 中文状态由字典渲染（原始值保留）
CREATE OR REPLACE VIEW v_call_log_list AS
SELECT
    l.id, l.created_at, l.request_id, l.trace_id,
    l.system_code, l.module, l.user_login,
    l.alias, l.upstream_model, l.is_stream,
    l.status, l.http_status, l.error_code, l.error_message, l.reject_layer,
    l.prompt_tokens, l.completion_tokens, l.cached_tokens, l.total_tokens,
    l.latency_ms, l.ttft_ms, l.attempts, l.sdk_version, l.client_ip, l.key_prefix,
    l.is_retry, l.finished_at
FROM model_call_logs l;

COMMENT ON VIEW v_call_log_list IS '调用日志列表视图：裁剪展示列；查询条件多时在视图内加表达式索引';

-- ============================================================
-- 第五部分：可编程函数——概览统计（跨分区聚合逻辑下沉 DB）
-- ============================================================
CREATE OR REPLACE FUNCTION fn_getstatsbysince(p_since TIMESTAMPTZ)
RETURNS TABLE (
    total BIGINT,
    success BIGINT,
    failed BIGINT,
    rejected BIGINT,
    total_tokens BIGINT,
    avg_latency_ms NUMERIC
) AS $$
    SELECT
        count(*),
        count(*) FILTER (WHERE status = 'SUCCESS'),
        count(*) FILTER (WHERE status = 'FAILED'),
        count(*) FILTER (WHERE status = 'REJECTED'),
        COALESCE(sum(model_call_logs.total_tokens), 0),
        round(avg(latency_ms)::numeric, 1)
    FROM model_call_logs
    WHERE created_at >= p_since;
$$ LANGUAGE sql STABLE;

COMMENT ON FUNCTION fn_getstatsbysince(TIMESTAMPTZ) IS '概览统计：按起始时间聚合调用量/成功率/token/延迟（FILTER 单扫描）';

-- 字典读取函数：一次拿整个类型（应用缓存用）
CREATE OR REPLACE FUNCTION fn_getitemsbytype(p_type_code VARCHAR)
RETURNS TABLE (item_value VARCHAR, item_label VARCHAR, sort SMALLINT) AS $$
    SELECT d.item_value, d.item_label, d.sort
    FROM sys_dict_items d
    WHERE d.type_code = p_type_code AND d.deleted IS FALSE AND d.status = 'ACTIVE'
    ORDER BY d.sort, d.item_value;
$$ LANGUAGE sql STABLE;

COMMENT ON FUNCTION fn_getitemsbytype(VARCHAR) IS '按类型读取启用字典项（排序后）；前端下拉数据源';
""")

    # ---------------- 分区模板备注函数：未来分区自动继承 ----------------
    # 用字符串拼接而非 format()：%s 会被 SQLAlchemy psycopg 方言误当绑定占位符
    exec_ddl("""
CREATE OR REPLACE FUNCTION fn_comment_partition(part regclass) RETURNS void AS $$
BEGIN
    EXECUTE 'COMMENT ON TABLE ' || part || ' IS ''模型调用日志分区（maintain_partitions 自动创建/清理）''';
END $$ LANGUAGE plpgsql;

COMMENT ON FUNCTION fn_comment_partition(regclass) IS '为新调用日志分区写备注；maintain_partitions 建分区后调用';
""")

    # ---------------- 公共审计列备注：Python 侧静态生成 ----------------
    # 不用 PL/pgSQL 动态 EXECUTE——%s 占位符在扩展协议下被驱动改写导致 $1 语法错误（0006 实测）
    audit_comments = {
        "id": "主键：前缀 + 10 位序列号（见各表序列）",
        "version": "乐观锁版本号：更新时必须携带，不一致则并发冲突",
        "created_at": "创建时间",
        "created_by_id": "创建人（staff.id）",
        "updated_at": "更新时间（set_last_update 触发器维护，应用不得手写）",
        "updated_by_id": "更新人（staff.id）",
        "deleted": "逻辑删除标记；唯一索引均带 WHERE deleted IS FALSE",
        "deleted_at": "逻辑删除时间",
        "deleted_by_id": "删除人（staff.id）",
        "remark": "备注",
    }
    tables = [
        "staff",
        "identity_bindings",
        "channels",
        "channel_models",
        "model_aliases",
        "model_upstream_routes",
        "model_alias_revisions",
        "integrated_systems",
        "system_modules",
        "api_keys",
        "routing_rules",
        "routing_kills",
        "admin_operation_logs",
        "sys_dict_types",
        "sys_dict_items",
        "sys_settings",
    ]
    bind = op.get_bind()
    cols_result = bind.exec_driver_sql(
        "SELECT attrelid::regclass::text AS tbl, attname AS col FROM pg_attribute "
        "WHERE attnum > 0 AND NOT attisdropped AND attrelid IN (" + ",".join(f"'{t}'::regclass" for t in tables) + ")"
    ).fetchall()
    existing = {(row[0], row[1]) for row in cols_result}
    for tbl in tables:
        for col, text in audit_comments.items():
            if (tbl, col) in existing:
                bind.exec_driver_sql(f"COMMENT ON COLUMN {tbl}.{col} IS '{text}'")

    # 分区子表备注 + 列备注继承父表（PG 分区不自动继承列备注，必须逐列拷贝）
    parts = bind.exec_driver_sql(
        "SELECT inhrelid::regclass::text FROM pg_inherits WHERE inhparent = 'model_call_logs'::regclass"
    ).fetchall()
    parent_comments = bind.exec_driver_sql(
        "SELECT a.attname, col_description('model_call_logs'::regclass, a.attnum) "
        "FROM pg_attribute a WHERE a.attrelid = 'model_call_logs'::regclass AND a.attnum > 0 AND NOT a.attisdropped"
    ).fetchall()
    for row in parts:
        bind.exec_driver_sql(f"COMMENT ON TABLE {row[0]} IS '模型调用日志分区（由 maintain_partitions 自动创建/清理）'")
        for col, comment in parent_comments:
            if comment:
                escaped = comment.replace("'", "''")
                bind.exec_driver_sql(f"COMMENT ON COLUMN {row[0]}.{col} IS '{escaped}'")


def downgrade() -> None:
    exec_ddl("""
DROP FUNCTION IF EXISTS fn_comment_partition(regclass);
DROP FUNCTION IF EXISTS fn_getitemsbytype(VARCHAR);
DROP FUNCTION IF EXISTS fn_getstatsbysince(TIMESTAMPTZ);
DROP VIEW IF EXISTS v_call_log_list;
DROP VIEW IF EXISTS v_routing_kill_list;
DROP VIEW IF EXISTS v_routing_rule_list;
DROP VIEW IF EXISTS v_staff_list;
DROP VIEW IF EXISTS v_api_key_list;
DROP VIEW IF EXISTS v_system_list;
DROP VIEW IF EXISTS v_alias_route_list;
DROP VIEW IF EXISTS v_model_alias_list;
DROP VIEW IF EXISTS v_channel_model_list;
DROP VIEW IF EXISTS v_channel_list;
DROP TABLE IF EXISTS sys_procedurelog;
DROP TABLE IF EXISTS sys_settings;
DROP TABLE IF EXISTS sys_dict_items;
DROP TABLE IF EXISTS sys_dict_types;
""")
