# 讨论与变更记录

## 2026-12-04

- 从网关概念聊起。Nginx、Caddy 作为反向代理可以充当统一入口。AI API 中转站在转发之外通常还管理模型路由、Key 和用量。
- 用文章摘要举例。应用向网关请求摘要模型别名，网关鉴权、限流、选择上游、返回结果并记录用量。主线路返回内容前超时可按策略切备用。
- 重画统一入口示意图。应用侧用网关发放的 Key，上游侧用网关保管的供应商凭据。图同时体现鉴权、路由和用量记录。
- 建立 [能力与场景清单](../prd/capabilities.md)。先梳理场景和验收，再比较从零开发与改造开源网关，当前未做选型。
- 将 [LiteLLM](../references/litellm.md) 纳入候选调研，优先验证公司用户中心对接及 CRM 调用归属。
- 补充[链路可追溯性](../prd/capabilities.md#能力清单)，并纳入 LiteLLM 一期验证。
- 新增[调用鉴权设计大纲](../prd/design/authentication.md)和流程图，明确两类调用路径，记录 LiteLLM 复用候选。
- 用 LiteLLM 源码及瑞赢员工登录、Java 调 Python AI、定时日报三个现有例子更新[调用鉴权设计](../prd/design/authentication.md)，记录首期待讨论问题。
- 明确网关面向 CRM-AI 与后续 Agent 服务，更新[能力清单](../prd/capabilities.md)的试点范围，并以 Agent 调用重整[鉴权设计](../prd/design/authentication.md)。
- 按 CRM-AI 试点场景整理 [LiteLLM 官方文档阅读路线](../references/litellm.md)，记录配置、路由和追踪待验证项。
