# Python 后端开发规范（ai-gateway-api）

> 2026-12-14 第二版；2026-12-18 第三版：对齐实际目录与接口命名（原四件套示例名与仓库不符）、补附件 OSS 归档/下载规范、导入与路由声明约定。强制约束，写代码前必读。  
> 配套：[PostgreSQL数据库规范](./PostgreSQL数据库规范.md)、[Python公共包与SDK规划](./Python公共包与SDK规划.md)。  
> 工程习惯对齐 `sales-crm-ai` 的 `docs/前后端开发规范.md` §2，按网关场景裁剪；第二版新增调用面目录、工具链、异步与资源管理、测试分层。

## 0. 仓库边界

| 路径 | 职责 |
| --- | --- |
| `app/` | 运行时代码 |
| `db/migrations/` | DDL 迁移（事实源） |
| `conf/` | 非密钥配置；示例用 `.example` |
| `scripts/` | 启动、迁移、运维脚本 |
| `tests/` | pytest |
| `docs/` | 开发规范与过程知识库 |
| `Jenkinsfile` / `Dockerfile` | CI 镜像 |

**禁止**把 `ai-gateway-ui` 源码放进本仓。跨仓改动先改 OpenAPI 契约并写清影响面。

---

## 1. 目录与分层

```text
ai-gateway-api/
├── pyproject.toml / uv.lock / requirements.lock
├── conf/
├── db/migrations/        # Alembic：alembic.ini、env.py、versions/（DDL 事实源）
├── scripts/              # start.py（AIGW_ROLE=api|worker）、build_dist.py
├── tests/  docs/
└── app/
    ├── config.py              # Settings 唯一入口
    ├── main.py                # create_app + lifespan（探针注册、客户端/连接池装配）
    ├── worker_main.py         # procrastinate worker 入口
    ├── errors.py / error_codes.py  # 管理面 ApiError 体系
    ├── crypto.py              # 渠道密钥加解密、API Key 哈希
    ├── api/
    │   ├── deps.py            # 依赖注入：UCS 安全链、require_widget、连接
    │   ├── schemas/           # 管理面响应 Pydantic 模型（按域一文件）；请求模型复杂/复用也放这里
    │   └── routes/            # auth / admin_auth / <域> / ucs_proxy / invoke（按资源域一文件）
    ├── gateway/               # 调用面热路径：pipeline / key_auth / source_fields / attachments / ratelimit / selector / breaker / executor / sink
    ├── runtime/               # 进程内配置快照 + LISTEN/NOTIFY 刷新
    ├── services/              # 管理面领域服务（事务边界）；外部系统适配放这里（如 ucs_user.py 用户中心用户详情）
    ├── repositories/          # SQL，参数化
    ├── domain/                # 枚举、状态机、纯函数（无 I/O）
    └── workers/               # probe / partitions / modules / alerts 等 procrastinate 任务
```

### 1.1 依赖方向（单向）

```text
api/routes ──► services ──► repositories ──► persistence
    │             │
    │             └──► integrations / domain
    └──► gateway ──► runtime / integrations.upstream / persistence(Redis)
横切：config、errors、context、auth、logging_config
```

- `routes` 不写 SQL、不直连 httpx；只做参数校验、鉴权依赖、调 service / gateway、映射响应。
  - 存量例外：`call_logs.py`、`stats.py` 仍直连 repository，`monitor.py` 在路由层做进程探活（历史形态），新增接口一律走 service，不扩大例外。
  - 路由里不重复实现外部适配逻辑：UCS API 根解析等公共 helper 统一引用 `services/ucs_user.py`（如 `users_api_base`）。
- `services` / `repositories` / `gateway` 不 import FastAPI（`Request`、`HTTPException` 等）。
- `gateway` **不调用** `services`（管理面逻辑不进热路径）；只读 `runtime` 快照。
- `domain` 无 I/O，可被任何层使用；状态机校验写在这里并配单测。
- 禁止循环依赖；不建 `utils.py` 垃圾桶。
- 模块 / URL 资源命名保持可辨认：`routes/keys.py`→`/api-keys`、`routes/models.py`→`/model-aliases`、`routes/pricing.py`→`/price-policies`、`routes/alerts.py`→`/alert-senders|/alert-rules|/alert-logs` 为存量历史名；新增路由模块名与 URL 资源名保持一致（如 `routes/call_logs.py`→`/call-logs`）。

### 1.2 功能四件套（按现有命名）

