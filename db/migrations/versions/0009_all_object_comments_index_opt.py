"""0009 全对象备注补齐 + 索引结构优化 + 候选线路唯一约束

Revision ID: 0009

A. 备注零遗漏（规则：所有对象必须有中文 COMMENT）：
   - 10 个列表视图 149 个列备注（视图列不继承基表备注，需逐列显式 COMMENT）
   - alembic_version 表/列、sys_procedurelog.id、18 个序列
B. 索引优化：
   - 删冗余 idx_sys_dict_items_type（uk_sys_dict_items_value 最左前缀覆盖）
   - 删冗余 idx_model_alias_revisions_alias（uk_model_alias_revisions_no 最左前缀覆盖）
   - 日志表 created_at 由 BRIN 换 btree(created_at, id)：keyset 分页 ORDER BY
     created_at DESC, id 需要可排序索引；BRIN 不支持 ORDER BY 只服务范围扫，
     btree 同时覆盖两类查询，BRIN 冗余（追加写走最右页，维护代价低）
   - 新增 uk_model_upstream_routes_pair：同别名重复候选属数据 bug，库内收口
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_VIEW_COL_COMMENTS = """
COMMENT ON COLUMN v_alias_route_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_alias_route_list.alias_id IS '逻辑指向 model_aliases.id';
COMMENT ON COLUMN v_alias_route_list.channel_model_id IS '逻辑指向 channel_models.id';
COMMENT ON COLUMN v_alias_route_list.priority IS '优先级：小者优先；同优先级按 weight 加权';
COMMENT ON COLUMN v_alias_route_list.weight IS '同优先级内流量权重（1-100）';
COMMENT ON COLUMN v_alias_route_list.is_enabled IS '是否参与选路（停用不删行）';
COMMENT ON COLUMN v_alias_route_list.version IS '乐观锁版本号：更新时必须携带，不一致则并发冲突';
COMMENT ON COLUMN v_alias_route_list.upstream_model IS '上游真实模型名（如 qwen-max）';
COMMENT ON COLUMN v_alias_route_list.modality IS '模态：CHAT 对话 / EMBEDDING 向量 / AUDIO 语音';
COMMENT ON COLUMN v_alias_route_list.channel_id IS '逻辑指向 channels.id';
COMMENT ON COLUMN v_alias_route_list.channel_name IS '所属渠道名称（join channels）';
COMMENT ON COLUMN v_alias_route_list.channel_status IS '所属渠道管理状态（join channels）：PENDING_VERIFY/ACTIVE/DISABLED';
COMMENT ON COLUMN v_api_key_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_api_key_list.name IS '姓名（UCS 同步快照）';
COMMENT ON COLUMN v_api_key_list.key_type IS '类型：MODEL 模型调用 / INTERNAL_SERVICE 内部服务';
COMMENT ON COLUMN v_api_key_list.owner_type IS '归属：SYSTEM 系统 / PERSONAL 个人';
COMMENT ON COLUMN v_api_key_list.key_prefix IS 'Key 前缀（展示与关停定位用；aigw- 开头前 12 位）';
COMMENT ON COLUMN v_api_key_list.status IS '状态：ACTIVE 在职 / DISABLED 停用';
COMMENT ON COLUMN v_api_key_list.expires_at IS '过期时间（空为永久）';
COMMENT ON COLUMN v_api_key_list.rpm_override IS '单 Key 每分钟限额覆盖（空走路由规则）';
COMMENT ON COLUMN v_api_key_list.tpm_override IS '单 Key 每分钟 token 限额覆盖';
COMMENT ON COLUMN v_api_key_list.last_used_at IS '最近调用时间（异步刷新）';
COMMENT ON COLUMN v_api_key_list.remark IS '备注';
COMMENT ON COLUMN v_api_key_list.version IS '乐观锁版本号：更新时必须携带，不一致则并发冲突';
COMMENT ON COLUMN v_api_key_list.created_at IS '执行时间';
COMMENT ON COLUMN v_api_key_list.bound_system_id IS '绑定系统（owner_type=SYSTEM 时必填）';
COMMENT ON COLUMN v_api_key_list.bound_staff_id IS '归属人（owner_type=PERSONAL 时必填）';
COMMENT ON COLUMN v_api_key_list.bound_system_code IS '绑定系统编码（join integrated_systems）';
COMMENT ON COLUMN v_api_key_list.bound_system_name IS '绑定系统名称（join integrated_systems）';
COMMENT ON COLUMN v_api_key_list.bound_staff_name IS '归属人姓名（join staff）';
COMMENT ON COLUMN v_call_log_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_call_log_list.created_at IS '执行时间';
COMMENT ON COLUMN v_call_log_list.request_id IS '请求 id（X-Request-Id 全链关联）';
COMMENT ON COLUMN v_call_log_list.trace_id IS '业务链路追踪 id';
COMMENT ON COLUMN v_call_log_list.system_code IS '系统编码（小写字母开头，业务上报 X-GW-System 必须命中）';
COMMENT ON COLUMN v_call_log_list.module IS '模块名（业务上报 X-GW-Module）';
COMMENT ON COLUMN v_call_log_list.user_login IS '使用人（UCS 登录名）';
COMMENT ON COLUMN v_call_log_list.alias IS '业务调用别名（小写字母数字中划线；发布后对业务不变）';
COMMENT ON COLUMN v_call_log_list.upstream_model IS '上游真实模型名（如 qwen-max）';
COMMENT ON COLUMN v_call_log_list.is_stream IS '是否流式';
COMMENT ON COLUMN v_call_log_list.status IS '状态：ACTIVE 在职 / DISABLED 停用';
COMMENT ON COLUMN v_call_log_list.http_status IS '网关对调用方的 HTTP 状态码';
COMMENT ON COLUMN v_call_log_list.error_code IS '错误码（失败/拒绝时）';
COMMENT ON COLUMN v_call_log_list.error_message IS '错误摘要（截断；不含密钥与 prompt）';
COMMENT ON COLUMN v_call_log_list.reject_layer IS '拒绝来源层级（限流/关停命中时）';
COMMENT ON COLUMN v_call_log_list.prompt_tokens IS '输入 token';
COMMENT ON COLUMN v_call_log_list.completion_tokens IS '输出 token';
COMMENT ON COLUMN v_call_log_list.cached_tokens IS '缓存命中 token';
COMMENT ON COLUMN v_call_log_list.total_tokens IS '总 token';
COMMENT ON COLUMN v_call_log_list.latency_ms IS '总延迟毫秒';
COMMENT ON COLUMN v_call_log_list.ttft_ms IS '首 token 延迟毫秒（流式）';
COMMENT ON COLUMN v_call_log_list.attempts IS '上游尝试明细 JSON（故障转移链）';
COMMENT ON COLUMN v_call_log_list.sdk_version IS '调用方 SDK 版本';
COMMENT ON COLUMN v_call_log_list.client_ip IS '调用来源 IP';
COMMENT ON COLUMN v_call_log_list.key_prefix IS 'Key 前缀（展示与关停定位用；aigw- 开头前 12 位）';
COMMENT ON COLUMN v_call_log_list.is_retry IS '是否 SDK 内部重试的请求';
COMMENT ON COLUMN v_call_log_list.finished_at IS '响应完成时间';
COMMENT ON COLUMN v_channel_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_channel_list.name IS '姓名（UCS 同步快照）';
COMMENT ON COLUMN v_channel_list.protocol IS '协议：OPENAI_COMPATIBLE / AZURE_OPENAI / ANTHROPIC / GEMINI / BEDROCK；创建后不可改';
COMMENT ON COLUMN v_channel_list.base_url IS '上游端点；仅 https（内网白名单除外）';
COMMENT ON COLUMN v_channel_list.admin_status IS '管理状态：PENDING_VERIFY 待验证 / ACTIVE 启用 / DISABLED 停用';
COMMENT ON COLUMN v_channel_list.ever_activated IS '是否启用过：首次启用后恒 true（状态机用）';
COMMENT ON COLUMN v_channel_list.billing_mode IS '计费模式：PREPAID 预付费 / MONTHLY 月结 / PAYG 按量';
COMMENT ON COLUMN v_channel_list.timeout_config IS '超时配置 JSON：{connect_ms, first_token_ms, idle_ms}';
COMMENT ON COLUMN v_channel_list.extra_headers IS '自定义请求头 JSON（转发时附加）';
COMMENT ON COLUMN v_channel_list.remark IS '备注';
COMMENT ON COLUMN v_channel_list.version IS '乐观锁版本号：更新时必须携带，不一致则并发冲突';
COMMENT ON COLUMN v_channel_list.last_test_at IS '最近一次测连时间';
COMMENT ON COLUMN v_channel_list.last_test_ok IS '最近一次测连结果';
COMMENT ON COLUMN v_channel_list.last_test_error IS '最近一次测连失败原因（截断 2000 字符）';
COMMENT ON COLUMN v_channel_list.balance_snapshot IS '余额快照（上游支持查询时；二期）';
COMMENT ON COLUMN v_channel_list.balance_synced_at IS '余额快照同步时间';
COMMENT ON COLUMN v_channel_list.created_at IS '执行时间';
COMMENT ON COLUMN v_channel_list.updated_at IS '更新时间（set_last_update 触发器维护，应用不得手写）';
COMMENT ON COLUMN v_channel_list.model_count IS '渠道上游模型总数（聚合 channel_models）';
COMMENT ON COLUMN v_channel_list.enabled_model_count IS '启用上游模型数（聚合 channel_models）';
COMMENT ON COLUMN v_channel_model_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_channel_model_list.channel_id IS '逻辑指向 channels.id';
COMMENT ON COLUMN v_channel_model_list.upstream_model IS '上游真实模型名（如 qwen-max）';
COMMENT ON COLUMN v_channel_model_list.modality IS '模态：CHAT 对话 / EMBEDDING 向量 / AUDIO 语音';
COMMENT ON COLUMN v_channel_model_list.capabilities IS '能力声明 JSON：{stream, vision, function_call, json_mode}';
COMMENT ON COLUMN v_channel_model_list.context_window IS '上下文窗口 token 数';
COMMENT ON COLUMN v_channel_model_list.is_enabled IS '是否参与选路（停用不删行）';
COMMENT ON COLUMN v_channel_model_list.version IS '乐观锁版本号：更新时必须携带，不一致则并发冲突';
COMMENT ON COLUMN v_channel_model_list.created_at IS '执行时间';
COMMENT ON COLUMN v_channel_model_list.channel_name IS '所属渠道名称（join channels）';
COMMENT ON COLUMN v_channel_model_list.channel_status IS '所属渠道管理状态（join channels）：PENDING_VERIFY/ACTIVE/DISABLED';
COMMENT ON COLUMN v_model_alias_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_model_alias_list.alias IS '业务调用别名（小写字母数字中划线；发布后对业务不变）';
COMMENT ON COLUMN v_model_alias_list.display_name IS '展示名';
COMMENT ON COLUMN v_model_alias_list.modality IS '模态：CHAT 对话 / EMBEDDING 向量 / AUDIO 语音';
COMMENT ON COLUMN v_model_alias_list.status IS '状态：ACTIVE 在职 / DISABLED 停用';
COMMENT ON COLUMN v_model_alias_list.remark IS '备注';
COMMENT ON COLUMN v_model_alias_list.version IS '乐观锁版本号：更新时必须携带，不一致则并发冲突';
COMMENT ON COLUMN v_model_alias_list.current_revision_id IS '当前生效修订（model_alias_revisions.id）';
COMMENT ON COLUMN v_model_alias_list.published_at IS '首次发布时间';
COMMENT ON COLUMN v_model_alias_list.created_at IS '执行时间';
COMMENT ON COLUMN v_model_alias_list.updated_at IS '更新时间（set_last_update 触发器维护，应用不得手写）';
COMMENT ON COLUMN v_model_alias_list.route_count IS '候选线路数（聚合 model_upstream_routes）';
COMMENT ON COLUMN v_model_alias_list.latest_revision_no IS '最新修订号（聚合 model_alias_revisions）';
COMMENT ON COLUMN v_routing_kill_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_routing_kill_list.layer IS '层级：GLOBAL_DEFAULT 全局 / MODEL 别名 / API 接口 / SYSTEM 系统 / MODULE 模块 / USER 人员';
COMMENT ON COLUMN v_routing_kill_list.target IS '结构化限流对象 JSON，如 {system_code:"crm"}';
COMMENT ON COLUMN v_routing_kill_list.target_key IS '规范化查找键（target 生成），如 SYSTEM:crm';
COMMENT ON COLUMN v_routing_kill_list.reason IS '关停原因（必填，审计留档）';
COMMENT ON COLUMN v_routing_kill_list.status IS '状态：ACTIVE 在职 / DISABLED 停用';
COMMENT ON COLUMN v_routing_kill_list.expires_at IS '过期时间（空为永久）';
COMMENT ON COLUMN v_routing_kill_list.lifted_at IS '解除时间';
COMMENT ON COLUMN v_routing_kill_list.created_at IS '执行时间';
COMMENT ON COLUMN v_routing_kill_list.created_by_name IS '创建人姓名（join staff）';
COMMENT ON COLUMN v_routing_kill_list.lifted_by_name IS '解除人姓名（join staff）';
COMMENT ON COLUMN v_routing_rule_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_routing_rule_list.layer IS '层级：GLOBAL_DEFAULT 全局 / MODEL 别名 / API 接口 / SYSTEM 系统 / MODULE 模块 / USER 人员';
COMMENT ON COLUMN v_routing_rule_list.target IS '结构化限流对象 JSON，如 {system_code:"crm"}';
COMMENT ON COLUMN v_routing_rule_list.target_key IS '规范化查找键（target 生成），如 SYSTEM:crm';
COMMENT ON COLUMN v_routing_rule_list.metric IS '指标：RPM 请求数 / TPM token 数';
COMMENT ON COLUMN v_routing_rule_list.window_unit IS '窗口：MINUTE 分钟 / HOUR 小时 / DAY 天';
COMMENT ON COLUMN v_routing_rule_list.threshold IS '阈值（窗口内允许量）';
COMMENT ON COLUMN v_routing_rule_list.action IS '命中动作：REJECT 拒绝';
COMMENT ON COLUMN v_routing_rule_list.is_enabled IS '是否参与选路（停用不删行）';
COMMENT ON COLUMN v_routing_rule_list.remark IS '备注';
COMMENT ON COLUMN v_routing_rule_list.version IS '乐观锁版本号：更新时必须携带，不一致则并发冲突';
COMMENT ON COLUMN v_routing_rule_list.created_at IS '执行时间';
COMMENT ON COLUMN v_routing_rule_list.updated_at IS '更新时间（set_last_update 触发器维护，应用不得手写）';
COMMENT ON COLUMN v_routing_rule_list.created_by_name IS '创建人姓名（join staff）';
COMMENT ON COLUMN v_staff_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_staff_list.zr_employee_no IS '工号（= UCS login_name），ZR + 8 位数字';
COMMENT ON COLUMN v_staff_list.name IS '姓名（UCS 同步快照）';
COMMENT ON COLUMN v_staff_list.status IS '状态：ACTIVE 在职 / DISABLED 停用';
COMMENT ON COLUMN v_staff_list.last_login_at IS '最近一次登录管理台时间';
COMMENT ON COLUMN v_staff_list.version IS '乐观锁版本号：更新时必须携带，不一致则并发冲突';
COMMENT ON COLUMN v_staff_list.created_at IS '执行时间';
COMMENT ON COLUMN v_staff_list.ucs_login IS 'UCS 登录账号（join identity_bindings）';
COMMENT ON COLUMN v_staff_list.ucs_synced_at IS 'UCS 信息最近同步时间（join identity_bindings）';
COMMENT ON COLUMN v_system_list.id IS '主键：前缀 + 10 位序列号（见各表序列）';
COMMENT ON COLUMN v_system_list.system_code IS '系统编码（小写字母开头，业务上报 X-GW-System 必须命中）';
COMMENT ON COLUMN v_system_list.name IS '姓名（UCS 同步快照）';
COMMENT ON COLUMN v_system_list.access_mode IS '接入方式：SDK_PYTHON / SDK_JAVA / LANGCHAIN / PERSONAL_TOOL / DIRECT';
COMMENT ON COLUMN v_system_list.min_sdk_version IS '最低 SDK 版本（低于则 400；空不校验）';
COMMENT ON COLUMN v_system_list.required_fields IS '必传来源字段 JSON：{module:bool, user:bool, trace_id:bool}';
COMMENT ON COLUMN v_system_list.status IS '状态：ACTIVE 在职 / DISABLED 停用';
COMMENT ON COLUMN v_system_list.remark IS '备注';
COMMENT ON COLUMN v_system_list.version IS '乐观锁版本号：更新时必须携带，不一致则并发冲突';
COMMENT ON COLUMN v_system_list.created_at IS '执行时间';
COMMENT ON COLUMN v_system_list.updated_at IS '更新时间（set_last_update 触发器维护，应用不得手写）';
COMMENT ON COLUMN v_system_list.module_count IS '系统模块数（聚合 system_modules）';
COMMENT ON COLUMN v_system_list.owner_name IS '对接负责人姓名（join staff）';
COMMENT ON COLUMN v_system_list.key_count IS '已签发 API Key 数（聚合 api_keys）';"""

_SEQ_COMMENTS = """
COMMENT ON SEQUENCE channels_id_seq IS 'channels 主键发号（CH 前缀）';
COMMENT ON SEQUENCE channel_models_id_seq IS 'channel_models 主键发号（CM 前缀）';
COMMENT ON SEQUENCE model_aliases_id_seq IS 'model_aliases 主键发号（MA 前缀）';
COMMENT ON SEQUENCE model_upstream_routes_id_seq IS 'model_upstream_routes 主键发号（MR 前缀）';
COMMENT ON SEQUENCE model_alias_revisions_id_seq IS 'model_alias_revisions 主键发号（MV 前缀）';
COMMENT ON SEQUENCE routing_rules_id_seq IS 'routing_rules 主键发号（RR 前缀）';
COMMENT ON SEQUENCE routing_kills_id_seq IS 'routing_kills 主键发号（RK 前缀）';
COMMENT ON SEQUENCE integrated_systems_id_seq IS 'integrated_systems 主键发号（IS 前缀）';
COMMENT ON SEQUENCE system_modules_id_seq IS 'system_modules 主键发号（SM 前缀）';
COMMENT ON SEQUENCE api_keys_id_seq IS 'api_keys 主键发号（AK 前缀）';
COMMENT ON SEQUENCE staff_id_seq IS 'staff 主键发号（ST 前缀）';
COMMENT ON SEQUENCE identity_bindings_id_seq IS 'identity_bindings 主键发号（XB 前缀）';
COMMENT ON SEQUENCE admin_operation_logs_id_seq IS 'admin_operation_logs 主键发号（OL 前缀）';
COMMENT ON SEQUENCE sys_dict_types_id_seq IS 'sys_dict_types 主键发号（DT 前缀）';
COMMENT ON SEQUENCE sys_dict_items_id_seq IS 'sys_dict_items 主键发号（DI 前缀）';
COMMENT ON SEQUENCE sys_settings_id_seq IS 'sys_settings 主键发号（SS 前缀）';
COMMENT ON SEQUENCE sys_procedurelog_id_seq IS 'sys_procedurelog 主键发号（BIGINT 序列）';
COMMENT ON SEQUENCE model_call_logs_id_seq IS 'model_call_logs 身份列序列（IDENTITY 底层）';"""


def _exec_batch(sql: str) -> None:
    for stmt in sql.strip().split(";"):
        stmt = stmt.strip()
        if stmt:
            op.execute(stmt)


def upgrade() -> None:
    # A1. 视图列备注（静态 SQL，149 条）
    _exec_batch(_VIEW_COL_COMMENTS)

    # A2. 表级/杂项遗漏
    op.execute("COMMENT ON TABLE alembic_version IS 'alembic 迁移版本登记表（框架内部，勿手写）'")
    op.execute("COMMENT ON COLUMN alembic_version.version_num IS '当前已应用的迁移版本号'")
    op.execute("COMMENT ON COLUMN sys_procedurelog.id IS '主键（BIGINT IDENTITY）'")

    # A3. 序列备注
    _exec_batch(_SEQ_COMMENTS)

    # B1/B2. 删冗余索引（最左前缀已被唯一索引覆盖）
    op.execute("DROP INDEX IF EXISTS idx_sys_dict_items_type")
    op.execute("DROP INDEX IF EXISTS idx_model_alias_revisions_alias")

    # B3. 日志时间索引 BRIN -> btree（支持 keyset 排序分页）
    op.execute("DROP INDEX IF EXISTS idx_model_call_logs_created")
    op.execute(
        "CREATE INDEX idx_model_call_logs_created_id ON model_call_logs (created_at, id)"
    )
    op.execute(
        "COMMENT ON INDEX idx_model_call_logs_created_id IS 'keyset 分页/时间范围扫描（created_at+id 可排序）'"
    )

    # B4. 候选线路唯一约束：同别名下同上游模型不可重复（未删行内）
    op.execute(
        "CREATE UNIQUE INDEX uk_model_upstream_routes_pair ON model_upstream_routes (alias_id, channel_model_id) WHERE deleted IS FALSE"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uk_model_upstream_routes_pair")
    op.execute("DROP INDEX IF EXISTS idx_model_call_logs_created_id")
    op.execute("CREATE INDEX idx_model_call_logs_created ON ONLY model_call_logs USING brin (created_at)")
    op.execute("CREATE INDEX idx_model_alias_revisions_alias ON model_alias_revisions (alias_id)")
    op.execute("CREATE INDEX idx_sys_dict_items_type ON sys_dict_items (type_code) WHERE deleted IS FALSE")
    # 备注不回滚（回滚备注无意义且成本不对称）
