# 第一步 · 跟一条聊天请求读 LiteLLM Proxy

假设 ZR 测试 Agent 把模型名填成 `report-draft`，向网关发送 `POST /v1/chat/completions`。这里的 Proxy 是一个能接收 HTTP 请求的服务。Agent 调它提供的地址，Proxy 再按配置调用模型。下面只跟到一次普通聊天请求交给路由器的位置。

本地仓库在 `D:\soft\Project_person\litellm`。以下观察基于提交 `9e64f5d64db0`，可在 IDE 中按函数名定位。

1. **找到 Agent 请求的入口。** 在 `litellm/proxy/proxy_server.py` 搜索 `"/v1/chat/completions"`。路由声明用 `Depends(user_api_key_auth)` 接入鉴权逻辑，处理函数是 `chat_completion`。看这段就能把 Agent 配置里的 HTTP 路径和 Python 函数对上。[入口源码](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/proxy/proxy_server.py#L13530)
2. **看入口把请求交给谁。** 同一函数调用 `base_process_llm_request`，传入 `route_type="acompletion"`，表示这次要做异步聊天补全。转到 `litellm/proxy/common_request_processing.py`，可以看到公共处理逻辑把请求数据和 `llm_router` 交给 `route_request`。[入口调用](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/proxy/proxy_server.py#L13601) · [交给路由](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/proxy/common_request_processing.py#L4564)
3. **看业务模型名在哪里参与判断。** 打开 `litellm/proxy/route_llm_request.py` 的 `route_request`。它从路由器读取已配置的模型组名称，并检查请求中的 `data["model"]`。读到这里，可以区分两项配置：Agent 填的地址决定请求进入哪个服务，填的模型名参与服务内部的路由判断。[模型组读取](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/proxy/route_llm_request.py#L1122) · [名称判断](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/litellm/proxy/route_llm_request.py#L1300)

**与本项目的关系。** V0.1.0 首轮已确定通过 HTTP 复用 Proxy。本篇只定位源码，没有移植代码或运行该提交。联调时可用同一套测试配置先请求一个已配置的别名，再请求一个未配置的名称，记录两个请求的返回结果以及是否产生上游调用。实际结果取决于别名和默认路由配置。[版本架构](../versions/V0.1.0/architecture.md) · [该提交的许可证](https://github.com/BerriAI/litellm/blob/9e64f5d64db05d61b7df69da84cdea2ed74f9a33/LICENSE)
