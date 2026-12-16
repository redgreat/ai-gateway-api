# Python 公共包与 SDK 规划

> 2026-12-14 第三版（已评审）：C1~C4、P1~P5 全部抽成独立包，**本期做**，骨架已建（`lunz-python-commons`）；分发走公司私有制品库（云效 Packages PyPI，§6.6），开发期仍按本地路径 editable 引用；错误码自行维护一套（§2.5）；后台任务选定 **procrastinate**（§4.1）；迁移选定 **Alembic + 启动自动迁移**（§4.3）。  
> 目标：像 Java 侧 `lunz-kernel`、`usercenter-open-api` 等 jar 一样，把 Python 服务的通用能力封装为**独立 pip 包**，业务仓在 `pyproject.toml` / `requirements` 中直接引用。  
> 同时规划业务系统 / 智能体对接 AI 网关的 SDK（`ai-gateway-sdk`，Python + Java），该 SDK 归属本网关系统维护。  
> 来源盘点：`C:\github\CRM\sales-crm-api-service`（Java）、`C:\github\CRM\sales-crm-ai`（Python），只读参考。

---

## 1. 盘点：CRM 里有哪些可复用能力

### 1.1 Java 侧（公司 jar + `salescrm-common`）

| 来源 | 能力 | 实际用法（CRM 代码） | Python 是否需要 |
| --- | --- | --- | --- |
| `lunz-kernel`（公司 jar） | 统一异常体系 `BaseException` / `ValidationException` / `NotFoundDataException` / `PermissionDeniedException` / `InvalidTokenException`，全局异常工具 | 全局异常处理、错误响应 | ✅ 需要错误契约，但**不照搬** Java 错误码，Python 自行维护（§2.5） |
| `usercenter-open-api`（公司 jar） | `UserCenterApi`、`UserInfoExtendVO`：调用户中心查用户 | 人员同步、登录后取用户扩展信息 | ✅ 需要（`lunz-ucs`） |
| `mybatis-plus-pager`（`com.lunz.query`） | `MpPager` / `QueryGroup` / `Rule` / `Sort`：前端传动态查询条件 → MyBatis 条件 | 列表分页与动态筛选 | ⚠️ 只要分页契约；**不做**通用动态查询 DSL（SQL 注入面大、可读性差） |
| `salescrm-common/auth` | `@RequireWidget` + `WidgetAuthorisation`（从 UCS 菜单 JSON 收集按钮 id、判定权限） | 写接口按钮校验 | ✅ 需要（`lunz-ucs`） |
| `salescrm-common/ai/AiHmacSigner` | `SAI-HMAC-SHA256` 服务间签名（key_id、时间戳、nonce、操作人参与签名） | CRM Java ↔ CRM AI 互调 | ✅ 需要（`lunz-signing`），Python 版已在 CRM AI `app/auth.py` |
| `salescrm-common/annotation/RequestLog` + `LogAop` | 方法级入参日志 | 关键接口打印入参 | ✅ 改为 FastAPI 中间件，且**默认不打印入参**（防敏感信息） |
| `salescrm-common/context` | `StaffContext`、`BusinessIdentityContext`、`ProcessingLease`（ThreadLocal） | 当前人员、处理租约 | ✅ 改为 `contextvars`（`lunz-core`） |
| `salescrm-common/util` | `CrmMasks`（手机号 / 微信脱敏）、`DownloadHeaders`（下载文件名编码）、`CsvTexts`、`MobileNumbers` | 列表脱敏、导出 | ✅ 小工具并入 `lunz-core` / `lunz-fastapi` |
| `salescrm-common/wecom` + `NoticeWriter` | 企微配置、站内通知 + 推送偏好 | 通知、日程 | ⚠️ 二期（`lunz-wecom`） |
| `SalescrmOssProperties` + `ResourceServiceImpl` | 附件上传：类型白名单、按类型限大小、文件名清洗、按月分目录、OSS / 本地双模式、签名 URL、撤销、绑定业务对象 | 拜访 / 任务 / 活动附件 | ✅ 需要（`lunz-files`） |
| `AttachmentAccessLog` | 附件访问日志表 | 敏感附件留痕 | ✅ 随 `lunz-files` 提供 DDL 模板 |
| `ProcessingJobRunner` + `ProcessingLease` | 单线程后台任务 + 租约续期 / 未完成释放 | 导出、批处理 | ⚠️ 不自研，用开源任务队列（§4.1） |
| `ListExportService` | CSV 导出（BOM、上限校验、异步任务） | 列表导出 | ⚠️ 只抽 CSV 工具，导出任务归业务 |

### 1.2 Python 侧（`sales-crm-ai/app`）

| 模块 | 行数 | 能力 | 归属建议 |
| --- | --- | --- | --- |
| `config.py` | 751 | YAML + 环境变量覆盖的 Settings | 通用部分 → `lunz-config`；业务配置段留仓内 |
| `logging_config.py` | 75 | 上海时区格式、按天轮转文件、统一 uvicorn 日志 | → `lunz-logging` |
| `errors.py` | 81 | `ApiError` 错误契约 `{"error":{code,message,details}}` | 基类 → `lunz-core`；业务子类留仓内 |
| `util.py` | 66 | UTC 时间、UUID、错误信息脱敏 `redact_error_message` | → `lunz-core` |
| `net_guard.py` | 152 | 出站 SSRF 守卫（禁内网 / 元数据地址、白名单、强制 https） | → `lunz-http` |
| `auth.py` + `persistence/nonces.py` | 158 + 28 | HMAC 签名 / 验签 + nonce 防重放 | → `lunz-signing` |
| `persistence/pool.py` | 46 | psycopg 异步连接池 lifespan | → `lunz-db` |
| `persistence/migrations/__init__.py` | 71 | advisory lock + 台账迁移 | → `lunz-db`（迁移框架改为 Alembic，见 §4.3） |
| `input_limits.py` | 108 | 入参大小 / 深度 / 文本长度上限 | → `lunz-core`（通用部分） |
| `integrations/oss.py` | 96 | 阿里云 OSS + Stub，签名 URL | → `lunz-files[oss]` |
| `integrations/files.py` | 325 | 文件类型识别、文本解码、txt/csv/json/pdf/docx 解析 | → `lunz-files[parse]` |
| `documents/convert.py` + `mineru.py` | 248 + 73 | 文件 → Markdown（MinerU 优先、pypdf 兜底） | → `lunz-files[parse]` |
| `integrations/ocr.py` | 243 | 阿里云 OCR `RecognizeAllText` | ⚠️ 见 §2.3 |
| `integrations/asr.py` / `asr_realtime.py` | 779 + … | 百炼录音识别 / 实时识别 | ⚠️ 见 §2.3，长期走网关 |
| `runtime/run_event_bus.py` | 174 | Redis 通知 + PG 真值的事件唤醒（SSE） | 二期视复用情况 |
| `providers/*`、`runtime/model_audit.py` | — | 直连模型 Provider、usage 审计回调 | **不抽包**：接入网关后由 `ai-gateway-sdk` 替代 |
| `graphs/`、`prompts/`、`capabilities.py` | — | CRM 业务智能体 | 不抽包（业务代码） |

