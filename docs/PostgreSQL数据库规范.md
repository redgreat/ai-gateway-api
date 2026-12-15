# PostgreSQL 数据库规范（AI Gateway）

> 2026-12-14 第二版。约定部分沿用 CRM 主库规范（`sales-crm-api-service/docs/知识库/开发文档/数据库说明.md`）并按网关场景调整；新增类型、索引、分区、迁移模板与一期表设计。  
> 逐表逐字段权威清单见 [数据字典.md](数据字典.md)——由 `scripts/export_data_dictionary.py` 从库目录 COMMENT 自动生成，结构变更后重跑。  
> DDL 事实源：`db/migrations/`。本文 §6 的表设计是**评审基线**，落迁移时以迁移文件 + `COMMENT` 为准，分歧回写本文 §9。  
> 约定本身不因业务增减而放松。

---

## 1. 核心约定速览

| 约定 | 含义 |
| --- | --- |
| 主键 | 配置 / 主数据表：`CHAR(12)`，两位大写前缀 + 10 位数字（`CH0000000001`），库内默认值发号；日志 / 事件大表：`BIGINT GENERATED ALWAYS AS IDENTITY`（见 §2.3） |
| 展示号 ≠ 主键 | `system_code`、`alias`、`key_prefix` 等给人看的编码用独立唯一列，不当关联键（自然键例外须写明） |
| 无物理外键 | 不建 `FOREIGN KEY`；`*_id` 列为逻辑指向，完整性由 service 层保证 |
| 软删 | 配置表 `deleted BOOLEAN NOT NULL DEFAULT FALSE`；查询一律 `deleted IS FALSE`；日志表不软删，按分区保留期删除 |
| 时间 | 一律 `TIMESTAMPTZ`，按 UTC 存；展示与自然日 / 月窗口按 `Asia/Shanghai` |
| `updated_at` | 只由触发器 `set_last_update()` 维护，应用不写 |
| 乐观锁 | 可编辑配置表带 `version INTEGER NOT NULL DEFAULT 0`，更新 `WHERE id = :id AND version = :v` 并 `version = version + 1`，影响 0 行返回 409 |
| 人员 | 业务表只引用 `staff.id`；UCS 用户 id 只出现在 `identity_bindings` |
| 命名 | 表复数 `snake_case`，无 `t_` / `biz_` / `basic_` 前缀（`sys_` 仅用于平台级元表：字典/设置/过程日志）；列 `snake_case`；视图 `v_`、函数 `fn_get<对象>by<入参>`、过程 `proc_`（§8） |
| 注释 | **所有对象**必须有中文 `COMMENT`：表（含分区父子）、列、视图、**视图列**（不继承基表备注，需逐列写）、序列、函数/过程、约束含义不明显时的索引；枚举列在 COMMENT 中列出全部取值与含义。由 `tests/test_db_comments.py` 全量强制，漏一个即红 |
| 敏感数据 | 上游密钥只存密文（`BYTEA`）+ 指纹；API Key 只存 HMAC 哈希 + 前缀；prompt / completion 不入一期任何表 |

---

## 2. 主键与发号

### 2.1 CHAR(12) 技术主键

每张表一个序列，列默认值直接发号，应用不拼 id：

```sql
CREATE SEQUENCE channels_id_seq;
CREATE TABLE channels (
    id CHAR(12) PRIMARY KEY DEFAULT ('CH' || lpad(nextval('channels_id_seq')::text, 10, '0')),
    ...
);
ALTER SEQUENCE channels_id_seq OWNED BY channels.id;
```

- 插入使用 `RETURNING id`。
- 禁止 UUID 当业务主键；外部 id 只进绑定表。
- 需要按月流水的展示号时，沿用 CRM 的 `biz_code_counters(prefix, yyyymm, last_value)` 思路。

### 2.2 前缀登记（新增表先登记，禁止冲突）

| 前缀 | 表 | 域 | 期 |
| --- | --- | --- | --- |
| OG | `organizations` | 身份 | 一期预留 |
| ST | `staff` | 身份 | 一期 |
| XB | `identity_bindings` | 身份 | 一期 |
| SO | `staff_org_rels` | 身份 | 一期预留 |
| CH | `channels` | 渠道 | 一期 |
| CM | `channel_models` | 渠道（上游模型清单） | 一期 |
| MA | `model_aliases` | 模型 | 一期 |
| MR | `model_upstream_routes` | 模型（编辑态候选） | 一期 |
| MV | `model_alias_revisions` | 模型（发布修订） | 一期 |
| RR | `routing_rules` | 路由 | 一期 |
| RK | `routing_kills` | 路由 | 一期 |
| IS | `integrated_systems` | 系统对接 | 一期 |
| SM | `system_modules` | 系统对接（模块统计） | 一期可选 |
| AK | `api_keys` | API Key | 一期 |
| OL | `admin_operation_logs` | 审计 | 一期（待技术文档 Q4 确认） |
| — | `model_call_logs` | 调用日志 | 一期，BIGINT 主键 |