| 功能 | 路由 | 服务 | 仓库 | 测试 |
| --- | --- | --- | --- | --- |
| 渠道 | `routes/channels.py` | `services/channels_service.py` | `repositories/channels_repo.py` | `tests/test_admin_services.py` / `test_invoke_flow.py` |
| 模型 | `routes/models.py` | `services/models_service.py` | `repositories/models_repo.py` | `tests/test_admin_api_contract.py` |
| 路由策略 | `routes/routing.py` | `services/routing_service.py` | `repositories/routing_repo.py` | `tests/test_admin_api_contract.py` |
| 系统对接 | `routes/systems.py` | `services/systems_service.py` | `repositories/systems_repo.py` | `tests/test_admin_api_contract.py` |
| API Key | `routes/keys.py` | `services/keys_service.py` | `repositories/keys_repo.py` | `tests/test_keys_iter2.py` |
| 调用日志 | `routes/call_logs.py` | 待收敛（现直连 repo） | `repositories/call_logs_repo.py` | `tests/test_call_logs_api.py` |
| 账号 / 角色 | `routes/staff.py` + `routes/admin_auth.py` | `services/staff_service.py` + `services/admin_logs_service.py` | `repositories/staff_repo.py` + `admin_logs_repo.py` | `tests/test_admin_services.py` |
| 登录菜单 | `routes/auth.py` | `services/auth_service.py` + `services/ucs_user.py` | `repositories/staff_repo.py` | `tests/test_console_roles.py` |
| 调用面 | `routes/invoke.py` | `gateway/*`（附件在 `gateway/attachments.py`） | 快照 + Redis | `tests/test_invoke_*.py` |

新增模块必须加齐四件套（路由 / 服务 / 仓库 / 契约与服务测试），禁止把新域堆进 `main.py`。
文件命名沿用现有 `<域>_service.py` / `<域>_repo.py` 形态，不另起新风格。

---

## 2. 工具链

| 用途 | 工具 | 约定 |
| --- | --- | --- |
| 依赖管理 | `uv` | `uv add <pkg>` 修改 `pyproject.toml`；`uv lock` 后 `uv export --no-emit-project --no-hashes --no-dev -o requirements.lock`，两者一起提交 |
| 版本 | 核心依赖 `==` 锁定；其余用有上界区间 | 仓库配置 `[tool.uv] exclude-newer = "7 days"`，由 uv 强制只用发布满 7 天的版本；`litellm` 必须锁补丁版本 |
| Lint / 格式化 | `ruff check` + `ruff format`，行宽 120 | 规则集：`E,F,W,I,B,UP,ASYNC,S,SIM`；`S` 规则（bandit）不得整体关闭 |
| 类型 | `mypy`（`app/domain`、`app/gateway` 严格，其余渐进） | 新代码不得新增 `# type: ignore` 而不写原因 |
| 测试 | `pytest` + `pytest-asyncio` + `respx`（mock httpx）+ `testcontainers`（PG / Redis） | 见 §8 |

本地常用：

```bash
uv sync --extra dev
uv run ruff check . && uv run ruff format --check .
uv run pytest -m "not realpg and not realredis and not ucslive"
uv run alembic upgrade heads             # 本地手工迁移（启动也会自动执行）
uv run python scripts/start.py           # AIGW_ROLE=api|worker，启动时自动迁移
```

---

## 3. 通用工程约定

1. **分支**：动工前 `git branch --show-current` + `git status`；保留他人改动。
2. **提交说明**：中文；`feat|fix|docs|refactor|chore: 摘要`，空行后用 `- ` 列明细。
3. **语言**：注释、docstring、日志、接口 `message` 用简体中文；标识符与错误码英文。
4. **命名**：模块 / 函数 / 变量 `snake_case`，类 `PascalCase`，常量 `UPPER_SNAKE_CASE`，私有 `_` 前缀。
5. **密钥**：只走环境变量（`AIGW_` 前缀，嵌套用 `__`）；`conf/*.yml` 不写密钥。
6. **公共能力只用 `lunz-*` 公共包，业务代码不得重写**。动手前先查 `lunz-python-commons` 各包顶层导出；公共包已有的能力直接引用，公共包缺通用能力时**改公共包**（补实现 + 测试 + CHANGELOG + 发版），不在本仓另写一份。当前硬性对照：
   - widget 提取 `lunz.ucs.authorised_widget_ids`；分页 `lunz.db.offset_limit`；乐观锁更新 `lunz.db.update_with_version`（0 行抛 `VersionConflict`，是 `Conflict` 子类）；jsonb 参数适配 `lunz.db.jsonb`
   - 健康探活 `lunz.fastapi.build_health_router` + `register_probe`（lifespan 注册、停机 `clear_probes`）
   - HTTP 客户端一律 `lunz.http.create_client`（含 JWKS、探测、UCS 代发），禁止裸 `httpx.AsyncClient(...)`
   - 请求 ID 用 `lunz.core.new_uuid7`；脱敏用 `lunz.core.masking`
   - 有意豁免：`lunz.http.validate_outbound_url`（netguard）依赖出网 DNS 解析判内网，本网关部署在内网、渠道 base_url 大量是内网地址，**不适用**；渠道 URL 只做 scheme 校验，SSRF 面由网络层策略兜底