---

## 2. 包目录（✅ 标记的为本期必做）

命名：分发名 `lunz-<名>`，导入名 `lunz.<名>`（PEP 420 命名空间包，各包不放 `lunz/__init__.py`）。体量：S 小 / M 中 / L 大（相对值）。

### 2.1 基础层（无业务、依赖少）

| ID | 包 | 内容 | 主要依赖 | 来源 | 使用方 | 体量 | 建议 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C1 | `lunz-core` | `ApiError` 错误基类与标准子类、通用错误码注册表（§2.5）；`contextvars` 上下文（request_id / staff_id / operator）；UTC / 上海时间工具；脱敏（手机号、微信、密钥、错误信息）；入参上限校验；UUIDv7 | 仅标准库 + pydantic | CRM AI `errors/util/input_limits`；Java `CrmMasks`、`StaffContext` | 所有 Python 服务 | S | ✅ 本期 |
| C2 | `lunz-config` | Settings 基类：YAML 作为低优先级源、**环境变量 > YAML > 默认值**、`env_prefix` / 嵌套分隔符、密钥字段非空校验、`SecretStr` 不入日志 | pydantic-settings、PyYAML | CRM AI `config.py` 通用部分；修正网关现 `config.py` 缺陷 | 所有 Python 服务 | S | ✅ 本期 |
| C3 | `lunz-logging` | JSON 单行日志（上海时区）；自动注入 contextvars 字段；敏感字段过滤器（Authorization、api_key、password…）；uvicorn / access 日志统一；可选按天轮转文件；可选 `[sls]` 阿里云 SLS 直传 Handler | 标准库；`[sls]` → `aliyun-log-python-sdk` | CRM AI `logging_config.py` | 所有 Python 服务 | S | ✅ 本期（见 §3 日志上传方案） |
| C4 | `lunz-http` | httpx `AsyncClient` 工厂（默认超时、连接池、User-Agent）；出站 SSRF 守卫；可重试策略（仅幂等方法 / 指定状态码）；外部错误响应脱敏截断 | httpx | CRM AI `net_guard.py`、各 integration 的重复代码 | 所有出站调用方 | S | ✅ 本期 |

### 2.2 平台集成层

| ID | 包 | 内容 | 主要依赖 | 来源 | 使用方 | 体量 | 建议 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P1 | `lunz-ucs` | 用户中心 / 认证中心 Python 客户端（等价 `usercenter-open-api` + CRM `UcsTokenClient`）：密码换票、刷新、用户信息、应用菜单拉取；JWT 验签（JWKS 缓存、iss / aud / exp）；按钮码提取（等价 `WidgetAuthorisation`）；角色映射；`[fastapi]` 扩展提供 `current_user`、`require_widget` 依赖与登录 / 刷新 / 菜单路由工厂 | httpx、PyJWT[crypto]；`[fastapi]` | CRM Java `AuthController`、`UcsTokenClient`、`CompositeJwtDecoder`、`WidgetAuthorisation` | AI 网关、CRM AI、后续所有 Python 管理后台 | M | ✅ 本期（网关 W1 直接用） |
| P2 | `lunz-signing` | 服务间 `SAI-HMAC-SHA256` 签名 / 验签（与 Java `AiHmacSigner` 字节级兼容，头名前缀可配）；nonce 存储接口 + PG / Redis 实现；httpx Auth 插件（出站自动签名）；FastAPI 验签依赖 | 标准库；`[redis]` `[postgres]` `[fastapi]` | CRM AI `auth.py`、`nonces.py`；Java `AiHmacSigner` | CRM Java ↔ Python 服务、网关内部服务调用 | S | ✅ 本期 |
| P3 | `lunz-db` | psycopg 异步连接池 lifespan；**Alembic 启动自动迁移**（advisory lock、lock_timeout、只升级不降级、含 procrastinate 分支，见 §4.3）与标准 `env.py`；CHAR(12) 前缀发号 SQL 片段；keyset / offset 分页助手；乐观锁更新助手；`[jobs]` procrastinate `App` 工厂；`realpg` 测试夹具（testcontainers） | psycopg[pool]、alembic、SQLAlchemy；`[jobs]` procrastinate；`[test]` testcontainers | CRM AI `pool.py`、`migrations/` | AI 网关、CRM AI | M | ✅ 本期 |
| P4 | `lunz-fastapi` | 应用工厂助手：注册 `ApiError` 全局处理、请求 ID 中间件、请求日志中间件（替代 `@RequestLog`，只记方法 / 路径 / 状态 / 耗时）、`/health` `/ready`（可注册依赖检查，失败不降级）、分页请求 / 响应模型、文件下载响应（等价 `DownloadHeaders`，RFC 5987 文件名）、CSV 流式导出（带 BOM） | fastapi、C1、C3 | CRM AI `api/main.py`、Java `LogAop`、`DownloadHeaders`、`CsvTexts` | 所有 FastAPI 服务 | S | ✅ 本期 |
| P5 | `lunz-files` | **附件管理**：对象存储抽象 `ObjectStorage`（`local` / `oss` / `stub`，put / get / delete / 签名 URL / key 前缀规范化）；上传校验（扩展名白名单、按类型限大小、魔数校验、文件名清洗、按月分目录）；附件元数据模型与生命周期（上传 → 绑定业务对象 → 撤销）；可选 PG 仓储 + `attachments` / `attachment_access_logs` DDL 模板；`[parse]` 文件 → 文本 / Markdown（txt / csv / json / pdf / docx，MinerU 客户端可选） | 核心仅标准库；`[oss]` → `alibabacloud-oss-v2`；`[parse]` → pypdf；`[magic]` → `filetype` | Java `ResourceServiceImpl`、`SalescrmOssProperties`、`AttachmentAccessLog`；CRM AI `oss.py`、`files.py`、`documents/convert.py` | CRM AI、网关（二期正文 / 附件）、后续业务服务 | M | ✅ 本期 |
| P6 | `lunz-wecom` | 企业微信：access_token 缓存、应用消息推送、日程、回调验签解密 | httpx、cryptography | Java `WecomProperties`、`NoticeWriter`、`WecomScheduleCallbackController` | 有通知需求的服务、网关告警 | M | ⏸ 二期 |
| P7 | `lunz-recognition` | OCR（阿里云 RecognizeAllText）、ASR（百炼录音文件 / 实时）统一接口 `OcrClient` / `AsrClient` + Stub | 阿里云 SDK、httpx、websockets | CRM AI `ocr.py`、`asr.py`、`asr_realtime.py` | CRM AI | L | ⚠️ 见 §2.3 |

