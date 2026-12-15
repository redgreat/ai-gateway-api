# 百炼非流式聊天调用的源码拆解

评审状态为待确认。例子是 ZR Agent 请求 `report-draft`。自有网关验证 Agent 的 Key，查出真实模型和供应商凭据，向百炼发送一次请求并返回结果。观察基于本地 `../litellm` 提交 `9e64f5d64db0`。

## LiteLLM 怎样做

1. **接收与鉴权。** Proxy 的 `chat_completion` 通过 FastAPI 依赖调用 `user_api_key_auth`，再把请求交给公共处理器。公共处理器将 `acompletion` 和请求数据交给 `route_request`。[入口](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/proxy/proxy_server.py#L13530) · [公共处理器](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/proxy/common_request_processing.py#L4564)
2. **解析路由。** `route_request` 通过 Router 的注册表判断模型名，另有团队别名、通配符和默认部署等分支。首条单模型路线只需按配置中的别名查找，避免拼写错误意外发到其他模型。[路由分支](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/proxy/route_llm_request.py#L1285)
3. **请求上游。** 对先前验证过的 `openai/<百炼模型>` 配置，`_complete_custom_openai` 默认交给 `OpenAIChatCompletion`。其异步路径组织请求、建立或取用 SDK 客户端，再 POST 相对路径 `/chat/completions`。随后解析响应并交给 LiteLLM 的转换与日志逻辑。[分发](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/main.py#L3153) · [HTTP 调用](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/llms/openai/openai.py#L649) · [异步调用](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/llms/openai/openai.py#L1069)

## 哪些实现能搬

- **HTTP 核心可拆。** 可提取的行为是根据供应商配置准备 URL 和认证头、替换出站模型名、发送 JSON、读取状态和响应。LiteLLM 调用函数本身用到了 SDK 的内部接口、供应商配置和 LiteLLM 的响应及日志类型。逐行移植这个函数仍需处理这些依赖。
- **Proxy 和 Router 整体迁移代价高。** 它们的职责包含鉴权依赖、模型注册和多种匹配分支。整块迁入会一并承担首轮尚未需要的行为和升级工作。若要针对某项能力移植，应先确定场景，再定位更小的实现单元。
- **首条链路建议按源码拆出的边界实现。** 自有 HTTP 接口负责鉴权与响应，别名配置负责选模型，上游适配模块沿用 LiteLLM 的请求组织方式，通过公开 HTTP 客户端实现。代码量和维护范围较小，但流式、模型专有字段及后续供应商差异要逐项增加并验证。直接复制任何上游片段时，应核对该文件及其依赖适用的许可并保留声明。[该提交根许可证](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/LICENSE)

## 首个实现待确认

范围建议为单一别名、单个百炼模型、非流式聊天，成功时返回模型回复和上游提供的用量。无效网关 Key 或未知别名应在访问上游前拒绝。上游超时与响应异常应能区分。后续增加第二个兼容供应商时验证是否只需增加配置，出现协议差异时再确定适配边界。

以上是源码观察与拟议验收场景。此前 HTTP 200 来自 LiteLLM Proxy 1.113.4 的联调，自有网关行为尚待实现和验证。
