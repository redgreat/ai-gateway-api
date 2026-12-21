#Requires -Version 5.1
<#
.SYNOPSIS
  本地全栈一键启动：ai-gateway-api（uvicorn）+ ai-gateway-ui（vite dev）。
.DESCRIPTION
  后台运行、可重复执行：先按端口杀掉占用进程，再拉起前后端。
  等待 API /ready 与 Vite 响应，报告启动阶段，失败时显示日志末尾。
.EXAMPLE
  pwsh scripts/dev.ps1
  pwsh scripts/dev.ps1 -ApiPort 9000 -UiPort 5174
#>
param(
  [int]$ApiPort = 8080,
  [int]$UiPort = 5173,
  [ValidateRange(1, 3600)]
  [int]$StartupTimeoutSec = 60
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
  Write-Host "  $Name 进程 pid=$($proc.Id)，日志 $LogFile / $LogFile.stderr"
  return $proc
}

function Get-StartupProbe {
  param([string]$Uri, [switch]$CheckDependencies)

  $request = @{
    Uri = $Uri
    UseBasicParsing = $true
    TimeoutSec = 3
    ErrorAction = 'Stop'
  }
  if ($PSVersionTable.PSVersion.Major -ge 7) { $request.NoProxy = $true }
  try {
    $response = Invoke-WebRequest @request
    return "HTTP $([int]$response.StatusCode)"
  } catch {
    $statusCode = $_.Exception.Response.StatusCode
    if ($null -eq $statusCode) { return $_.Exception.Message }
    if ($CheckDependencies -and [int]$statusCode -eq 503) {
      try {
        $payload = $_.ErrorDetails.Message | ConvertFrom-Json -ErrorAction Stop
      } catch {
        return 'HTTP 503'
      }
      if ($payload.failures) {
        $failures = $payload.failures.PSObject.Properties | ForEach-Object { "$($_.Name)=$($_.Value)" }
        return "HTTP 503（$($failures -join '，')）"
      }
    }
    return "HTTP $([int]$statusCode)"
  }
}

function Show-StartupLogTail {
  param([string]$LogFile)
  foreach ($path in @($LogFile, "$LogFile.stderr")) {
    Write-Host "  --- $path（最近 15 行）---"
    $lines = @(Get-Content -LiteralPath $path -Encoding UTF8 -Tail 15 -ErrorAction SilentlyContinue)
    if ($lines.Count -eq 0) { Write-Host '  （暂无输出）' }
    $lines | ForEach-Object { Write-Host "  $_" }
  }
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
$apiLog = Join-Path $LogDir 'dev-api.log'
$uiLog = Join-Path $LogDir 'dev-ui.log'
try {
  $env:AIGW_API__PORT = [string]$ApiPort
  $env:AIGW_DEV_API_URL = "http://127.0.0.1:$ApiPort"

  Write-Host "== 启动后端（: $ApiPort）=="
  $apiProcess = Start-DevProcess -Name 'api' -WorkDir $ApiRoot `
    -FilePath 'uv.exe' -Arguments @('run', '--no-sync', 'python', '-X', 'utf8', '-u', 'scripts/start.py') `
    -LogFile $apiLog

  Write-Host "== 启动前端（: $UiPort）=="
  $uiProcess = Start-DevProcess -Name 'ui' -WorkDir $UiRoot `
    -FilePath 'node.exe' -Arguments @('node_modules/vite/bin/vite.js', '--port', [string]$UiPort, '--strictPort') `
    -LogFile $uiLog
} finally {
  $env:AIGW_API__PORT = $previousApiPort
  $env:AIGW_DEV_API_URL = $previousUiTarget
}

Write-Host "== 等待前后端就绪（$($StartupTimeoutSec)s）=="
$timer = [System.Diagnostics.Stopwatch]::StartNew()
$lastReportAt = -5
$lastProgress = ''
$apiStage = '等待 Python / FastAPI 输出启动日志'
$apiStatus = '尚未收到探测结果'
$uiStatus = '尚未收到探测结果'
$failure = $null
$ready = $false
do {
  $apiOutput = @(Get-Content -LiteralPath $apiLog -Encoding UTF8 -Tail 50 -ErrorAction SilentlyContinue)
  $stageLine = $apiOutput | Select-String '启动阶段：[^"]+|ai-gateway-api 启动完成|Waiting for application startup\.' | Select-Object -Last 1
  if ($stageLine) { $apiStage = $stageLine.Matches[0].Value }

  if ($apiProcess.HasExited) {
    $failure = "后端进程已退出（退出码 $($apiProcess.ExitCode)）"
    break
  }
  if ($uiProcess.HasExited) {
    $failure = "前端进程已退出（退出码 $($uiProcess.ExitCode)）"
    break
  }
  if ($apiOutput -match '应用启动失败：|Application startup failed') {
    $failure = '后端应用初始化失败'
    break
  }

  $apiStatus = Get-StartupProbe -Uri "http://127.0.0.1:$ApiPort/ready" -CheckDependencies
  $uiStatus = Get-StartupProbe -Uri "http://127.0.0.1:$UiPort/"
  $progress = "API /ready：$apiStatus | UI /：$uiStatus | 后端阶段：$apiStage"
  $elapsed = [int][Math]::Floor($timer.Elapsed.TotalSeconds)
  if ($progress -ne $lastProgress -or ($elapsed - $lastReportAt) -ge 5) {
    Write-Host "  [$($elapsed)s] $progress"
    $lastProgress = $progress
    $lastReportAt = $elapsed
  }
  if ($apiStatus -eq 'HTTP 200' -and $uiStatus -eq 'HTTP 200') {
    $ready = $true
    break
  }
  if ($timer.Elapsed.TotalSeconds -lt $StartupTimeoutSec) { Start-Sleep -Milliseconds 500 }
} while ($timer.Elapsed.TotalSeconds -lt $StartupTimeoutSec)

if (-not $ready) {
  if (-not $failure) { $failure = "等待前后端就绪超时（$($StartupTimeoutSec)s）" }
  Write-Host "  $failure | API /ready：$apiStatus | UI /：$uiStatus"
  Write-Host "  后端最后阶段：$apiStage"
  Show-StartupLogTail -LogFile $apiLog
  Show-StartupLogTail -LogFile $uiLog
  throw $failure
}

Write-Host ''
Write-Host "前后端已就绪（$([Math]::Round($timer.Elapsed.TotalSeconds, 1))s）"
Write-Host "前端 http://127.0.0.1:$UiPort"
Write-Host "后端 http://127.0.0.1:$ApiPort/docs"
Write-Host "日志 $LogDir\dev-api.log / dev-ui.log"
Write-Host '再次执行本脚本即可重启（自动杀旧进程）。'