### 2.3 关于 OCR / ASR 是否抽包

网关产品规划（req1 M03）中「转写」属于多模态别名，二期起应**经 AI 网关调用**，统一计量、限流与凭据保管。因此：

- 短期：CRM AI 继续使用仓内实现，不急于抽包（体量大、供应商细节多、目前只有一个使用方）。
- 中期：网关支持音频 / OCR 资源后，业务方通过 `ai-gateway-sdk` 调用，`lunz-recognition` **不再需要**。
- 若在网关支持之前出现第二个使用方，再抽 P7。

### 2.4 明确不抽包

| 项 | 原因 |
| --- | --- |
| 动态查询 DSL（等价 `mybatis-plus-pager` 的 `QueryGroup` / `Rule`） | 前端拼条件直达 SQL，注入与越权风险高；Python 侧各接口显式声明筛选参数 |
| 模型直连 Provider（CRM AI `providers/`） | 接入网关后统一走 `ai-gateway-sdk` |
| LangGraph 图、提示词、业务实体（CRM `graphs/` `prompts/`） | 业务代码 |
| `CrmIds` 等一两行工具 | 价值低于维护成本 |

### 2.5 错误码规范（自行维护，不对齐 `lunz-kernel`）

Java `lunz-kernel` 是按异常类区分错误（`ValidationException`、`NotFoundDataException` …），返回体与码值由 Java 框架决定，Python 侧无法保证与其逐一对应，也不应被其版本牵制。因此 Python 服务自行维护一套错误码，规则如下：

| 项 | 约定 |
| --- | --- |
| 格式 | `UPPER_SNAKE_CASE`，≤ 64 字符，英文；与 req9 已定的 `SOURCE_FIELD_REQUIRED` 等风格一致 |
| 分层 | **通用码**由 `lunz-core` 定义（下表），所有服务共用；**领域码**由各服务在 `app/error_codes.py` 定义，格式 `<领域>_<原因>`，如 `CHANNEL_NOT_VERIFIED`、`MODEL_ALIAS_IN_USE` |
| 稳定性 | 码值一经发布不改含义、不复用；废弃只标注 `deprecated`，保留至少一个主版本 |
| 登记 | 每个服务的领域码在其文档中维护一张表（码、HTTP 状态、含义、调用方处理建议）；`lunz-core` 提供单测工具检查码值格式与重复 |
| 响应体（管理面 / 服务间） | `{"error": {"code": "NOT_FOUND", "message": "模型别名不存在", "details": {}, "request_id": "..."}}`；`message` 为中文可读文案，调用方**只按 `code` 分支** |
| 响应体（网关调用面） | 保持 OpenAI 形状 `{"error": {"message", "type", "code", "param"}}`，`code` 取本表码值 |
| 与 Java 互通 | 不要求码值一致。Python 调 Java 时由 `lunz-http` 的适配器把 `lunz-kernel` 错误响应转换为本体系的 `ApiError`（需要 Java 侧提供一份错误响应样例）；Java 调 Python 按本规范解析 `error.code` |

`lunz-core` 通用码：

| code | HTTP | 含义 |
| --- | --- | --- |
| `BAD_REQUEST` | 400 | 请求格式错误 |
| `UNAUTHENTICATED` | 401 | 未登录 / 令牌无效 / 签名错误 |
| `FORBIDDEN` | 403 | 无权限（含按钮权限不足） |
| `NOT_FOUND` | 404 | 资源不存在 |
| `CONFLICT` | 409 | 状态冲突 / 乐观锁版本不一致 |
| `PAYLOAD_TOO_LARGE` | 413 | 请求体或文件超限 |
| `VALIDATION_FAILED` | 422 | 字段校验失败，`details.fields` 列出字段与原因 |
| `RATE_LIMITED` | 429 | 限流，带 `Retry-After` |
| `INTERNAL_ERROR` | 500 | 未预期错误（不回显堆栈） |
| `UPSTREAM_ERROR` | 502 | 依赖的外部服务返回错误 |
| `DEPENDENCY_UNAVAILABLE` | 503 | 数据库 / Redis / 用户中心等不可用 |
| `UPSTREAM_TIMEOUT` | 504 | 依赖的外部服务超时 |

---

## 3. 日志上传方案（`lunz-logging`）

