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
    # 只看 Listen；TimeWait 无进程可杀，忽略
    $owners = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
      Select-Object -ExpandProperty OwningProcess -Unique |
      Where-Object { $_ -and $_ -gt 0 })
    if (-not $owners) { return }

    $toKill = [System.Collections.Generic.HashSet[int]]::new()
    foreach ($procId in $owners) { [void]$toKill.Add([int]$procId) }

    # uvicorn --reload 父进程死后，socket 仍挂在已消失 PID 上；孤儿 spawn worker 才是真占用者
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
      Where-Object {
        $_.CommandLine -and (
          ($_.CommandLine -match 'parent_pid=(\d+)' -and $owners -contains [int]$Matches[1]) -or
          ($_.CommandLine -match 'ai-gateway-api' -and $_.CommandLine -match 'scripts[/\\]start\.py')
        )
      } |
      ForEach-Object { [void]$toKill.Add([int]$_.ProcessId) }

    $killedAny = $false
    foreach ($procId in @($toKill)) {
      $p = Get-Process -Id $procId -ErrorAction SilentlyContinue
      if (-not $p) { continue }
      Write-Host "  释放端口 ${Port}：结束进程 $procId（$($p.ProcessName)）"
      & taskkill.exe /PID $procId /T /F 2>$null | Out-Null
      $killedAny = $true
    }
    if (-not $killedAny) {
      # 表里还有 Listen 但 PID 已不存在：稍等让内核回收
      Start-Sleep -Milliseconds 500
    } else {
      Start-Sleep -Milliseconds 300
    }
  }
  if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "端口 $Port 仍被占用，无法释放"
  }
}

function Start-DevProcess {
  param(
    [string]$Name,
    [string]$WorkDir,
    [string]$FilePath,
    [string[]]$Arguments,
    [string]$LogFile
  )
  $proc = Start-Process -FilePath $FilePath -ArgumentList $Arguments `
    -WorkingDirectory $WorkDir -RedirectStandardOutput $LogFile `
    -RedirectStandardError "$LogFile.stderr" -WindowStyle Hidden -PassThru
  Write-Host "  $Name 已启动 pid=$($proc.Id)，日志 $LogFile"
  return $proc
}

# 本地 commons 里的 lunz-logging 已升级（logger_levels / SLS），但制品库尚未发布对应版本。
# 直接覆盖 venv 里的包文件，避免 hatchling 构建和云效 snapshot 源 401 把启动卡住。
$LocalLogging = Join-Path (Split-Path -Parent $ApiRoot) 'lunz-python-commons\packages\lunz-logging'
if (Test-Path $LocalLogging) {
  Write-Host "== 使用本地 lunz-logging 开发包 =="
  $SrcLogging = Join-Path $LocalLogging 'src\lunz\logging'
  $DstLogging = Join-Path $ApiRoot '.venv\Lib\site-packages\lunz\logging'
  if (-not (Test-Path $SrcLogging)) { throw "未找到本地 lunz-logging 源码：$SrcLogging" }
  if (-not (Test-Path $DstLogging)) { throw "未找到已安装的 lunz.logging：$DstLogging" }
  Copy-Item -Path (Join-Path $SrcLogging '*') -Destination $DstLogging -Recurse -Force
  $installed = & (Join-Path $ApiRoot '.venv\Scripts\python.exe') -c "import inspect, lunz.logging.config as c; print('logger_levels' in inspect.signature(c.configure_logging).parameters)"
  if ($installed -ne 'True') { throw "本地 lunz-logging 覆盖失败，configure_logging 仍不接受 logger_levels" }
  $env:UV_NO_SYNC = '1'
}

Write-Host "== 释放端口 =="
Stop-PortListeners -Port $ApiPort
Stop-PortListeners -Port $UiPort

$previousApiPort = $env:AIGW_API__PORT
$previousUiTarget = $env:AIGW_DEV_API_URL
try {
  $env:AIGW_API__PORT = [string]$ApiPort
  $env:AIGW_DEV_API_URL = "http://127.0.0.1:$ApiPort"

  Write-Host "== 启动后端（: $ApiPort）=="
  $apiProcess = Start-DevProcess -Name 'api' -WorkDir $ApiRoot `
    -FilePath 'uv.exe' -Arguments @('run', '--no-sync', 'python', 'scripts/start.py') `
    -LogFile (Join-Path $LogDir 'dev-api.log')

  Write-Host "== 启动前端（: $UiPort）=="
  $null = Start-DevProcess -Name 'ui' -WorkDir $UiRoot `
    -FilePath 'node.exe' -Arguments @('node_modules/vite/bin/vite.js', '--port', [string]$UiPort, '--strictPort') `
    -LogFile (Join-Path $LogDir 'dev-ui.log')
} finally {
  $env:AIGW_API__PORT = $previousApiPort
  $env:AIGW_DEV_API_URL = $previousUiTarget
}

Write-Host '== 等待后端就绪 =='
$ready = $false
foreach ($i in 1..60) {
  if ($apiProcess.HasExited) { throw "后端启动失败，查看 $LogDir\dev-api.log.stderr" }
  try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$ApiPort/health" -UseBasicParsing -TimeoutSec 2
    if ($resp.StatusCode -eq 200) { $ready = $true; break }
  } catch { Start-Sleep -Seconds 1 }
}
if (-not $ready) {
  throw "后端未就绪，查看 $LogDir\dev-api.log.stderr"
}

Write-Host ''
Write-Host "前端 http://127.0.0.1:$UiPort"
Write-Host "后端 http://127.0.0.1:$ApiPort/docs"
Write-Host "日志 $LogDir\dev-api.log / dev-ui.log"
Write-Host '再次执行本脚本即可重启（自动杀旧进程）。'
