# ai-gateway-api

企业 AI 网关后端（Python / FastAPI）。管理台见独立仓库 `ai-gateway-ui`。

## 文档

| 文档 | 说明 |
| --- | --- |
| [docs/开发规范/PostgreSQL数据库规范.md](docs/开发规范/PostgreSQL数据库规范.md) | 表设计约定与迁移纪律 |
| [docs/开发规范/Python后端开发规范.md](docs/开发规范/Python后端开发规范.md) | 目录、分层、编码与红线 |
| [docs/开发规范/Python公共包与SDK规划.md](docs/开发规范/Python公共包与SDK规划.md) | 内部 pip 公共包候选清单、ai-gateway-sdk 设计与发布 |
| [docs/开发过程知识库/UCS对接与上线清单.md](docs/开发过程知识库/UCS对接与上线清单.md) | 认证中心/用户中心/OSS 对接步骤、排障手册、上线差异 |
| [docs/gateway-review/](docs/gateway-review/) | 产品原型与规格（只读参考） |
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
uv run pytest                # pixeltable-pgserver 真实 PG + fakeredis，无需外部服务
uv run ruff check .          # lint（全绿）
```

分层：`test_domain`（纯内存）→ `test_admin_services`（真实库服务层）→ `test_invoke_flow` / `test_streaming` /
`test_workers`（端到端）→ `test_sdk_contract`（真实 ai-gateway-sdk 打真实应用的契约测试）。
mypy strict 为已知跟进项。

### 渠道隔离与压测

模型请求使用独立连接池，配置见 `conf/config.yml.example` 的 `upstream`。默认每个 API 进程最多 200 个模型连接，同一渠道下的模型共享 180 个并发名额，流式调用持续占用到流关闭。多个渠道仍可能合计用满连接池。

- 渠道满载时，网关记录 `CAPACITY`，直接尝试下一候选，不消耗重试次数。单渠道部署可将 `max_concurrent_per_channel` 设为 `max_connections`。
- 等待连接超过 `pool_timeout_ms`（默认 250 毫秒）时，网关记录 `POOL`，停止重试。全部渠道满载或连接池超时均不计入上游熔断。非流式返回 503，已开始的流通过 SSE 错误帧结束。

运行 `uv run pytest tests/test_upstream_isolation.py` 验证隔离与取消。需要测量延迟时，把 `AIGW_BENCH_REDIS_SERVER` 设为本地 redis-server 可执行文件路径，运行 `uv run pytest -q -s tests/benchmark_gateway.py`。基准启动临时 Redis，常规吞吐测试模拟上游，`isolation` 使用本机 HTTP 服务和 4 个连接，每轮先发 4 个慢请求，再发 3 个正常请求（不超过正常渠道自身上限）。比较正常请求 P99 时同时检查慢请求拒绝数。

## 镜像构建

```bash
uv run python scripts/build_dist.py   # 生成 dist/wheels（lunz-* 9 个 wheel）+ requirements.lock
docker build -t ai-gateway-api .
```

## CI

Jenkins Multibranch，规则对齐 CRM `sales-crm-ai`：`develop` → snapshot 测环境；标签 `v*-pro` → 正式。基础镜像用华为云 SWR（lunz-devops/python）。

## 功能范围

概览、渠道、模型、价格策略、路由策略、系统对接、API Key、模型调用日志、用户与角色（对接用户中心）、字典、系统设置、系统监控。