| 层次 | 方案 | 说明 |
| --- | --- | --- |
| 应用运行日志（首选） | 应用只输出 **JSON 到 stdout**，K8s 节点上的阿里云 Logtail / LoongCollector 采集到 SLS | 零代码依赖、不阻塞业务、进程崩溃也不丢；`lunz-logging` 负责格式统一与脱敏 |
| 业务事件日志（需保证投递） | `lunz-logging[sls]` 提供基于 `aliyun-log-python-sdk` 的异步批量 Handler / 事件发送器：内存队列 + 批量（条数 / 时间）+ 失败重试 + 本地 spool 文件兜底 + 事件 ID 去重 | 用于网关调用日志投递 SLS（req2 U04）等「不能丢」的场景；**不**用于普通运行日志 |
| 字段规范 | `ts level logger msg request_id trace_id staff_id service env` + 业务字段；时间 ISO 8601 上海时区 | 全公司 Python 服务一致，SLS 建一套索引即可 |
| 脱敏 | 过滤器按键名（`authorization` `password` `secret` `api_key` `token` `prompt`）与值模式（`sk-` 前缀、JWT）替换为 `***` | 默认开启，不可全局关闭 |

---

## 4. 优先复用的开源库（不自研）

| 用途 | 开源库 | 许可 | 用在哪个包 |
| --- | --- | --- | --- |
| JWT / JWKS | PyJWT（`PyJWKClient`） | MIT | `lunz-ucs` |
| 阿里云 SLS | aliyun-log-python-sdk | MIT | `lunz-logging[sls]` |
| 阿里云 OSS | alibabacloud-oss-v2（新版）或 oss2 | Apache-2.0 / MIT | `lunz-files[oss]` |
| 文件类型魔数识别 | filetype | MIT | `lunz-files[magic]` |
| 文件 → Markdown | pypdf；可评估 Microsoft **MarkItDown**（pdf / docx / xlsx / pptx → Markdown） | BSD / MIT | `lunz-files[parse]` |
| 后台任务队列（替代 `ProcessingJobRunner`） | **procrastinate[alembic]**（见 §4.1） | MIT | `lunz-db[jobs]` 封装连接池集成，业务直接用 |
| 数据库迁移 | **Alembic**（`op.execute()` 写原生 SQL）+ SQLAlchemy | MIT | `lunz-db` 封装启动自动迁移（§4.3） |
| UUIDv7 | uuid-utils | MIT | `lunz-core`（Python 3.12 标准库尚无） |
| 冻结时间测试 | time-machine | MIT | 限流窗口、过期测试 |
| 测试数据库 | testcontainers-python | Apache-2.0 | `lunz-db[test]` |
| OpenAI 协议客户端 | openai-python / openai-java 官方 SDK | Apache-2.0 | `ai-gateway-sdk` 底座 |

新增依赖选发布满 7 天的稳定版本；公共包对第三方依赖只写**有上界的区间**（如 `httpx>=0.28,<1`），由使用方的锁文件锁定具体版本。

### 4.1 后台任务：选定 procrastinate

对比后**选定 procrastinate**（2026-12-14 评审决定），作为公司 Python 服务统一的后台任务方案；Celery 不再引入。

| 维度 | procrastinate（PostgreSQL）✅ | Celery（+ Redis） |
| --- | --- | --- |
| asyncio | 原生 async，直接复用 psycopg 连接池 | 截至 2026-11 官方仍不支持原生 `async def` 任务 |
| 与业务事务一致 | 可在同一 PG 事务内入队，业务写入回滚任务也不会产生 | 只能事务提交后再发，否则会出现数据与任务不一致 |
| 基础设施 | 只需 PostgreSQL | Redis 或 RabbitMQ |
| 周期任务 | `@app.periodic(cron=...)`，支持第 6 列秒级；多 worker 由数据库保证每个周期只投递一次，高可用 | Beat 全局只能一个实例 |
| 可靠性 | 基于行锁；worker 崩溃后用「重试卡住任务」机制回收 | 依赖 `acks_late` + `visibility_timeout`，长任务易重复投递 |
| 迁移 | 提供 `procrastinate[alembic]`，以独立 Alembic 分支（`procrastinate`）随业务迁移一起 `upgrade heads` | — |
| 成熟度 | 社区较小，吞吐受 PG 限制（内部业务量足够） | 最成熟，监控生态最好 |

**使用约定**

1. 版本：`procrastinate[alembic]>=3.12,<4`；要求 Python ≥ 3.11（因此公共包与服务统一 ≥ 3.12）。
2. 封装：`lunz-db[jobs]` 提供 `create_job_app()`（基于 `PsycopgConnector`，复用服务的连接池配置）；业务仓在 `app/workers/tasks.py` 声明任务，**不在公共包里写业务任务**。
3. 表结构：procrastinate 的表通过其 Alembic 分支随服务启动自动迁移（§4.3），禁止手工执行它的 SQL。
4. 入队：业务写库与 `defer_async` 放在同一事务；需要去重的任务使用 `queueing_lock`，需要串行的使用 `lock`。
5. 重试：每个任务显式配置 `retry`（次数 + 指数退避）；任务必须幂等。
6. 周期任务：统一用 `@app.periodic`，cron 按 UTC 计算，涉及北京时间的传 `tzinfo="Asia/Shanghai"`。
7. 运维：worker 以 `AIGW_ROLE=worker` 启动；定期清理已完成任务（procrastinate 自带清理任务，配置为周期任务）；监控「待执行 / 失败 / 卡住」任务数量。
8. 秒级、对时延敏感的循环（如网关渠道探测）也可以用 6 列 cron；若队列积压会影响探测及时性，探测使用独立队列。

### 4.2 Python 服务常用依赖清单（标准栈）

新服务按此选型，不另起炉灶；版本区间以网关 `pyproject.toml` 为准，所有项目在 `pyproject.toml` 中设置 `[tool.uv] exclude-newer = "7 days"`，由 uv 强制「只用发布满 7 天的版本」。

