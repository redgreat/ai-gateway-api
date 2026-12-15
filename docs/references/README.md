# 网关实现参考

从 [V0.1.0 第一轮联调](../versions/V0.1.0/architecture.md)遇到的问题开始读源码。当前问题是：ZR Agent 发出一次模型请求，LiteLLM Proxy 从哪里接收，又在哪里把它交给路由器？

- [第一步 · 跟一条聊天请求读 Proxy](litellm-proxy.md)
- [百炼调用链源码拆解与迁移评审](litellm-bailian-review.md)

后续每接入一个功能，再补对应笔记。每篇记录业务例子、本地源码位置、固定提交链接和验证状态。若实际复制代码，再记录来源文件、许可和本项目的改动。
