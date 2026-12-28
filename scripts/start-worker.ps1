<#
.SYNOPSIS
    启动单个 Agent Platform 常驻进程（outbox / runner / session-purge / evaluation-coordinator），当前窗口实时输出日志。

.DESCRIPTION
    1. 校验 backend 目录与 agent-platform 环境的 python；
    2. 前台运行 python -m agent_platform.workers.<模块>，Ctrl+C 停止，退出后窗口保持。

.EXAMPLE
    pwsh -File scripts\start-worker.ps1 -Role runner

.EXAMPLE
    pwsh -File scripts\start-worker.ps1 -Role session-purge

.EXAMPLE
    pwsh -File scripts\start-worker.ps1 -Role evaluation-coordinator
#>
[CmdletBinding()]
param(
    [ValidateSet('outbox', 'runner', 'session-purge', 'evaluation-coordinator')]
    [string]$Role = 'runner',
    [switch]$NoPause
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')

$root = Split-Path -Parent $PSScriptRoot
$backendDir = Join-Path $root 'backend'
$module = Get-WorkerModule -Role $Role

Set-WindowTitle "agent-platform worker $Role"
Write-Step "工作目录 $backendDir"

if (-not (Test-Path (Join-Path $backendDir 'src\agent_platform\workers'))) {
    Write-Warn '未找到 backend\src\agent_platform\workers，请确认脚本位于项目根目录的 scripts 下'
    Wait-BeforeClose -NoPause:$NoPause
    exit 1
}

$python = Resolve-ProjectPython -Root $root
Write-Step "python $python"
& $python --version

$exitCode = 0
Push-Location $backendDir
try {
    Write-Step "启动 $module  （Ctrl+C 停止）"
    Write-Host ''
    & $python -m $module
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
    Wait-BeforeClose -NoPause:$NoPause
}

exit $exitCode