### 2.3 日志 / 事件表主键

调用日志单日可达百万行级，`CHAR(12)` 占 13 字节且 10 位数字上限偏紧；分区表的主键必须包含分区键。因此：

```sql
id          BIGINT GENERATED ALWAYS AS IDENTITY,
created_at  TIMESTAMPTZ NOT NULL,
PRIMARY KEY (id, created_at)
```

对外关联使用 `request_id`（UUIDv7 字符串，网关生成并通过 `X-Request-Id` 回传），不暴露 `id`。

---

## 3. 数据类型

| 场景 | 类型 | 说明 |
| --- | --- | --- |
| 主键 / 逻辑外键 | `CHAR(12)` | 日志表引用配置表同样用 `CHAR(12)` |
| 编码类 | `VARCHAR(n)` + `CHECK` 正则 | 如 `system_code VARCHAR(32) CHECK (system_code ~ '^[a-z][a-z0-9_]{1,31}$')` |
| 名称 | `VARCHAR(64)` / `VARCHAR(128)` | 显式长度，与前端校验一致 |
| 长文本 | `TEXT` | 备注、错误信息（应用侧截断到 2000 字符） |
| 枚举 | `VARCHAR(16~32)` + `CHECK (col IN (...))`，大写下划线 | **不用** PG `ENUM` 类型（加值需 DDL 且不可删值） |
| 布尔 | `BOOLEAN NOT NULL DEFAULT ...` | 命名 `is_xxx` / `deleted` |
| 计数 / Token | `BIGINT` | |
| 金额 | `NUMERIC(20,6)` + `currency CHAR(3) DEFAULT 'CNY'` | 二期价格 / 费用；禁止 `float` / `money` |
| 阈值 | `NUMERIC(20,4)` | 限流阈值兼容次数与金额 |
| 时长 | `INTEGER`，列名带单位 | `latency_ms`、`ttft_ms` |
| 半结构化 | `JSONB` | 仅限：快照、扩展字段、契约配置、能力集；需要过滤 / 关联 / 统计的字段必须拆列 |
| 密文 | `BYTEA` | 配套 `secret_key_version SMALLINT` 支持主密钥轮换 |
| 哈希 | `CHAR(64)` | HMAC-SHA256 hex |
| IP | `INET` | |

---

## 4. 公共列与触发器

### 4.1 配置表公共列

```text
id              CHAR(12) PRIMARY KEY DEFAULT <发号>
... 业务列 ...
version         INTEGER     NOT NULL DEFAULT 0      -- 可编辑配置表
remark          VARCHAR(500)                       -- 可选
created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
created_by_id   CHAR(12)                            -- staff.id；系统任务为空
updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
updated_by_id   CHAR(12)
deleted         BOOLEAN     NOT NULL DEFAULT FALSE
deleted_at      TIMESTAMPTZ
deleted_by_id   CHAR(12)
```

不可变表（修订、审计、日志）不带 `version` / `updated_*` / `deleted*`。

### 4.2 通用函数（V001 建立）

```sql
CREATE OR REPLACE FUNCTION set_last_update() RETURNS trigger AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END $$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION notify_config_changed() RETURNS trigger AS $$
BEGIN
    PERFORM pg_notify('config_changed', TG_TABLE_NAME || ':' || NEW.id);
    RETURN NULL;
END $$ LANGUAGE plpgsql;
```

- 所有带 `updated_at` 的表：`BEFORE UPDATE ... FOR EACH ROW EXECUTE FUNCTION set_last_update()`。
- 调用面快照依赖的表（`channels` `channel_models` `model_aliases` `model_alias_revisions` `routing_rules` `routing_kills` `integrated_systems` `api_keys`）：`AFTER INSERT OR UPDATE ... FOR EACH ROW EXECUTE FUNCTION notify_config_changed()`（软删本质是 UPDATE，无需监听 DELETE）。

---

## 5. 索引、约束与查询

