# 先启动本机 Proxy，再从另一个终端运行本脚本。
$ErrorActionPreference = 'Stop'
if (-not $env:LITELLM_MASTER_KEY) { throw '请设置本机 LITELLM_MASTER_KEY' }
$body = @{model='report-draft'; messages=@(@{role='user'; content='请只回复：收到'})} | ConvertTo-Json -Depth 5
$response = Invoke-RestMethod -Uri 'http://127.0.0.1:4000/v1/chat/completions' -Method Post -Headers @{Authorization="Bearer $env:LITELLM_MASTER_KEY"} -ContentType 'application/json; charset=utf-8' -Body $body
$response.choices[0].message.content