| 类别 | 包 | 用途 / 备注 |
| --- | --- | --- |
| Web | `fastapi`、`uvicorn[standard]` | `standard` 带 uvloop / httptools / websockets |
| 校验 / 配置 | `pydantic`、`pydantic-settings`、`PyYAML` | 经 `lunz-config` 使用 |
| 数据库 | `psycopg[binary,pool]` | 业务 SQL 直接写，不用 ORM |
| 迁移 | `alembic` + `SQLAlchemy` | SQLAlchemy **只供 Alembic 使用**（连接与 `op.*`），业务代码不用 ORM / Core 查询；经 `lunz-db` 启动时自动迁移 |
| 后台任务 | `procrastinate[alembic]` | §4.1 |
| 缓存 / 限流 | `redis[hiredis]` | `redis.asyncio`；hiredis 加速解析 |
| 出站 HTTP | `httpx`、`tenacity` | 经 `lunz-http` 使用 |
| 安全 | `PyJWT[crypto]`、`cryptography` | JWT 验签；AES-GCM、HMAC |
| ID | `uuid-utils` | UUIDv7（Python 3.12 标准库尚无） |
| 可观测 | `prometheus-client`；可选 `opentelemetry-*` | `/metrics`；链路追踪二期 |
| 文件 | `python-multipart`、`filetype`、`pypdf`、`alibabacloud-oss-v2` | 经 `lunz-files` 使用 |
| 日志投递 | `aliyun-log-python-sdk` | 经 `lunz-logging[sls]` 使用 |
| 网关专用 | `litellm`（锁补丁版本）、`tiktoken` | 上游协议适配、Token 估算 |
| 测试 | `pytest`、`pytest-asyncio`、`pytest-cov`、`respx`、`testcontainers[postgres,redis]`、`time-machine` | `respx` 模拟 httpx；`time-machine` 冻结时间（限流窗口、过期测试） |
| 质量 | `ruff`、`mypy`、`types-PyYAML` | lint + format + 类型检查 |
| 依赖管理 | `uv` | `uv.lock` 入库；镜像用 `uv export` 导出的 `requirements.lock` |

不引入：Celery、Django、SQLAlchemy ORM 业务模型、`requests`（同步）、`loguru` / `structlog`（日志统一走 `lunz-logging`）。

### 4.3 数据库迁移：Alembic + 启动自动迁移

| 项 | 约定 |
| --- | --- |
| 工具 | Alembic（Python 生态最常用的迁移工具），版本台账表 `alembic_version` |
| 写法 | 迁移文件中用 `op.execute()` 写**原生 SQL**（DDL 与 COMMENT 仍是事实源，遵守数据库规范）；不使用 autogenerate（没有 ORM 模型） |
| 命名 | `alembic revision --rev-id 0001 -m "identity_and_common"` → `versions/0001_identity_and_common.py`；`rev-id` 四位递增 |
| 分支 | 业务分支 + procrastinate 分支（`version_locations` 加 `procrastinate.contrib.alembic:versions`），统一 `upgrade heads` |
| 启动自动迁移 | 应用（api / worker）启动时、对外服务前调用 `lunz.db.migrate.upgrade_on_startup()`：取 `pg_advisory_lock` → 设置 `lock_timeout` / `statement_timeout` → `upgrade heads` → 释放锁；多副本同时启动只有一个执行，其余等待后发现已是最新直接继续 |
| 失败处理 | 迁移失败则进程退出（非零码），K8s 重启并告警；**不降级**为跳过迁移继续服务 |
| 只升级 | 启动流程只执行 `upgrade`，从不 `downgrade`；回滚通过新增迁移实现 |
| 版本校验 | 迁移完成后校验库版本 == 代码中的 heads；库版本**高于**代码（旧镜像回滚到新库）时拒绝启动并提示 |
| 开关 | `database.auto_migrate`（默认 `true`）；特殊场景（如 DBA 要求人工执行）可关闭，此时启动只做版本校验 |
| 兼容性 | 滚动发布时新旧版本会同时运行，迁移必须**向后兼容**（先扩后缩：加列 → 双写 → 切读 → 下一版本再删旧列） |
| 命令行 | `alembic upgrade heads` / `alembic current` / `alembic history` 仍可手工使用，便于本地与排障 |

---

## 5. AI 网关 SDK（`ai-gateway-sdk`，归属本系统）

### 5.1 定位

- 业务系统（Python / Java）和内部智能体调用 AI 网关的**唯一推荐方式**，负责：鉴权、来源字段（`X-GW-*`）、trace_id、附件元数据、扩展字段、错误码映射、SDK 版本上报。
- 协议遵循 req9：OpenAI 兼容 + Header 承载来源字段；SDK **不自造协议**，基于官方 OpenAI SDK 封装，业务代码写法与官方 SDK 一致。
- 与网关同一套系统维护：同级仓库 `D:\github\ai-gateway\ai-gateway-sdk`（**骨架已建**），内含 `python/` 与 `java/`，主版本号同步发布（req9 §六）。网关每次改动 `X-GW-*` 或错误码，须同步 SDK 与契约测试。

### 5.2 Python 包

| 项 | 约定 |
| --- | --- |
| 分发 / 导入 | `ai-gateway-sdk` / `ai_gateway`（req9 已定包名） |
| Python 版本 | **≥ 3.10**。req9 写的是 3.9，但官方 `openai` 3.x 起要求 3.10（2.x 最后支持 3.9），且 Python 3.9 已于 2025-10 停止维护；需产品同步修改 req9（见 §8 D7） |
| 依赖 | `openai>=3,<4`（底座，以 2026-12 最新 3.68 为基准）；`httpx`；可选 `[langchain]` → `langchain-openai` |
| 发布 | 一期按 Git 标签引用（§6.4），SemVer |

接口草案：

```python
from ai_gateway import Client, AsyncClient, Attachment, GatewayError

client = Client(
    base_url="https://ai-gw.example/v1",
    api_key=os.environ["AIGW_API_KEY"],
    system="crm",                 # X-GW-System，初始化固定
    module="visit_summary",       # 默认模块，可被 scope 覆盖
)

with client.scope(module="daily_report", user="ZR00000001"):
    resp = client.chat.completions.create(
        model="qwen-max",
        messages=[...],
        attachments=[Attachment(name="a.pdf", type="application/pdf", size=1024, ref="oss://...")],
        ext={"biz_id": "OP0000000123"},
    )
    print(resp.choices[0].message.content, resp.request_id)

for chunk in client.chat.completions.create(model="qwen-max", messages=[...], stream=True):
    ...
```

