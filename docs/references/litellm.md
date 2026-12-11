# LiteLLM 官方文档调研

调研日期：2026-12-04。状态：已查阅官方文档，待锁定发布版本和部署验证。此前鉴权源码初查使用本地提交 `c2cc04fc36d`。在线文档有版本差异，实际行为以试点版本为准。

**先用一个场景串起来。** CRM-AI 用自己的 Key 请求 `report-draft`，LiteLLM 选择上游模型，返回日报草稿。管理员能换上游，排障时能从 CRM-AI 的任务查到模型调用。员工登录和日报权限由 CRM 处理。详见[项目能力清单](../prd/capabilities.md)和[调用鉴权设计](../prd/design/authentication.md)。

## 第一段：发出一条请求

1. **启动 Proxy。** Proxy 是 Agent 通过 HTTP 调用的网关服务。官方 Docker 快速开始同时启动 Proxy 和 PostgreSQL。验证时先通过后台添加一个模型、创建一把调用 Key、发一条请求。管理 Key 用于后台管理，Agent 使用单独发放的 Virtual Key。[Docker 快速开始](https://docs.litellm.ai/docs/proxy/docker_quick_start) · [Virtual Keys](https://docs.litellm.ai/docs/proxy/virtual_keys)
2. **区分别名和上游。** `model_name` 是 CRM-AI 请求里的名字，例如 `report-draft`。供应商及实际模型配置在代理侧。试点时先记下 CRM-AI 调用依赖的协议和参数，再检查目标供应商对这些参数的支持。[模型管理](https://docs.litellm.ai/docs/proxy/model_management)

## 第二段：弄清哪些东西可以配置

3. **配置入口。** LiteLLM 支持 YAML、管理后台、管理 API 和 Terraform。后台可添加模型、管理供应商凭据和发 Key。按官方说明，启用数据库模型存储后，可通过后台修改数据库中的模型并应用到新请求。试点要验证两副本多久生效、能否恢复旧配置。YAML 与数据库中同名模型可能组成多个部署，按文档核对选定版本的优先级，避免把新增部署误当成替换。[配置总览](https://docs.litellm.ai/docs/proxy/configuration/overview) · [后台配置](https://docs.litellm.ai/docs/proxy/configuration/ui) · [管理 API](https://docs.litellm.ai/docs/proxy/configuration/api)
4. **服务权限和限额。** 给 CRM-AI 单独发 Virtual Key，用模型白名单限制别名，用 RPM（每分钟请求数）、TPM（每分钟 Token 数）等规则限流。用普通 Key 分别验证正常调用、无权模型、超限和撤销。员工级网关鉴权若有明确需求，再读 Custom Auth 和 JWT，核对许可证与检查是否完整。[Virtual Keys](https://docs.litellm.ai/docs/proxy/virtual_keys) · [限流](https://docs.litellm.ai/docs/proxy/rate_limits) · [Custom Auth](https://docs.litellm.ai/docs/proxy/custom_auth) · [JWT 权限](https://docs.litellm.ai/docs/proxy/access_management/jwt_permissions)
5. **路由与故障切换。** 先验证同一别名可以切换到另一上游。再验证主线路出流前失败、出流后中断。官方说明默认在内容已发给客户端后停止重试，部分版本有可配置的流中续接能力。试点以项目要求和实际流式行为为准。[路由](https://docs.litellm.ai/docs/routing) · [重试和回退](https://docs.litellm.ai/docs/router/learn/reliability)

## 第三段：从日报任务查到用量

6. **用量记录。** Spend Tracking 用来查看实际模型、路由和代理计算的成本。检查原始别名、主备各次尝试、Token 和最终结果能否关联，特别是失败和断流。代理估算费用和供应商账单对账分别验证。[Spend Tracking](https://docs.litellm.ai/docs/proxy/cost_tracking)
7. **链路追踪。** OpenTelemetry 是传递和导出追踪数据的标准。官方 v2 文档说明 Proxy 可沿用调用方传来的 `traceparent`，并按白名单导出自定义关联字段。先验证从 CRM-AI 的任务 ID 能否找到代理追踪，再检查鉴权拒绝、主备切换及用量记录是否能关联。任务 ID 用于查业务任务，追踪 ID 用于串起服务调用。具体记录字段和导出配置以实测为准。[OpenTelemetry v2](https://docs.litellm.ai/docs/observability/opentelemetry_v2)

## 读完后如何判断能否复用

- 优先验证 **原生配置能覆盖什么**：发 Key、限制模型、限流、换上游、查看用量。每项记录配置入口和试点结果。
- 再确认 **要补什么**：CRM-AI 任务关联、已有管理后台的对接、配置变更记录。对照真实接口后再判断用配置、扩展或二开。
- 记录选定发布版本、镜像摘要和启用功能。根许可证及企业目录边界以所选版本为准。[发布版本](https://github.com/BerriAI/litellm/releases) · [根许可证](https://github.com/BerriAI/litellm/blob/main/LICENSE)

MCP 工具与 A2A 是后续评估内容。首轮先跑通普通模型请求。[MCP Gateway](https://docs.litellm.ai/docs/mcp) · [A2A Gateway](https://docs.litellm.ai/docs/a2a)
