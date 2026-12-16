# ai-gateway-api 智能体实施入口

企业 AI 网关 **后端**仓。管理台在独立仓 `ai-gateway-ui`（同级目录 `../ai-gateway-ui`）。  
产品原型与规格在 `docs/gateway-review/`（只读参考，勿改）。

## 文档地图（写代码前必读）

| 文档 | 路径 | 何时读 |
| --- | --- | --- |
| PostgreSQL 数据库规范 | [docs/开发规范/PostgreSQL数据库规范.md](docs/开发规范/PostgreSQL数据库规范.md) | 建表、写 SQL、加字段前 |
| Python 后端开发规范 | [docs/开发规范/Python后端开发规范.md](docs/开发规范/Python后端开发规范.md) | 动 `app/` 任何代码前 |
| Python 公共包与 SDK 规划 | [docs/开发规范/Python公共包与SDK规划.md](docs/开发规范/Python公共包与SDK规划.md) | 写通用能力（UCS、日志、附件、DB、签名）前；改 `X-GW-*` / 错误码时同步 SDK |
| UCS 对接与上线清单 | [docs/开发过程知识库/UCS对接与上线清单.md](docs/开发过程知识库/UCS对接与上线清单.md) | 认证中心/用户中心/ OSS 配置、排障、环境上线前 |
| 产品原型协作 | [docs/gateway-review/AGENTS.md](docs/gateway-review/AGENTS.md) | 查阅原型/规格时 |

`docs/开发规范/` 放长期有效的编码与数据纪律；`docs/开发过程知识库/` 放实施过程中验证过的实操手册（环境对接、排障、上线差异）。

## 参考项目（只读）

| 参考 | 路径 | 抄什么 |
| --- | --- | --- |
| CRM AI | `C:\github\CRM\sales-crm-ai` | Jenkinsfile、Dockerfile 形态、Python 分层与配置习惯 |
| CRM API | `C:\github\CRM\sales-crm-api-service` | 用户中心登录/刷新/菜单代拉、JWT、staff 映射、按钮权限 |

不得修改参考仓；不得把 CRM 业务表当本系统表。

## 实施要点

- 分层：`api` → `services` → `repositories`；`integrations` 出站；路由不写 SQL。
- 调用面热路径在 `app/gateway/`，只读 `app/runtime/` 快照 + Redis，不调用 `services`。
- 上游适配：OpenAI 兼容渠道 httpx 透传；非兼容协议用 LiteLLM **SDK**（不用其 Proxy / Router），第三方类型不出 `integrations/upstream`。
- 存储：PostgreSQL（配置 / 日志）+ Redis（限流、并发、熔断）；任一不可用显式失败，不放行。
- 身份：口令与菜单在 UCS；本地 `staff` + `identity_bindings`；业务表只存 `staff.id`。姓名取 JWT `name` claim；widget 权限从 UCS 菜单代拉提取（`widgets` 数组项 `{id, authorised}` 契约）。
- Key：只签发，HMAC-SHA256 + pepper 存哈希；权限与限额分别在 MCP（二期）与路由策略。
- 密钥与 prompt 不进日志；`/ready` 不降级。
- 依赖用 `uv` 管理，`pyproject.toml` 与 `uv.lock` / `requirements.lock` 同步提交；仓库固定 `exclude-newer = "7 days"`；`ruff` + `pytest` 通过再提交。
- 迁移：procrastinate 迁移链（`db/migrations/` 顺序编号 SQL），应用启动自动执行（advisory lock，失败退出，不降级）；后台任务统一 procrastinate，不用 Celery。
- 公共能力在同级仓 `../lunz-python-commons`（uv workspace，9 个包），本仓按本地路径 / Git 标签引用，业务代码不得重写公共能力。
- SDK 在同级仓 `../ai-gateway-sdk`：改 `X-GW-*` 或错误码必须同步 SDK 与契约测试。
- CI：`develop` → snapshot 测环境；`v*-pro` → 正式；本仓镜像**不含**前端；基础镜像用华为云 SWR `swr.cn-east-3.myhuaweicloud.com/lunz-devops/python:3.13.18-slim`。

## 验证命令

- `uv run pytest`——170 个测试全量（pgserver 真实 PG + fakeredis，无需外部服务；约 150s）
- `uv run ruff check .` + `uv run ruff format --check .`——必须全绿
- `uv run python scripts/build_dist.py`——镜像依赖产物（wheels + requirements.lock）
- mypy strict 为跟进项，目前不要求通过
- Windows：用 `uv run python`，系统 `python` 是商店占位符

## 提交

- 说明用中文，`feat|fix|docs|refactor|chore: …`；**禁止任何协作署名/工具尾部（Co-Authored-By、Generated with 等一律不加）——用户明确要求**
- 不擅自发布、不 force push 受保护分支、不外发真实业务数据。