实现要点：

1. `Client` 组合官方 `openai.OpenAI`（不继承私有实现），`chat` / `embeddings` / `models` 透传官方资源对象；额外参数 `attachments`、`ext` 在 SDK 层转为 `extra_headers`，不进入请求 body。
2. `scope()` 基于 `contextvars`：同步、asyncio、线程池（提供 `ai_gateway.wrap_executor`）下都正确传递；嵌套 scope 内层覆盖外层。
3. 通过 httpx `event_hooks` 在**每次发送**时注入 `X-GW-*`：未传 `trace_id` 时生成 UUID；官方 SDK 自动重试时复用同一请求头，满足 req9「重试沿用同一 trace_id」。**SDK 默认 `max_retries=0` 不自动重试**（2026-12 拍板）：网关 429 窗口为分钟/日/月，秒级退避不可能成功且每次重试消耗额度；网关侧已对上游做候选故障转移，SDK 层重试是重复语义。调用方显式开启需知悉其对 429/熔断同样生效。
4. 本地校验（req9 §三）：字段格式、附件 ≤ 20 项、Header 总长 ≤ 4KB、扩展字段 ≤ 16 项；不合规直接抛 `GatewayError(code="SOURCE_FORMAT_INVALID")`，不发请求。
5. 错误映射：把网关返回的 `error.code`（`SOURCE_FIELD_REQUIRED`、`rate_limited`、`killed`、`SDK_VERSION_TOO_OLD` …）转为 `GatewayError` 子类，保留 `request_id`、`retry_after`。
6. 响应附带 `request_id`（取响应头 `X-Request-Id`），便于业务日志关联。
7. 自动上报 `X-GW-SDK-Version: python/<版本>`。
8. 不记录、不缓存 API Key 与请求正文；SDK 自身日志只到 DEBUG 且已脱敏。

### 5.3 Java 包

| 项 | 约定 |
| --- | --- |
| 坐标 | `com.lunz:ai-gateway-sdk`（req9） |
| Java 版本 | ≥ 8 |
| 底座 | 官方 `openai-java`（支持 Java 8）；不用 Spring AI（要求 Java 17+） |
| 发布 | 公司云效 Maven 仓库（与现 `repo.rdc.aliyun.com` 相同） |
| 上下文 | `ThreadLocal` scope（`try (Scope s = client.scope().module(..).user(..).open())`）+ `wrapExecutor` 工具 |
| 可选 | `ai-gateway-sdk-spring-boot-starter`：读取 `aigw.*` 配置自动装配 `GatewayClient`，并从 CRM `StaffContext` 自动填充使用人 |

### 5.4 智能体与框架对接方式

| 场景 | 推荐方式 |
| --- | --- |
| LangChain / LangGraph（如 CRM AI） | `ai_gateway.langchain.chat_model(alias="qwen-max", ...)` 返回配置好 `base_url`、`default_headers` 的 `ChatOpenAI`；scope 内调用自动带模块 / 使用人。CRM AI 的 `providers/registry.py` 简化为「别名 → 网关」，`model_audit` 的 usage 统计由网关调用日志替代 |
| OpenAI Agents SDK / LlamaIndex / 其他支持 OpenAI 协议的框架 | 用 `client.openai`（暴露底层官方客户端）或直接设置 `base_url` + `default_headers`；SDK 提供 `ai_gateway.headers(system=..., module=..., user=...)` 生成头字典 |
| 个人智能体工具（Codex、WorkBuddy、Cursor 等） | 不需要 SDK：配置自定义 OpenAI 端点 = 网关地址、Key = 个人 Key（req2 U07） |
| Dify / 低代码平台 | 作为「OpenAI 兼容模型供应商」接入网关；来源字段若平台不支持自定义头，则只按 Key 计量（req9：HTTP 直连不做来源校验） |
| MCP（二期：GitMCP / DBMCP / 业务系统 MCP） | 网关以 MCP Streamable HTTP 对外；SDK 提供 `ai_gateway.mcp.client_headers(...)` / Java 同名方法，供官方 `mcp` Python SDK 或 Java MCP SDK 建连时带内部服务 Key 与来源字段。二期细化 |

### 5.5 SDK 质量要求

- 契约测试：SDK 仓内用网关的 OpenAPI + `X-GW-*` 规范生成用例；网关 CI 对 SDK 最新版跑一次端到端冒烟（mock 上游）。
- 兼容矩阵：Python 3.10 / 3.13；Java 8 / 17；`openai` SDK 最低与最新各一档。
- 网关声明每个 SDK 主版本的最低可用版本，低于返回 426（req9）。

---

## 6. 仓库、构建与分发

### 6.1 单独建仓还是放在网关仓？

**结论：公共包单独建一个仓（monorepo，内含 9 个包）；SDK 用已建的 `ai-gateway-sdk` 仓。都不放进 `ai-gateway-api`。**

| 方案 | 优点 | 问题 |
| --- | --- | --- |
| 放在 `ai-gateway-api` 仓内，直接发布 | 一期改动最快 | CRM AI 等其他服务要依赖「网关仓」，耦合到网关的分支、权限与发布节奏；网关镜像构建会带上无关代码；公共包的评审人只能是网关组 |
| **单独 `lunz-python-commons` 仓（uv workspace）** | 归属清晰、独立版本与标签、任何服务都能引用；网关仓保持纯业务 | 多一个仓；一期需要跨仓联调（用本地路径依赖解决，见 §6.4） |
| 每个包一个仓 | 隔离最彻底 | 9 个仓的 CI、版本、跨包改动成本过高 |

建议路径：`D:\github\ai-gateway\lunz-python-commons`（一期与网关放同一目录便于联调；迁 GitLab 时放到平台组下）。

### 6.2 仓库布局