| 规则 | 说明 |
| --- | --- |
| 命名 | 主键自动；唯一 `uk_<表>_<列>`；普通 `idx_<表>_<列>`；检查 `ck_<表>_<含义>`；触发器 `trg_<表>_<用途>` |
| 软删唯一 | 部分唯一索引：`CREATE UNIQUE INDEX uk_channels_name ON channels (name) WHERE deleted IS FALSE;` |
| 逻辑外键 | 高频按其查询的 `*_id` 必须建索引（无物理外键不代表不需要索引） |
| 禁冗余索引 | 不得存在被同表另一索引**最左前缀完全覆盖**的索引（如 `(a)` 与 `(a,b)` 并存时 `(a)` 必删）；加索引前先查 `pg_index` 现有列序 |
| 日志表 | 按查询入口建复合索引，时间列放最后：`(system_code, created_at)`；`(created_at, id)` 建 **btree**——keyset 分页 `ORDER BY created_at DESC, id` 需要可排序索引（BRIN 不支持排序，0009 已由 BRIN 纠正为 btree） |
| JSONB | 默认不建 GIN；确有 `@>` 查询再加，并在迁移注明查询来源 |
| 分页 | 配置表 offset 分页（`page_size` ≤ 100）；日志表 keyset：`WHERE (created_at, id) < (:t, :id) ORDER BY created_at DESC, id DESC` |
| SQL | 参数化；禁止 `SELECT *`（列变更会破坏 `class_row` 映射）；禁止循环内逐条查询 |
| 自然日窗口 | 按北京时间：`created_at >= date_trunc('day', now() AT TIME ZONE 'Asia/Shanghai') AT TIME ZONE 'Asia/Shanghai'` |
| 状态流转 | 用条件更新保证并发正确：`UPDATE channels SET admin_status='ACTIVE' ... WHERE id=:id AND admin_status IN ('PENDING_VERIFY','DISABLED') AND last_test_ok` |

---

## 6. 一期表设计（评审基线）

> 以下省略 §4.1 公共列，只列业务列。「→」表示逻辑指向。

### 6.1 身份域

**`staff`（ST）本系统人员**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| zr_employee_no | VARCHAR(10) NOT NULL | 工号 ← UCS `login_name`，`^ZR[0-9]{8}$`；有效行唯一 |
| name | VARCHAR(64) NOT NULL | 姓名 |
| status | VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' | `ACTIVE` 在职 / `DISABLED` 停用（同步自 UCS） |
| last_login_at | TIMESTAMPTZ | 最近登录 |

**`identity_bindings`（XB）外部身份绑定**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| staff_id | CHAR(12) NOT NULL | → staff.id；索引 |
| provider | VARCHAR(16) NOT NULL | `UCS` |
| external_id | VARCHAR(64) NOT NULL | UCS 用户 id；`uk (provider, external_id) WHERE deleted IS FALSE` |
| external_login | VARCHAR(64) | UCS 登录名快照 |
| last_synced_at | TIMESTAMPTZ | |

`organizations` / `staff_org_rels` 结构与 CRM 同构，一期可只建表不同步。

### 6.2 渠道域

**`channels`（CH）上游渠道：一个端点 + 一个凭据**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| name | VARCHAR(64) NOT NULL | 有效行唯一 |
| protocol | VARCHAR(32) NOT NULL | `OPENAI_COMPATIBLE` / `AZURE_OPENAI` / `ANTHROPIC` / `GEMINI` / `BEDROCK`；创建后不可改 |
| base_url | VARCHAR(512) NOT NULL | 仅 https（内网白名单除外） |
| secret_ciphertext | BYTEA NOT NULL | AES-256-GCM（nonce‖密文‖tag） |
| secret_key_version | SMALLINT NOT NULL DEFAULT 1 | 加密主密钥版本 |
| secret_fingerprint | VARCHAR(32) NOT NULL | 展示用：`…abcd#1a2b3c4d` |
| admin_status | VARCHAR(16) NOT NULL DEFAULT 'PENDING_VERIFY' | `PENDING_VERIFY` 待验证 / `ACTIVE` 启用 / `DISABLED` 已停用 |
| ever_activated | BOOLEAN NOT NULL DEFAULT FALSE | 启用过则不可回待验证、不可删 |
| billing_mode | VARCHAR(16) | `PREPAID` 预付套餐 / `MONTHLY` 包月 / `PAYG` 按量 |
| timeout_config | JSONB | `{"connect_ms":10000,"first_token_ms":60000,"idle_ms":120000}`，空则用默认 |
| extra_headers | JSONB | 上游附加头（不得含密钥） |
| last_test_at / last_test_ok / last_test_error | TIMESTAMPTZ / BOOLEAN / VARCHAR(2000) | 最近测连结果 |
| balance_snapshot / balance_synced_at | NUMERIC(20,6) / TIMESTAMPTZ | 剩余额度预留（后台任务拉取） |

**`channel_models`（CM）渠道下的上游模型**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| channel_id | CHAR(12) NOT NULL | → channels.id；索引 |
| upstream_model | VARCHAR(128) NOT NULL | 上游模型 / 部署名；`uk (channel_id, upstream_model) WHERE deleted IS FALSE` |
| modality | VARCHAR(16) NOT NULL | `CHAT` / `EMBEDDING` / `AUDIO` |
| capabilities | JSONB NOT NULL DEFAULT '{}' | `{"stream":true,"tools":true,"json_schema":false,"vision":false}` |
| context_window | INTEGER | 上下文长度 |
| is_enabled | BOOLEAN NOT NULL DEFAULT TRUE | 停用规则同渠道 |