---

## 4. 编码风格

- 模块首行中文 docstring（职责与不变量）；文件头 `from __future__ import annotations`。
- 公开函数 / 类完整类型注解；`X | None`、`list[str]`。
- 导入顺序：`__future__` → 标准库 → 第三方 → `app.*`（绝对导入），由 ruff `I` 规则保证。
- **函数内导入仅限**：避免循环依赖、可选重依赖延迟加载（`oss2`、STS、`lunz.ucs.authorised_widget_ids` 等）、worker 入口按任务装配连接池。普通模块级依赖（`json`、`logging`、`utcnow`、本仓 service/gateway 函数）一律置顶；禁止 `__import__("json")` 这类写法。
- 日志一律使用模块级 `logger = logging.getLogger(__name__)`（或模块固定名），禁止函数内临时 `logging.getLogger(...)` 绕过模块 logger。
- 跨层数据用 Pydantic 模型或 `@dataclass(frozen=True, slots=True)`；禁止 `dict[str, Any]` 穿透层级（调用面热路径快照 / 日志行字典为存量例外）。
- 枚举用 `StrEnum`，取值与数据库 CHECK 一致，放 `app/domain/enums.py`。
- 禁止裸 `except:`、`except Exception: pass`；捕获后要么转换为业务错误，要么记录后重新抛出。
- 管理面业务错误只抛 `app/errors.py` 的 `ApiError` 子类；调用面错误抛 `app/errors.py` 里的调用面错误（`InvalidApiKey` / `RateLimited` / `Killed` 等），由路由统一映射 OpenAI 错误形状（本仓不单设 `gateway/errors.py`）。

---

## 5. 异步与资源管理

1. **所有 I/O 用 async**：psycopg 异步连接池、`redis.asyncio`、httpx `AsyncClient`。禁止在协程中调用同步阻塞 I/O（`requests`、`time.sleep`、同步 psycopg）；CPU 密集（如大文本 token 估算）用 `asyncio.to_thread`。
2. **长生命周期对象在 lifespan 创建、关闭**：连接池、Redis、httpx 客户端（按渠道复用）、JWKS 客户端、快照、日志写入器，挂 `app.state`，通过 `deps.py` 注入。禁止每请求新建 `AsyncClient`。
3. **超时必须显式**：每个出站调用设置超时（UCS 10s、测连 15s、上游按渠道配置）；无超时的出站代码不允许合入。
4. **取消安全**：流式转发中客户端断开会触发 `CancelledError`，`finally` 中必须释放并发令牌、结算 token、投递日志，然后重新抛出取消。
5. **后台任务**：禁止裸 `asyncio.create_task` 后不持有引用；统一由 lifespan 管理的 `TaskGroup` / 任务注册表持有，并在停机时等待或取消。
6. **事务边界在 service**：

   ```python
   async with pool.connection() as conn, conn.transaction():
       channel = await channel_repo.get_for_update(conn, channel_id)
       domain.channel.ensure_can_activate(channel)
       await channel_repo.update_status(conn, channel_id, ChannelStatus.ACTIVE, version=channel.version, staff_id=staff_id)
       await audit_repo.insert(conn, ...)
   ```

   repository 函数第一个参数为 `conn`，不自行开事务、不自行取连接。
7. **不用 SQLAlchemy ORM / Core 写业务查询**：SQLAlchemy 只存在于 Alembic；业务 SQL 一律手写、参数化、显式列名（禁 `SELECT *`）。
8. **表结构变更只走 Alembic revision**（`db/migrations/versions/`，`op.execute()` 原生 SQL，COMMENT 完整）；应用启动时自动 `upgrade heads`（`lunz.db.migrate`，advisory lock，失败退出）；滚动发布要求迁移向后兼容。
9. **后台任务用 procrastinate**：入队与业务写库在同一事务；任务幂等、显式重试配置；周期任务用 `@app.periodic`（UTC，需要时传 `tzinfo="Asia/Shanghai"`）。