```text
D:\github\ai-gateway\
├── ai-gateway-api\               # 网关后端：依赖 lunz-* 包
├── ai-gateway-ui\
├── ai-gateway-sdk\               # 已建：python/ + java/
└── lunz-python-commons\          # ✅ 骨架已建（2026-12-14）：uv workspace + 9 个包，9 条冒烟测试通过
    ├── pyproject.toml            # workspace 根，不发布
    ├── packages\
    │   ├── lunz-core\  { pyproject.toml, src/lunz/core/, tests/, README.md, CHANGELOG.md }
    │   ├── lunz-config\  lunz-logging\  lunz-http\
    │   └── lunz-ucs\  lunz-signing\  lunz-db\  lunz-fastapi\  lunz-files\
    ├── AGENTS.md  README.md
    └── Jenkinsfile               # lint + mypy + pytest；一期不发布
```

包间依赖（单向）：

```text
lunz-core ◄── lunz-config / lunz-logging / lunz-http
                 ▲
lunz-ucs ── lunz-http, lunz-core      lunz-signing ── lunz-core
lunz-db  ── lunz-core                 lunz-files   ── lunz-core (+ lunz-http 可选)
lunz-fastapi ── lunz-core, lunz-logging
```

### 6.3 包工程约定

| 项 | 约定 |
| --- | --- |
| 构建 | hatchling 后端；`uv build --package lunz-ucs` 产出 wheel + sdist |
| Python 版本 | ≥ 3.12（网关运行态 3.13；procrastinate 要求 ≥ 3.11，公共包保持下限兼容） |
| 类型 | 每个包带 `py.typed`，公开 API 完整注解，`mypy --strict` 通过 |
| 依赖 | 核心依赖最少化，可选能力放 extras；第三方只写有上界区间，不写 `==`；包间依赖写同主版本区间（如 `lunz-core>=0.1,<0.2`） |
| 公开 API | 只从包顶层 `__init__.py` 导出；下划线模块为内部实现，不承诺兼容 |
| 版本 | SemVer，各包独立版本；`0.x` 期间次版本可破坏兼容，`1.0` 后破坏性变更只进主版本，并保留至少一个次版本的 `DeprecationWarning` |
| 变更记录 | 每包 `CHANGELOG.md`，打标签前必须更新 |
| 测试 | 每包覆盖率 ≥ 80%；需要 PG / Redis 的用 testcontainers 并加标记 |
| 文档 | 包内 `README.md`：安装、最小示例、配置项、错误码 |
| 标签 | `<包名>-v<版本>`，如 `lunz-ucs-v0.1.0`；禁止移动或删除已推送标签 |

### 6.4 一期分发方式（不发制品库）

**开发期（同机联调）**：网关仓用本地路径可编辑依赖，改公共包立即生效。

```toml
# ai-gateway-api/pyproject.toml
[project]
dependencies = ["lunz-core", "lunz-config", "lunz-logging", "lunz-http", "lunz-ucs[fastapi]", "lunz-db", "lunz-fastapi"]

[tool.uv.sources]
lunz-core    = { path = "../lunz-python-commons/packages/lunz-core", editable = true }
lunz-ucs     = { path = "../lunz-python-commons/packages/lunz-ucs", editable = true }
# ……其余同理
```

**测试 / 正式镜像**：改为按 Git 标签引用，锁文件记录具体提交。

```toml
[tool.uv.sources]
lunz-core = { git = "https://<git 地址>/lunz-python-commons.git", tag = "lunz-core-v0.1.0", subdirectory = "packages/lunz-core" }
lunz-ucs  = { git = "https://<git 地址>/lunz-python-commons.git", tag = "lunz-ucs-v0.1.0",  subdirectory = "packages/lunz-ucs" }
```

pip / requirements 等价写法：

```text
lunz-core @ git+https://<git 地址>/lunz-python-commons.git@lunz-core-v0.1.0#subdirectory=packages/lunz-core
lunz-ucs[fastapi] @ git+https://<git 地址>/lunz-python-commons.git@lunz-ucs-v0.1.0#subdirectory=packages/lunz-ucs
```

注意事项：

1. **间接依赖要显式列出**：`[tool.uv.sources]` 只对使用方自己的 `pyproject.toml` 生效，`lunz-ucs` 依赖的 `lunz-core`、`lunz-http` 也必须在使用方的 sources 中写明 Git 地址，否则会去公共 PyPI 找同名包（存在被抢注的风险）。
2. **镜像构建取代码的凭据**：Dockerfile 用 BuildKit `RUN --mount=type=secret` 或 `--mount=type=ssh` 拉私有仓，**不用** `ARG` / `ENV` 传 token（会残留在镜像层）；Jenkins 凭据单独配置。
3. 一期 CI 只跑检查与测试，不产出发布物。

### 6.5 后续发布（一期后再定）

- 公共 PyPI 发布等于**开源**：`lunz-*` 中的用户中心对接、服务间签名等属于公司内部实现细节，**建议不发公网**，改为公司私有制品库。
- `ai-gateway-sdk` 若要给外部客户使用，可以考虑发公网 PyPI / Maven Central；发布前须：去除内部地址与默认值、确认许可证、完成安全评审、抢先注册包名。
- 无论哪种发布方式，都要先在公共 PyPI 确认 / 占位 `lunz-*`、`ai-gateway-sdk` 名称，防依赖混淆。

### 6.6 制品库发布（云效 Packages PyPI，已定）

制品库选型：**阿里云云效 Packages**（Maven 仓库已在用，`~/.m2/settings.xml` 的 `repo-snapshot`/`repo-release` 同企业实例下新建 PyPI 仓库即可；不自建）。

**仓库**（已建好，2026-12 实测可用）：云效 Packages → PyPI 类型，`repo-snapshot` / `repo-release` 两仓，推送端点 `https://packages.aliyun.com/657c01688563d7a716332d5d/pypi/repo-*`。

**版本不可覆盖**：云效 PyPI 仓对同版本号**禁止重复上传**（返回 `409 version conflict`），snapshot 仓同样如此。迭代开发版必须递增 `.devN`（`0.1.0.dev0` → `dev1`…）；确需重发同版本只能在控制台删除后重传。

**自动发布（CI 标签触发，已就绪）**：两仓各有 `.gitlab-ci.yml`，推送标签即触发对应包发布：