运行状态（健康 / 降级 / 熔断）在 Redis，不落此表；探测历史二期按需建表。

### 6.3 模型域

**`model_aliases`（MA）模型别名**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| alias | VARCHAR(64) NOT NULL | 对外模型名，`^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$`；有效行唯一；发布后不可改 |
| display_name | VARCHAR(128) | |
| modality | VARCHAR(16) NOT NULL | `CHAT` / `EMBEDDING` / `AUDIO` |
| required_capabilities | JSONB NOT NULL DEFAULT '{}' | 发布校验用 |
| status | VARCHAR(16) NOT NULL DEFAULT 'DRAFT' | `DRAFT` 草稿 / `PUBLISHED` 已发布 / `DISABLED` 已停用 |
| current_revision_id | CHAR(12) | → model_alias_revisions.id；运行时以此为准 |
| published_at | TIMESTAMPTZ | 最近发布 |
| price_policy_id | CHAR(12) | 二期价格策略，一期为空 |

**`model_upstream_routes`（MR）候选线路（编辑态）**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| alias_id | CHAR(12) NOT NULL | → model_aliases.id；索引 |
| channel_model_id | CHAR(12) NOT NULL | → channel_models.id；索引（停用渠道时反查） |
| priority | SMALLINT NOT NULL DEFAULT 0 | 小者优先 |
| weight | SMALLINT NOT NULL DEFAULT 100 | 同优先级内权重，1–1000 |
| is_enabled | BOOLEAN NOT NULL DEFAULT TRUE | |

**`model_alias_revisions`（MV）发布修订（不可变）**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| alias_id | CHAR(12) NOT NULL | → model_aliases.id |
| revision_no | INTEGER NOT NULL | 别名内递增；`uk (alias_id, revision_no)` |
| candidates | JSONB NOT NULL | 发布时候选快照：`[{"channel_model_id","channel_id","upstream_model","priority","weight"}]` |
| source_revision_id | CHAR(12) | 回滚来源修订 |
| published_by_id / published_at | CHAR(12) / TIMESTAMPTZ NOT NULL | |

回滚 = 以历史修订的 `candidates` 生成新修订并发布，不改旧行。

### 6.4 路由域

**`routing_rules`（RR）限额规则**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| layer | VARCHAR(16) NOT NULL | `GLOBAL_DEFAULT` / `MODEL` / `API` / `SYSTEM` / `MODULE` / `USER` |
| target | JSONB NOT NULL | 结构化标识：`{"alias":"gpt-4o"}`、`{"system_code":"crm","module":"visit_summary"}`、`{"system_code":"crm","user":"ZR00000001"}`；GLOBAL_DEFAULT 为 `{}` |
| target_key | VARCHAR(256) NOT NULL | 由 target 规范化生成的查找键，如 `MODULE:crm:visit_summary` |
| metric | VARCHAR(16) NOT NULL | `RPM` / `TPM` / `REQUESTS` / `TOKENS` / `COST` |
| window_unit | VARCHAR(16) NOT NULL | `MINUTE` / `HOUR` / `DAY` / `MONTH` |
| threshold | NUMERIC(20,4) NOT NULL | `CHECK (threshold > 0)` |
| action | VARCHAR(16) NOT NULL DEFAULT 'REJECT' | `REJECT` / `CIRCUIT_BREAK`（仅 MODEL 层）/ `ALERT` |
| is_enabled | BOOLEAN NOT NULL DEFAULT TRUE | |

约束：`uk (target_key, metric, window_unit) WHERE deleted IS FALSE`；`ck_routing_rules_breaker CHECK (action <> 'CIRCUIT_BREAK' OR layer = 'MODEL')`。

**`routing_kills`（RK）立即关停**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| layer | VARCHAR(16) NOT NULL | `MODEL` / `SYSTEM` / `MODULE` / `USER` / `API_KEY` |
| target / target_key | JSONB / VARCHAR(256) NOT NULL | 同上；`target_key` 索引 |
| reason | VARCHAR(500) NOT NULL | 必填 |
| status | VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' | `ACTIVE` 生效 / `LIFTED` 已解除 |
| expires_at | TIMESTAMPTZ | 为空表示须手动解除 |
| lifted_at / lifted_by_id | TIMESTAMPTZ / CHAR(12) | |

### 6.5 系统对接

**`integrated_systems`（IS）**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| system_code | VARCHAR(32) NOT NULL | `^[a-z][a-z0-9_]{1,31}$`；有效行唯一；创建后不可改 |
| name | VARCHAR(64) NOT NULL | |
| owner_staff_id | CHAR(12) | → staff.id，系统负责人 |
| access_mode | VARCHAR(16) NOT NULL | `SDK_PYTHON` / `SDK_JAVA` / `HTTP` |
| min_sdk_version | VARCHAR(32) | 语义化版本，低于返回 426 |
| required_fields | JSONB NOT NULL DEFAULT '{"module":true,"user":true}' | 接入契约 |
| status | VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' | `ACTIVE` / `DISABLED` |

