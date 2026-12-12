# AI Gateway API

面向内部应用的 Python 模型网关。业务系统用同一个模型别名调用兼容 OpenAI 的文本接口，网关负责凭证校验、限流、渠道选择、流式转发、用量记录与成本核对。

[评审首页](docs/gateway-review/index.html) · [技术实现方案](docs/技术实现方案.md) · [本地联调与管理接口](docs/本地联调.md)

## 项目目录

| 路径 | 内容 |
|---|---|
| [gateway/](gateway/) | FastAPI 应用、请求校验、转发、策略、计量与 SQLite 存储 |
| [tests/](tests/) | 按功能划分的 unittest 测试和模拟上游 |
| [examples/](examples/) | [供应商月账单样例](examples/statement.json) |
| [docs/](docs/) | 技术方案与联调指南，原始 PRD 和交互原型在 gateway-review/ |
| pyproject.toml、uv.lock | Python 版本、依赖、格式检查配置与锁定版本 |

## 快速启动

安装 Python 3.14 和 uv 后在 PowerShell 执行以下命令。上游须兼容 OpenAI Chat Completions，填写完整接口地址。真实请求会把消息发送给所配置的供应商，可能产生费用。

~~~powershell
uv sync --locked
uv run --locked python -m unittest -v
$env:GATEWAY_KEY = [Net.NetworkCredential]::new('', (Read-Host '本地业务 Key' -AsSecureString)).Password
$env:UPSTREAM_KEY = [Net.NetworkCredential]::new('', (Read-Host '供应商 Key' -AsSecureString)).Password
$env:UPSTREAM_URL = Read-Host '上游完整 HTTPS 地址'
$env:UPSTREAM_MODEL = Read-Host '上游模型名'
uv run --locked uvicorn gateway:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
~~~

在另一个终端输入相同的本地业务 Key 后执行以下请求。业务 Key 与供应商 Key 必须不同。

~~~powershell
$env:GATEWAY_KEY = [Net.NetworkCredential]::new('', (Read-Host '本地业务 Key' -AsSecureString)).Password
$headers = @{
  Authorization = "Bearer $env:GATEWAY_KEY"
  "X-GW-System" = "crm"
  "X-GW-Module" = "visit_summary"
  "X-GW-User" = "demo"
}
$body = @{model="crm-summary"; messages=@(@{role="user"; content="Summarize: Demo booked for Friday."})} | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/chat/completions -Headers $headers -ContentType application/json -Body $body
~~~

测试使用模拟上游，无需凭证。已转发的调用明细和路由版本保存在当前目录 gateway.sqlite3，可通过 GATEWAY_DB 指定本地文件路径。文件含使用人信息，请限制访问。

启动后可访问 [健康检查](http://127.0.0.1:8000/healthz) 与 [接口文档](http://127.0.0.1:8000/docs)。不设置 GATEWAY_ADMIN_KEY 时，管理接口不注册，已保存的限额和关停仍会生效。管理密钥仅用于本机联调。

## 常用入口

| 任务 | 入口 |
|---|---|
| 运行全部测试 | `uv run --locked python -m unittest -v` |
| 只测限流和关停 | `uv run --locked python -m unittest tests.test_policy -v` |
| 切换供应商、试用流式响应 | [渠道与路由](docs/本地联调.md#渠道与路由) |
| 签发、轮换或撤销凭证 | [管理模型 Key](docs/本地联调.md#管理模型-key) |
| 配置频率、Token、费用上限，停用或恢复调用 | [路由策略](docs/本地联调.md#路由策略) |
| 查看费用或导入 JSON 账单 | [核对内部成本](docs/本地联调.md#核对内部成本) · [月结](docs/本地联调.md#供应商账单导入与月结) |
