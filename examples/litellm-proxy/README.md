# 第一次通过 LiteLLM Proxy 请求百炼

目的：观察 Agent 发送的业务别名 `report-draft` 怎样经 LiteLLM Proxy 转到百炼。此次使用本机管理 Key 演示，ZR Agent 的独立凭证在实际联调时验证。

在仓库根目录打开 PowerShell，配置以下变量。百炼模型使用 `openai/` 前缀，让 LiteLLM 使用 OpenAI 兼容协议；请把示例值替换为工作空间实际可用的模型和地址。

```powershell
$env:BAILIAN_MODEL = 'openai/qwen-plus'
$env:BAILIAN_BASE_URL = 'https://<工作空间地址>/compatible-mode/v1'
$env:DASHSCOPE_API_KEY = [Net.NetworkCredential]::new('', (Read-Host '百炼 Key' -AsSecureString)).Password
$env:LITELLM_MASTER_KEY = [Net.NetworkCredential]::new('', (Read-Host '本机网关 Key（以 sk- 开头）' -AsSecureString)).Password
uvx --python 3.12 --from 'litellm[proxy]==1.113.4' litellm --config examples/litellm-proxy/config.yaml --host 127.0.0.1 --port 4000
```

在另一个 PowerShell 窗口，输入同一把本机网关 Key，再运行请求。脚本会发送一条真实请求并打印模型回复。

```powershell
$env:LITELLM_MASTER_KEY = [Net.NetworkCredential]::new('', (Read-Host '本机网关 Key' -AsSecureString)).Password
./examples/litellm-proxy/request.ps1
```

## 本次验收

2026-12-14，Windows、Python 3.12.14、LiteLLM 1.113.4，本地单实例，使用百炼工作空间已有凭据和模型。源码阅读笔记对应另一提交，本次运行结果以这里的安装版本为准。

1. 配置检查。预期只有一个业务别名，供应商地址、模型和两类凭据均引用环境变量。实际解析 YAML 并断言以上字段，全部通过。
2. 正常请求。预期使用正确网关 Key 运行请求脚本时返回包含“收到”的文本。实际通过本机 Proxy 访问真实百炼，HTTP 200，脚本退出码 0，回复含“收到”。
3. 错误凭据。预期相同别名配无效网关 Key 会被拒绝。实际返回 HTTP 401，Proxy 记录鉴权失败。