**`system_modules`（SM，可选）**：`system_code`、`module`、`first_seen_at`、`last_seen_at`、`is_registered`；`uk (system_code, module)`。由 worker 从调用日志聚合 upsert，供下拉与「未登记」标记（30 天无调用不展示）。

### 6.6 API Key

**`api_keys`（AK）**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| name | VARCHAR(64) NOT NULL | |
| key_type | VARCHAR(16) NOT NULL | `MODEL` 模型转发 / `INTERNAL_SERVICE` 内部服务（二期 MCP） |
| owner_type | VARCHAR(16) NOT NULL DEFAULT 'SYSTEM' | `SYSTEM` / `PERSONAL` / `CUSTOMER`（Q1/Q2 待定，先建列） |
| bound_system_id | CHAR(12) | → integrated_systems.id，可空 |
| bound_staff_id | CHAR(12) | → staff.id，个人 Key 必填 |
| key_prefix | VARCHAR(16) NOT NULL | 明文前 12 位，展示与日志 |
| key_hash | CHAR(64) NOT NULL | HMAC-SHA256(pepper, 明文)；**全表唯一**（含已删除行，普通唯一索引） |
| status | VARCHAR(16) NOT NULL DEFAULT 'ACTIVE' | `ACTIVE` / `DISABLED` |
| expires_at | TIMESTAMPTZ | 为空不过期 |
| rpm_override / tpm_override | INTEGER | 覆盖网关默认 RPM/TPM，空则继承 |
| last_used_at | TIMESTAMPTZ | 日志写入器批量回写 |

### 6.7 调用日志

**`model_call_logs`（按月 RANGE 分区，无软删）**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | BIGINT IDENTITY | `PRIMARY KEY (id, created_at)` |
| created_at | TIMESTAMPTZ NOT NULL | 请求到达时间，分区键 |
| request_id | VARCHAR(36) NOT NULL | UUIDv7 |
| finished_at | TIMESTAMPTZ | |
| api_key_id / key_prefix | CHAR(12) / VARCHAR(16) | |
| alias / alias_revision_no | VARCHAR(64) / INTEGER | |
| channel_id / channel_model_id / upstream_model | CHAR(12) / CHAR(12) / VARCHAR(128) | 最终（成功或最后一次）尝试 |
| attempts | JSONB | `[{"channel_model_id","status","http_status","latency_ms","error_code"}]` |
| endpoint | VARCHAR(32) NOT NULL | `chat.completions` / `embeddings` |
| is_stream | BOOLEAN NOT NULL | |
| system_code / module / user_login | VARCHAR(32) / VARCHAR(64) / VARCHAR(64) | 来源字段；未传为 NULL |
| source_missing | VARCHAR(16)[] | 未传字段列表，如 `{module,user}` |
| trace_id / is_retry | VARCHAR(64) / BOOLEAN | |
| sdk_version / client_ip | VARCHAR(32) / INET | |
| attachments / ext | JSONB / JSONB | 附件元数据、扩展字段 |
| status | VARCHAR(24) NOT NULL | `SUCCESS` / `UPSTREAM_ERROR` / `REJECTED_AUTH` / `REJECTED_SOURCE` / `REJECTED_LIMIT` / `REJECTED_KILL` / `CLIENT_ABORTED` / `GATEWAY_ERROR` |
| http_status / error_code / error_message | SMALLINT / VARCHAR(64) / VARCHAR(2000) | 错误信息截断，不含密钥 |
| reject_layer | VARCHAR(16) | 限流 / 关停命中层级 |
| prompt_tokens / completion_tokens / cached_tokens / total_tokens | BIGINT | |
| usage_source | VARCHAR(16) | `UPSTREAM` / `ESTIMATED` / `MISSING`（后两者界面显示「待核对」） |
| latency_ms / ttft_ms | INTEGER | 总耗时 / 首 token |

索引（建在父表，自动下推到分区）：`BRIN (created_at)`、`(system_code, created_at)`、`(api_key_id, created_at)`、`(alias, created_at)`、`(user_login, created_at)`、`(request_id)`、`(trace_id)`。

分区维护：worker 每日预建未来 2 个月分区（命名 `model_call_logs_y2026m12`）；超过保留期（默认 180 天，见技术文档 Q7）的分区 `DETACH PARTITION ... CONCURRENTLY` 后 `DROP`。可用 `pg_partman` 扩展时优先用它，托管库不支持则由 worker 实现。另建 `DEFAULT` 分区兜底，并对其非空告警。

### 6.8 审计

**`admin_operation_logs`（OL，只增不改）**