---

## 6. 配置与可观测

- 唯一入口 `app/config.py::Settings`；优先级：**环境变量 > YAML（`AIGW_CONFIG` 或 `conf/config.yml`）> 默认值**；密钥项启动时非空校验。
- 新增配置项必须同步 `.example` 并给类型与默认值；禁止业务代码 `os.getenv`。
- 日志：模块级 `logger = logging.getLogger(__name__)`；JSON 单行；`request_id` / `staff_id` / `key_prefix` 由 `context.py` 自动注入。
- **永不记录**：口令、上游密钥、API Key 明文、UCS secret、Authorization 头、prompt / completion 正文。对外部响应体记日志前截断到 2000 字符并过一遍脱敏函数。
- 指标名以 `gw_` 开头，标签基数可控（禁止把 `request_id`、`user_login` 作为标签）。

---

## 7. 接口约定

- 管理面 `/api/v1/admin/...` + UCS JWT + `require_widget("<域>:<动作>")`；读接口也必须登录。
- 状态流转用动作子路径（`POST /channels/{id}:activate`），不用通用 PATCH 改 `status`。
- 请求 / 响应模型：**响应模型必须在 `api/schemas/` 声明**，每个 JSON 路由必须声明 `response_model`；请求体模型复杂、跨路由复用、或出现在 OpenAPI 契约中需被前端引用的放 `api/schemas/`，仅单路由使用的小请求体（如 `StatusBody`）允许内联在路由文件，但必须显式类型注解与校验约束；禁止路由返回裸 `dict`；响应模型不得包含密文、哈希列。
- 路由声明顺序：静态子路径（`/count`、`/export`、`/options`）必须声明在同级动态段（`/{id}`）之前，避免被参数路由吞掉；多段子资源（如 `/{request_id}/attachments/{index}/download`）同理放在 `/{request_id}` 之前。
- 每个路由的 OpenAPI `operationId` 必须唯一：禁止用单个 `@router.api_route(methods=[...])` 同时注册多方法导致重复 operationId（`ucs_proxy` 存量警告待拆分为独立方法或显式唯一 operation_id）。
- 二进制 / 流式响应（CSV 导出、附件下载）可返回 `Response` / `StreamingResponse`，路由声明 `response_class` 并在 docstring 说明契约；其余接口不得省略 `response_model`。
- **OpenAPI 是前后端契约的单一事实来源**：前端 `schema.d.ts` 由 `/api/openapi.json` 生成（openapi-typescript `--default-non-nullable false`），改接口必须同步前端重新生成；只有透传型端点（UCS 代理 /menus、OpenAI 兼容 `/v1/*`、`/ready`）可以不声明响应模型，并加注释说明原因。
- 契约测试 `tests/test_admin_api_contract.py` 用真实 HTTP 请求逐项校验管理面端点响应与声明的 `response_model` 严格一致，改接口时必须保持其通过。
- 列表必分页且有上限；更新接口带 `version` 做乐观锁。
- 创建 API Key 等非幂等操作支持 `Idempotency-Key` 头（Redis 记录 24h）。
- 调用面路径与字段严格遵循 OpenAI 协议；网关扩展只通过 `X-GW-*` 请求头与 `X-Request-Id` 响应头。

---

## 8. 测试

| 层 | 范围 | 依赖 | 标记 |
| --- | --- | --- | --- |
| 单元 | `domain/` 状态机、限流规则编译、来源字段校验、SSE usage 解析 | 无 | 默认 |
| 组件 | service + repository、gateway pipeline | testcontainers PG / Redis；上游用 `respx` 或本地 mock server | `realpg` |
| 接口 | FastAPI `TestClient` / `httpx.ASGITransport` | 同上 | `realpg` |
| 联调 | 真实 UCS、真实上游 | 测试环境凭据 | `ucslive` / `upstreamlive` |

- 先写失败测试再实现；每个状态机分支、每个错误码至少一个用例。
- 调用面必测：流式正常结束、客户端中途断开、上游首包前失败切换、首包后失败不切换、限流 429 + `Retry-After`、关停 503、usage 缺失估算。
- 缺依赖时显式 `skip` 并说明原因；**stub 上游的结果不得表述为「上游已验证」**。
- CI 默认跑「单元 + 组件」（流水线提供 Docker 时），否则至少跑单元。

