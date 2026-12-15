# ai-gateway-api

企业 AI 网关后端（Python / FastAPI）。管理台见独立仓库 `ai-gateway-ui`。

## 文档

| 文档 | 说明 |
| --- | --- |
| [docs/一期功能拆分与排期.md](docs/一期功能拆分与排期.md) | 一期模块拆分与元旦前排期 |
| [docs/技术实现文档.md](docs/技术实现文档.md) | 架构、开源选型、UCS/认证、调用面链路、CI |
| [docs/PostgreSQL数据库规范.md](docs/PostgreSQL数据库规范.md) | 表设计约定 + 一期表设计基线 |
| [docs/Python后端开发规范.md](docs/Python后端开发规范.md) | 目录、分层、编码与红线 |
| [docs/Python公共包与SDK规划.md](docs/Python公共包与SDK规划.md) | 内部 pip 公共包候选清单、ai-gateway-sdk 设计与发布 |
| [docs/gateway-review/](docs/gateway-review/) | 产品原型与规格 |
| [AGENTS.md](AGENTS.md) | Agent / 协作者入口 |

## 本地快速启动

```bash
uv sync --extra dev          # 依赖含本地 lunz-* 包（../lunz-python-commons），自动 editable 挂接
copy conf\config.yml.example conf\config.yml   # Windows（按需改 DSN / Redis / UCS 地址）
uv run python scripts/start.py                 # --role api 默认；--role worker 起任务进程
# 探活: GET http://127.0.0.1:8080/health   就绪: /ready
```

前后端一键启动（Windows，后台运行、自动杀端口占用、可重复执行）：

```powershell
pwsh scripts/dev.ps1          # api :8080 + ui(../ai-gateway-ui) :5173；日志在 logs/dev-*.log
pwsh scripts/dev.ps1 -ApiPort 9000 -UiPort 5174
```

## 测试与质量

```bash
uv run pytest                # 137 个测试：pixeltable-pgserver 真实 PG + fakeredis，无需外部服务
uv run ruff check .          # lint（全绿）
```

分层：`test_domain`（纯内存）→ `test_admin_services`（真实库服务层）→ `test_invoke_flow` / `test_streaming` /
`test_workers`（端到端）→ `test_sdk_contract`（真实 ai-gateway-sdk 打真实应用的契约测试）。
mypy strict 为已知跟进项，见技术实现文档 §9.2。

## 镜像构建

```bash
uv run python scripts/build_dist.py   # 生成 dist/wheels（lunz-* 9 个 wheel）+ requirements.lock
docker build -t ai-gateway-api .
```

依赖分层与过渡方案见技术实现文档 §9.1。

## CI

Jenkins Multibranch，规则对齐 CRM `sales-crm-ai`：`develop` → snapshot 测环境；标签 `v*-pro` → 正式。详见技术实现文档 §9。

## 一期范围

渠道、模型、路由策略、系统对接、API Key、模型调用日志、账号与角色菜单（对接用户中心）。