| 列 | 类型 | 说明 |
| --- | --- | --- |
| staff_id | CHAR(12) NOT NULL | 操作人 |
| action | VARCHAR(64) NOT NULL | 如 `channel.activate`、`model_alias.publish` |
| resource_type / resource_id | VARCHAR(32) / CHAR(12) | |
| before_data / after_data | JSONB | 脱敏；密钥字段只记 `"***changed***"` |
| request_id / client_ip | VARCHAR(36) / INET | |
| created_at | TIMESTAMPTZ NOT NULL DEFAULT now() | |

索引 `(resource_type, resource_id, created_at)`、`(staff_id, created_at)`。与业务写操作在**同一事务**写入。

### 6.9 迁移台账

版本台账由 Alembic 的 **`alembic_version`** 表维护（Alembic 自建，不得手工修改）。procrastinate 的 schema 在其独立分支上迁移（revision id 以 `procrastinate_` 前缀），与业务分支一起 `upgrade heads`。

---

## 7. 迁移规范（Alembic）

> 执行方式与启动自动迁移的完整约定见 [Python公共包与SDK规划](./Python公共包与SDK规划.md) §4.3；本节是写迁移文件时的表结构纪律。

### 7.1 文件

- 目录：`db/migrations/`（`alembic.ini`、`env.py`、`versions/`）。`env.py` 复用 `lunz.db` 的标准配置。
- 命名：`alembic revision --rev-id 0001 -m "identity_and_common"` → `versions/0001_identity_and_common.py`；`rev-id` 四位递增，只增不改。
- 一个文件一个主题。一期建议：`0001` 公共函数 + 身份；`0002` 渠道 / 模型；`0003` 系统 / Key；`0004` 路由；`0005` 调用日志与审计。
- 已发布到共享环境（测试 / 正式）的文件**禁止修改**，只能新增 revision。
- 迁移里用 `op.execute()` 写原生 SQL（DDL 与 COMMENT 是事实源）；`downgrade()` 可写可空，但生产从不执行 downgrade，回滚通过新增迁移实现。

### 7.2 建表模板（`versions/0002_channels_and_models.py` 内）

```python
def upgrade() -> None:
    op.execute("""
CREATE SEQUENCE channels_id_seq;
CREATE TABLE channels (
    id                 CHAR(12)     PRIMARY KEY DEFAULT ('CH' || lpad(nextval('channels_id_seq')::text, 10, '0')),
    name               VARCHAR(64)  NOT NULL,
    protocol           VARCHAR(32)  NOT NULL,
    admin_status       VARCHAR(16)  NOT NULL DEFAULT 'PENDING_VERIFY',
    -- ... 其他业务列 ...
    version            INTEGER      NOT NULL DEFAULT 0,
    created_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    created_by_id      CHAR(12),
    updated_at         TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_by_id      CHAR(12),
    deleted            BOOLEAN      NOT NULL DEFAULT FALSE,
    deleted_at         TIMESTAMPTZ,
    deleted_by_id      CHAR(12),
    CONSTRAINT ck_channels_admin_status CHECK (admin_status IN ('PENDING_VERIFY', 'ACTIVE', 'DISABLED'))
);
ALTER SEQUENCE channels_id_seq OWNED BY channels.id;
CREATE UNIQUE INDEX uk_channels_name ON channels (name) WHERE deleted IS FALSE;
CREATE TRIGGER trg_channels_updated BEFORE UPDATE ON channels
    FOR EACH ROW EXECUTE FUNCTION set_last_update();
CREATE TRIGGER trg_channels_notify AFTER INSERT OR UPDATE ON channels
    FOR EACH ROW EXECUTE FUNCTION notify_config_changed();
COMMENT ON TABLE  channels              IS '上游渠道：一个端点 + 一个凭据';
COMMENT ON COLUMN channels.admin_status IS '管理状态：PENDING_VERIFY 待验证 / ACTIVE 启用 / DISABLED 已停用';
-- 每一列都要 COMMENT
""")
```

### 7.3 变更纪律

