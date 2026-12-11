# V0.1.0 网关架构与接入计划

## 第一轮 · 真实 Agent 联调

复用 ZR `sales-crm-ai` 的 ChatOpenAI 配置入口，为一个测试 Agent 配置网关地址、专用 Key 和逻辑模型名。LiteLLM Proxy 转发到一个真实模型上游。CRM 负责业务权限和写入，Agent 保管提示词和工具执行，网关处理模型调用权限与转发。

![第一轮接入](assets/zr-ai-gateway-round-1.png)

验收时运行一次现有业务任务，按实际调用检查流式响应、工具调用或结构化输出，并核对请求结果、耗时和上游返回的用量。保留直连配置供回切。当前尚未完成真实环境联调。

## 第二轮 · 网关治理

首轮联调后，再按实际需求建设 Python 管理服务，管理调用方、模型授权和配额。LiteLLM Proxy 继续负责数据面转发，并验证多上游路由、回退及用量记录。

![第二轮扩展](assets/zr-ai-gateway-round-2.png)