```bash
cd lunz-python-commons
git tag lunz-db-v0.1.0.dev1 && git push origin lunz-db-v0.1.0.dev1   # 只发 lunz-db
cd ../ai-gateway-sdk
git tag ai-gateway-sdk-v0.1.0.dev1 && git push origin ai-gateway-sdk-v0.1.0.dev1
```

CI 凭据在 GitLab 项目 **Settings → CI/CD → Variables** 配置 Masked 变量 `LUNZ_PYPI_USERNAME` / `LUNZ_PYPI_PASSWORD`；仓库地址写在各仓 `.gitlab-ci.yml` 的 `variables` 里（非密信息）。

**发布脚本**（已就绪）：

| 仓 | 脚本 | 覆盖包 |
| --- | --- | --- |
| `lunz-python-commons` | `scripts/publish.py` | 9 个 `lunz-*` 包（`--packages` 可选子集、`--dry-run`、`--skip-build`） |
| `ai-gateway-sdk` | `scripts/publish.py` | `ai-gateway-sdk`（Python；`java/` 目前仅 README 占位，无 jar 需发） |

环境变量契约（两脚本一致，凭据只走环境变量不进仓）：

```bash
# 双仓模式（推荐）：按 PEP 440 版本自动路由——dev/a/b/rc → snapshot，正式版 → release
export LUNZ_PYPI_SNAPSHOT_URL="https://packages.aliyun.com/<id>/pypi/repo-snapshot"
export LUNZ_PYPI_RELEASE_URL="https://packages.aliyun.com/<id>/pypi/repo-release"
# 单仓模式（兼容）：所有版本发同一仓库
# export LUNZ_PYPI_URL="https://packages.aliyun.com/<id>/pypi/repo-xxx"
export LUNZ_PYPI_PASSWORD="<仓库访问令牌>"                              # 控制台生成
export LUNZ_PYPI_USERNAME="__token__"                                  # 默认值，一般不用改
# 可选：上传前查重（simple 索引地址，双仓各配各的）
# export LUNZ_PYPI_SNAPSHOT_INDEX_URL="https://packages.aliyun.com/<id>/pypi/repo-snapshot/simple/"
# export LUNZ_PYPI_RELEASE_INDEX_URL="https://packages.aliyun.com/<id>/pypi/repo-release/simple/"
```

```bash
cd lunz-python-commons && uv run python scripts/publish.py --dry-run   # 先验证构建
cd lunz-python-commons && uv run python scripts/publish.py             # 全量发布（wheel+sdist）
cd ai-gateway-sdk && uv run python scripts/publish.py                  # SDK 发布
```

**消费侧**（镜像/CI）：`pip install --index-url "https://<user>:<pass>@packages.aliyun.com/<id>/pypi/repo-xxx/simple" lunz-core==0.1.0.dev0`；Dockerfile 凭据用 BuildKit secret 或 pip.conf 挂载，**不写进镜像层**。Jenkins 凭据单独配置（Username/Password 类型）。

**Java 侧**：`ai-gateway-sdk/java` 待建时直接用现有 `repo-snapshot`/`repo-release` Maven 仓（凭据已在开发机 `~/.m2/settings.xml`；Jenkins 需把同一账号配为凭据）。

---

## 7. 落地节奏（一期）

| 阶段 | 内容 | 对应网关工作包 |
| --- | --- | --- |
| 第 1 步 | ✅ 已完成：建 `lunz-python-commons` 仓骨架（workspace、9 个空包、包间依赖、ruff/mypy/pytest 全绿）；下一步：网关仓改为本地路径依赖 | W0-1 / W0-8 |
| 第 2 步 | `lunz-core` `lunz-config` `lunz-logging` `lunz-http` `lunz-fastapi` `lunz-db`（网关脚手架、配置修复、迁移器直接基于它们） | W0-1 / W0-2 / W0-6 |
| 第 3 步 | `lunz-ucs`（网关登录 / 菜单 / 按钮权限直接基于它） | W1-1 ~ W1-4 |
| 第 4 步 | `ai-gateway-sdk` Python 0.1（来源字段、scope、错误映射、LangChain 工厂） | W3-4 / W4-1 |
| 第 5 步 | `lunz-signing` `lunz-files`（网关一期非关键路径，与 W2/W3 并行） | — |
| 收口 | 各包打 `v0.1.0` 标签；网关镜像切换为 Git 标签依赖并通过测试环境发布 | W4-3 |

风险：9 个包 + SDK 与网关主线并行，工作量明显增加。若进度吃紧，**按以下顺序后移**，不影响网关一期验收：`lunz-files` → `lunz-signing` → SDK 的 LangChain 扩展 → Java SDK（本就不在一期）。被后移的包在网关仓内不得另写一份临时实现。

---

## 8. 待确认

| # | 问题 | 状态 / 建议 |
| --- | --- | --- |
| D1 | 纳入本期的包 | ✅ 已定：C1~C4、P1~P5 |
| D2 | 公共包是否单独建仓 | ✅ 已定：单独 `lunz-python-commons`（§6.1），骨架已建；后续用户建仓挂 Git 后改 remote |
| D3 | 一期是否发布制品库 | ✅ 已定：发公司私有库（云效 Packages PyPI），公网 PyPI 不发（§6.5/§6.6） |
| D4 | `ai-gateway-sdk` 是否与网关同一 Git 组 / 同一发布节奏 | ✅ 已建仓骨架；主版本跟随网关协议版本 |
| D5 | 错误码是否与 Java `lunz-kernel` 统一 | ✅ 已定：自行维护（§2.5），与 Java 通过适配器互通 |
| D6 | 服务间签名头前缀沿用 `X-SAI-*` 还是改为通用 `X-LZ-*` | 包内可配置，默认保持 `X-SAI-*` 以兼容 CRM |
| D7 | SDK 最低 Python 版本由 3.9 改为 3.10 | 需产品同步修改 req9（§5.2） |
| D8 | 后台任务方案 | ✅ 已定：公司统一 **procrastinate**（PostgreSQL，§4.1）；不引 Celery |
| D9 | 数据库迁移方案 | ✅ 已定：Alembic + 启动自动迁移（§4.3）；SQLAlchemy 只供 Alembic 使用，业务 SQL 不用 ORM |
