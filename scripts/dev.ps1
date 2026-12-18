#Requires -Version 5.1
<#
.SYNOPSIS
  本地全栈一键启动：ai-gateway-api（uvicorn）+ ai-gateway-ui（vite dev）。
.DESCRIPTION
  后台运行、可重复执行：先按端口杀掉占用进程，再拉起前后端。
  日志：ai-gateway-api/logs/dev-api.log、dev-ui.log。
.EXAMPLE
  pwsh scripts/dev.ps1
  pwsh scripts/dev.ps1 -ApiPort 9000 -UiPort 5174
#>
param(
  [int]$ApiPort = 8080,
  [int]$UiPort = 5173
)
$ErrorActionPreference = 'Stop'

$ApiRoot = Split-Path -Parent $PSScriptRoot
$UiRoot = Join-Path (Split-Path -Parent $ApiRoot) 'ai-gateway-ui'
$LogDir = Join-Path $ApiRoot 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

if (-not (Test-Path (Join-Path $UiRoot 'node_modules'))) {
  Write-Warning "未找到 $UiRoot\node_modules，先执行 npm install"
}

function Stop-PortListeners {
  param([int]$Port)
  for ($i = 0; $i -lt 10; $i++) {
    $owners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
      Select-Object -ExpandProperty OwningProcess -Unique)
    if (-not $owners) { return }
    foreach ($procId in $owners) {
      $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
      if ($p) {
        Write-Host "  释放端口 ${Port}：结束进程 $procId（$($p.ProcessName)）"
        Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
      }
    }
    Start-Sleep -Milliseconds 300
  }
  if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "端口 $Port 仍被占用，无法释放"
  }
}

function Start-DevProcess {
  param(
    [string]$Name,
    [string]$WorkDir,
    [string]$Command,
    [string]$LogFile
  )
  $wrapped = "Set-Location -LiteralPath '$WorkDir'; $Command *> '$LogFile'"
  $proc = Start-Process -FilePath 'powershell.exe' `
    -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', $wrapped `
    -WindowStyle Hidden -PassThru
  Write-Host "  $Name 已启动 pid=$($proc.Id)，日志 $LogFile"
}

# 本地 commons 里的 lunz-logging 已升级（logger_levels / SLS），但制品库尚未发布对应版本；
# 启动前装本地包并阻止 uv run 自动同步回锁文件中的旧版，否则后端会因 logger_levels 参数启动失败。
$LocalLogging = Join-Path (Split-Path -Parent $ApiRoot) 'lunz-python-commons\packages\lunz-logging'
if (Test-Path $LocalLogging) {
  Write-Host "== 使用本地 lunz-logging 开发包 =="
  $LoggingSource = "lunz-logging @ file:///$($LocalLogging -replace '\\','/')"
  Push-Location -LiteralPath $ApiRoot
  try {
    & uv pip install --no-deps $LoggingSource | Write-Host
  } finally {
    Pop-Location
  }
  $env:UV_NO_SYNC = '1'
}

Write-Host "== 释放端口 =="
Stop-PortListeners -Port $ApiPort
Stop-PortListeners -Port $UiPort

Write-Host "== 启动后端（: $ApiPort）=="
Start-DevProcess -Name 'api' -WorkDir $ApiRoot `
  -Command 'uv run python scripts/start.py' `
  -LogFile (Join-Path $LogDir 'dev-api.log')

Write-Host "== 启动前端（: $UiPort）=="
Start-DevProcess -Name 'ui' -WorkDir $UiRoot `
  -Command 'node node_modules/vite/bin/vite.js' `
  -LogFile (Join-Path $LogDir 'dev-ui.log')

Write-Host '== 等待后端就绪 =='
$ready = $false
foreach ($i in 1..60) {
  try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$ApiPort/health" -UseBasicParsing -TimeoutSec 2
    if ($resp.StatusCode -eq 200) { $ready = $true; break }
  } catch { Start-Sleep -Seconds 1 }
}
if (-not $ready) {
  Write-Warning "后端 60s 内未就绪，查看日志 $LogDir\dev-api.log"
}

Write-Host ''
Write-Host "前端 http://127.0.0.1:$UiPort"
Write-Host "后端 http://127.0.0.1:$ApiPort/docs"
Write-Host "日志 $LogDir\dev-api.log / dev-ui.log"
Write-Host '再次执行本脚本即可重启（自动杀旧进程）。'