1. 执行：应用启动自动 `upgrade heads`（advisory lock 单实例执行，失败进程退出）；本地可用 `alembic upgrade heads` 手工执行。
2. 加列：可空或带常量默认值（PG 11+ 不重写表）；加 `NOT NULL` 分两步（加列回填 → 下一版本加约束）。
3. 大表加索引：`CREATE INDEX CONCURRENTLY`，必须放在 `op.get_context().autocommit_block()` 中执行。
4. **滚动兼容**：发布时新旧版本同时运行，迁移必须向后兼容（先扩后缩：加列 → 双写 → 切读 → 下一版本再删旧列）；不兼容变更先发「兼容旧结构」的版本。
5. 删列 / 改名：先发版本停止读写，下一版本再迁移删除。
6. 生产执行前在测试环境用同量级数据评估锁时长。
7. 规范与已上线结构冲突时，以**已评审迁移**为准，并回写 §9。
8. 迁移 SQL 三个已踩过的坑（0007/0008 实录）：
   - **反斜杠陷阱**：`op.execute("""...""")` 非原始字符串里，SQL 中的 `\'` 会被 Python 当成转义符吞掉反斜杠（迁移文件里写的 `ESCAPE '\'` 实际执行时变成 `ESCAPE ''`，0007 因此导致 `REJECTED\_%` 匹配全落空）——**LIKE 前缀匹配一律用 `starts_with(col, '前缀')`**，禁止在迁移 SQL 里写带反斜杠的转义序列；
   - **多语句陷阱**：含 PL/pgSQL `$$` 块的 SQL 必须逐条 `op.execute`（扩展查询协议不支持多语句里的变量替换），用拆分helper而非整段发送；
   - **部分唯一索引**：`ON CONFLICT (cols)` 无法匹配带 `WHERE` 谓词的唯一索引——防重插用 `INSERT ... SELECT ... WHERE NOT EXISTS`。

---

## 8. 可编程对象（DBFirst）

> 2026-12-15 新增。列表页查询 SQL 下沉数据库，**视图/函数/过程是性能优化的主阵地**：
> 查询条件变多、关联变复杂时，只允许在「迁移里的视图/函数定义」和「仓储层」两处改 SQL，禁止在 service/api 层拼查询。
> 命名与模版对齐 eadm 项目实践（`D:\github\eadm\script\postgres`）。

### 8.1 命名

| 对象 | 规则 | 示例 |
| --- | --- | --- |
| 视图 | `v_<对象>_list`（列表）/ `v_<对象>_<用途>` | `v_channel_list`、`v_call_log_list` |
| 查询函数 | `fn_get<对象>by<入参>`，全小写，总长 ≤ 40 字符 | `fn_getitemsbytype`（按类型取字典项）、`fn_getstatsbysince`（按起始时间取统计） |
| 过程 | `proc_<动词短语>`，全小写，总长 ≤ 40 字符 | `proc_aggregate_logs`、`proc_sync_alarm` |
| 触发器函数 | 语义动词，例外沿用 | `set_last_update`、`notify_config_changed` |
| 临时表 | `tm_<用途>` | `tm_alarmstatus` |

- 函数只做**查询与轻量计算**（`STABLE`/`IMMUTABLE`），不写业务表；写库批处理一律用过程。
- 一个函数一个入参主题；入参超过 3 个时改用 JSONB 单参数并在注释里列字段。
- 过程只允许被 worker / 运维手工 `CALL`，禁止出现在 HTTP 请求路径。

### 8.2 过程模版（强制）

所有 `proc_*` 必须按此模版写：变量定义 → 步骤编号 → 异常捕获 → 耗时与结果落 `sys_procedurelog`。

```sql
-- ============================================================
-- proc_aggregate_logs  调用日志聚合（示例骨架）
-- author: <姓名>   created: 2026-12-15
-- change-log:
--   2026-12-15 姓名  初版：按系统/模块聚合 15 分钟窗口
-- ============================================================
CREATE OR REPLACE PROCEDURE proc_aggregate_logs()
LANGUAGE plpgsql
AS $procedure$
DECLARE
    -- ---- 模版固定变量（不得改名） ----
    sys_starttime  timestamp := clock_timestamp();   -- 过程起始时间（算耗时）
    sys_errcode    varchar(10) := '00000';           -- '00000'=成功；其余为 SQLSTATE
    sys_errmessage varchar(500);                     -- 异常文本
    -- ---- 业务变量（按字母序，写注释） ----
    v_window_start timestamptz;                      -- 聚合窗口起点
BEGIN
    -- 1.0 初始化（截断时间、准备临时表）
    v_window_start := now() - interval '15 minutes';

    -- 2.0 业务步骤：每步编号 + 一句话目的注释
    INSERT INTO module_call_stats (system_code, module, window_start, total, success)
    SELECT system_code, module, v_window_start, count(*), count(*) FILTER (WHERE status = 'SUCCESS')
    FROM model_call_logs
    WHERE created_at >= v_window_start
    GROUP BY system_code, module
    ON CONFLICT (system_code, module, window_start) DO NOTHING;

EXCEPTION WHEN OTHERS THEN
    -- plpgsql 子事务已自动回滚，无需手写 rollback（手写反而报错）
    GET STACKED DIAGNOSTICS sys_errcode = RETURNED_SQLSTATE, sys_errmessage = MESSAGE_TEXT;
END;

-- 3.0 日志记录（成功/失败都写；放 EXCEPTION 块外，保证异常后仍能执行）
INSERT INTO sys_procedurelog (procname, timespan, is_success, errcode, errmessage)
VALUES ('proc_aggregate_logs',
        floor(extract(epoch FROM clock_timestamp() - sys_starttime))::int,
        sys_errcode = '00000',
        CASE WHEN sys_errcode = '00000' THEN NULL ELSE sys_errcode END,
        CASE WHEN sys_errcode = '00000' THEN NULL ELSE sys_errmessage END);
$procedure$;

COMMENT ON PROCEDURE proc_aggregate_logs() IS '调用日志 15 分钟窗口聚合到 module_call_stats';
```