---

## 9. 提交前清单

- [ ] 分支与 status 已确认
- [ ] `ruff check`、`ruff format --check`、相关 pytest 通过
- [ ] 分层未反向依赖；路由无 SQL；gateway 未调用 services
- [ ] 中文 docstring + 类型注解；无裸 except；普通依赖已置顶导入（无函数内 `import json`/`__import__`）
- [ ] 出站调用有超时；长生命周期对象在 lifespan 管理
- [ ] 配置与 `.example` 同步；无密钥进库 / 进日志
- [ ] 迁移 revision 内 SQL 的 COMMENT 完整；前缀已登记；`pyproject.toml`、`uv.lock`、`requirements.lock` 同步
- [ ] 改了接口则 OpenAPI 已更新并通知前端；静态子路径声明在动态段之前；operationId 唯一
- [ ] 附件链路改动：白名单默认值同步（迁移 + 常量）、日志只记元数据与 OSS 地址、下载走网关代理

---

## 10. 红线

1. 管理面写接口跳过 widget 校验或仅依赖前端隐藏。
2. 日志 / 响应 / 异常信息回显上游 Key、UCS secret、API Key 明文、prompt 正文、附件正文。
3. 直连改生产库或在请求路径执行 DDL。
4. 把前端工程拷进本仓。
5. 静默降级：库 / Redis / UCS 挂了仍报成功、限流失败放行、假登录、假测连成功。
6. 在协程里调用阻塞 I/O；每请求新建 HTTP 客户端。
7. 把 LiteLLM（或任何第三方）的类型、异常直接暴露到 `services` / `api` 层。

---

## 11. 附件与 OSS 归档（2026-12-18 增补）

口径：多模态/文档附件以 data URI 内联在 OpenAI 兼容请求体里（**原样透传上游，不等 OSS**），网关纯内存解析、校验、算摘要、暂存 Redis 后由 `gateway/attachments.py::AttachmentUploader` 异步归档 OSS；调用日志只记元数据（含 OSS 地址），不记附件内容、不记签名 URL。

1. **支持的内容块**（`messages[].content[]` 数组内）：
   - `image_url`：`{"type":"image_url","image_url":{"url":"data:image/png;base64,..."}}`
   - `file`：`{"type":"file","file":{"filename":"报表.xlsx","file_data":"data:...;base64,..."}}`
   - `input_file`：`{"type":"input_file","filename":"规格.pdf","file_data":"data:...;base64,..."}`
   - 非 data URI（`https://` 图片、`file_id` 引用）不扫描、不改写。
2. **类型白名单**：`sys_settings.invoke.attachment_allowed_prefixes`（前缀匹配，默认含 `image/`、`audio/`、`application/pdf`、`text/csv`、`text/plain`、Office 文档前缀；迁移 `0022`），代码兜底常量 `attachments.DEFAULT_ALLOWED_PREFIXES` 必须与默认值同步；大小上限 `invoke.attachment_max_mb`；超限抛 `ValidationFailed`（422）。
3. **对象键与元数据**：`object_key(prefix=<oss.key_prefix>attachments, digest=sha256, filename=原文件名或 part<ext>)`，同内容同键幂等；日志 `attachments[]` 元数据字段：`source`（`data_uri`/`header`）、`name`、`content_type`、`size_bytes`、`sha256`、`oss_key`、`oss_url`（`oss://<bucket>/<key>`）；`X-GW-Attachments` 头留痕为 `source=header`（`name`/`type`/`size`/`ref`），不参与上传。
4. **OSS 未启用降级**：只做校验与元数据留痕，**不写 `oss_key`/`oss_url`**（避免悬空引用）；上传失败按 3 次重试后放弃并计数告警，日志键先落库、上传后完成。
5. **下载**：管理台下载走网关代理 `GET /api/v1/admin/call-logs/{request_id}/attachments/{index}/download`（`log:view`），按日志元数据 `oss_key` 从 `app.state.aigw.oss_storage.get()` 取回，`Content-Disposition: attachment` 带 RFC 5987 原文件名，`X-Content-Type-Options: nosniff`；未归档/OSS 未启用/对象不存在返回 404。前端不直连 OSS、不拼接签名 URL。
6. **Redis 暂存**：`aigw:attach:data:<digest>`（base64 字节）、`aigw:attach:meta:<digest>`（`content_type` + `oss_key`）、`aigw:attach:pending` 队列；上传器用 meta 里的 `oss_key` 上传，保证日志引用与对象键一致。
