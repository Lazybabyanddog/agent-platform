<#
.SYNOPSIS
    启动 Agent Platform 后端（FastAPI API + outbox / runner 常驻进程），当前窗口实时输出 API 日志。

.DESCRIPTION
    1. 校验 backend\src\agent_platform\main.py 与 agent-platform 环境的 python 是否可用；
    2. -CheckDeps 时先跑 scripts\check_deps.py 做 PG / Redis / RabbitMQ 连通性自检；
    3. 检查端口占用，-Restart 时先结束旧进程；
    4. 未指定 -NoWorker 时，为新窗口拉起 outbox 与 runner（已有同模块进程则跳过，-WithPurge 追加 session-purge）；
    5. 前台运行 uvicorn（默认 --reload），日志直接打到本窗口，退出后窗口保持。

.EXAMPLE
    pwsh -File scripts\start-backend.ps1

.EXAMPLE
    pwsh -File scripts\start-backend.ps1 -Restart -Port 8000 -CheckDeps

.EXAMPLE
    pwsh -File scripts\start-backend.ps1 -NoWorker -NoReload
#>
[CmdletBinding()]
param(
    [int]$Port = 8010,
    [switch]$Restart,
    [switch]$NoWorker,
    [switch]$WithPurge,
    [switch]$NoReload,
    [switch]$CheckDeps,
    [switch]$NoPause
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')

$root = Split-Path -Parent $PSScriptRoot
$backendDir = Join-Path $root 'backend'
$entryFile = Join-Path $backendDir 'src\agent_platform\main.py'

Set-WindowTitle "agent-platform backend :$Port"
Write-Step "工作目录 $backendDir"

if (-not (Test-Path $entryFile)) {
    Write-Warn '未找到 backend\src\agent_platform\main.py，请确认脚本位于项目根目录的 scripts 下'
    Wait-BeforeClose -NoPause:$NoPause
    exit 1
}

if (-not (Test-Path (Join-Path $backendDir '.env'))) {
    Write-Warn 'backend\.env 不存在，将使用 settings.py 的默认配置；需要自定义请执行 Copy-Item .env.example .env'
}

$python = Resolve-ProjectPython -Root $root
Write-Step "python $python"
& $python --version

# ---- 包可用性 ----
Push-Location $backendDir
try {
    [void](& $python -c 'import agent_platform' 2>$null)
    $importOk = ($LASTEXITCODE -eq 0)
} finally {
    Pop-Location
}

if ($importOk) {
    Write-Step 'agent_platform 包已安装'
} else {
    Write-Warn '当前环境未安装 agent_platform，改用 PYTHONPATH=backend\src（建议在 agent-platform 环境执行 pip install -e ".[dev]"）'
    $env:PYTHONPATH = (Join-Path $backendDir 'src')
}

# ---- 依赖自检 ----
if ($CheckDeps) {
    $depScript = Join-Path $backendDir 'scripts\check_deps.py'
    if (Test-Path $depScript) {
        Write-Step '依赖连通性自检 scripts\check_deps.py'
        Push-Location $backendDir
        try {
            & $python $depScript
            if ($LASTEXITCODE -ne 0) {
                Write-Warn '依赖自检未通过，服务可能无法正常工作：docker compose -f deploy\docker-compose.dev.yml up -d'
            }
        } finally {
            Pop-Location
        }
    } else {
        Write-Warn '未找到 backend\scripts\check_deps.py，跳过依赖自检'
    }
}

# ---- 端口 ----
if ($Restart) {
    Stop-PortOwner -Port $Port
} elseif (Get-PortOwner -Port $Port) {
    Write-Warn "端口 $Port 已被占用，若确认要重启请加 -Restart"
    Wait-BeforeClose -NoPause:$NoPause
    exit 1
}

# ---- 常驻进程 ----
$roles = @('outbox', 'runner')
if ($WithPurge) { $roles += 'session-purge' }

$script:knownWorkerIds = @{}
$script:startedWindows = @()

if (-not $NoWorker) {
    $workerScript = Join-Path $PSScriptRoot 'start-worker.ps1'
    $psExe = (Get-Process -Id $PID).Path

    foreach ($role in $roles) {
        $module = Get-WorkerModule -Role $role
        $workers = @(Get-AgentWorkers -Module $module)

        if ($Restart -and $workers.Count -gt 0) {
            foreach ($worker in $workers) {
                Write-Warn "结束旧 worker $role（PID $($worker.ProcessId)）"
                Stop-Process -Id $worker.ProcessId -Force -ErrorAction SilentlyContinue
            }
            Start-Sleep -Milliseconds 500
            $workers = @()
        }

        foreach ($worker in $workers) {
            $script:knownWorkerIds["$($worker.ProcessId)"] = $true
        }

        if ($workers.Count -gt 0) {
            $ids = ($workers | ForEach-Object { $_.ProcessId }) -join ', '
            Write-Step "已存在 $role worker（PID $ids），跳过启动"
            continue
        }

        Write-Step "在新窗口启动 $role worker（python -m $module）"
        $proc = Start-Process -FilePath $psExe `
            -ArgumentList @('-NoLogo', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$workerScript`"", '-Role', $role) `
            -WorkingDirectory $backendDir -PassThru
        $script:startedWindows += $proc
        Start-Sleep -Milliseconds 800
    }
}

# ---- API ----
$uvicornArgs = @('-m', 'uvicorn', 'agent_platform.main:app', '--host', '127.0.0.1', '--port', $Port)
if (-not $NoReload) {
    $uvicornArgs += '--reload'
}

Write-Step "启动 API http://127.0.0.1:$Port  （Swagger http://127.0.0.1:$Port/docs ，Ctrl+C 停止）"
Write-Host ''

$exitCode = 0
Push-Location $backendDir
try {
    & $python @uvicornArgs
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location

    foreach ($role in $roles) {
        $module = Get-WorkerModule -Role $role
        foreach ($worker in Get-AgentWorkers -Module $module) {
            if ($script:knownWorkerIds.ContainsKey("$($worker.ProcessId)")) { continue }
            Write-Step "停止本次启动的 $role worker（PID $($worker.ProcessId)）"
            Stop-Process -Id $worker.ProcessId -Force -ErrorAction SilentlyContinue
        }
    }
    foreach ($window in $script:startedWindows) {
        Stop-Process -Id $window.Id -Force -ErrorAction SilentlyContinue
    }

    Wait-BeforeClose -NoPause:$NoPause
}

exit $exitCode