模版纪律：

1. `sys_*` 三个固定变量不得改名、不得省略；业务变量前缀 `v_`。
2. 临时表用 `tm_` 前缀，用完 `DROP TABLE IF EXISTS`（PG 会话结束也会自动清，但显式删防连接池复用残留）。
3. **禁止**在 EXCEPTION 块里写 `rollback`——plpgsql 异常块自动回滚子事务；过程只有在 `CALL` 处于非原子上下文时才允许显式事务控制，本系统一律不用。
4. 日志表 `sys_procedurelog` 记录：过程名/耗时秒/是否成功/错误码/错误文本/时间；失败告警由 worker 侧巡检（二期）。
5. 过程体内步骤用 `-- N.0 目的` 编号注释；大段逻辑变更在头部 change-log 追加一行（日期/姓名/摘要）。
6. 过程与函数必须带 `COMMENT ON`，说明用途与关键口径。

### 8.3 过程日志表（0006 已建）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | BIGINT IDENTITY | 主键 |
| procname | VARCHAR(64) NOT NULL | 过程名 |
| timespan | INTEGER | 耗时秒 |
| is_success | BOOLEAN NOT NULL | 是否成功 |
| errcode | VARCHAR(10) | 失败时 SQLSTATE |
| errmessage | VARCHAR(500) | 失败时错误文本 |
| created_at | TIMESTAMPTZ NOT NULL DEFAULT now() | 执行时间 |

### 8.4 列表查询分层

| 层 | 职责 |
| --- | --- |
| 视图 `v_*` | 固定关联、衍生列（统计/冗余名）、排除逻辑删除；复杂 SQL 只允许在这里优化 |
| 函数 `fn_get*` | 跨分区聚合、取字典等带参查询逻辑 |
| 仓储层 | 只写 `SELECT * FROM v_xx WHERE <动态条件> ORDER BY … LIMIT/OFFSET`；禁止再写 JOIN |
| service/api | 不拼 SQL |

---

## 9. 红线

1. 建物理 `FOREIGN KEY`；用 UCS / 企微 id 作业务关联键。
2. 密钥、Token、API Key 明文、prompt 正文写入任何表。
3. 用 `float` / `money` 存金额；用 PG `ENUM` 类型。
4. 修改已发布迁移；在应用请求路径里执行 DDL；绕过 Alembic 手工改库（紧急修复须登记到 §9 并补迁移对齐）。
5. 未授权对生产库执行迁移或手工改数。
6. 新增任何数据库对象（表/列/视图/视图列/序列/函数/过程/索引）不写中文 COMMENT——`tests/test_db_comments.py` 全量强制，CI 必拦。

---

## 10. 分歧记录

| 日期 | 条目 | 结论 |
| --- | --- | --- |
| 2026-12-14 | 日志表主键由「推荐 CHAR(12)」改为 `BIGINT IDENTITY + PRIMARY KEY (id, created_at)` | 分区表主键必须含分区键；量级与存储考虑 |
| 2026-12-14 | 新增 `channel_models`、`model_alias_revisions`、`admin_operation_logs` | 支撑「上游模型停用」「别名切换与回滚」「后台操作日志」需求 |
| 2026-12-14 | 配置表新增 `version` 乐观锁列 | 管理台多人并发编辑防覆盖 |
| 2026-12-15 | 日志表 `created_at` 索引由 BRIN 改为 `btree(created_at, id)` | keyset 分页 ORDER BY 需可排序索引；BRIN 不支持排序且范围扫可被 btree 覆盖 |
| 2026-12-15 | 删 `idx_sys_dict_items_type`、`idx_model_alias_revisions_alias` 两冗余索引 | 分别被 `uk_sys_dict_items_value(type_code, item_value)`、`uk_model_alias_revisions_no(alias_id, revision_no)` 最左前缀覆盖 |
| 2026-12-15 | `model_upstream_routes` 新增 `uk_model_upstream_routes_pair(alias_id, channel_model_id) WHERE deleted IS FALSE` | 同别名重复候选属数据 bug，库内收口 |
| 2026-12-15 | 视图列备注零遗漏（149 个补齐）+ 序列/alembic 表备注 | 视图列不继承基表备注；注释规则升级为「所有对象」并由测试强制 |
| 2026-12-15 | 再删 `idx_channel_models_channel`、`idx_model_upstream_routes_alias` | 冗余哨兵测试捕获：被同表部分唯一索引最左前缀覆盖，且全部查询路径带 `deleted IS FALSE` 过滤（与索引谓词一致） |
