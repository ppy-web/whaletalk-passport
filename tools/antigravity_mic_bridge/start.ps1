<#
.SYNOPSIS
    一键准备独立虚拟环境并启动 WhaleTalk Passport → Antigravity 虚拟麦克风桥接服务。
.EXAMPLE
    .\tools\antigravity_mic_bridge\start.ps1 --ui
    .\tools\antigravity_mic_bridge\start.ps1 --list-devices
    .\tools\antigravity_mic_bridge\start.ps1 --self-test-tone
    .\tools\antigravity_mic_bridge\start.ps1 --prompt-code
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$BridgeArgs
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$VenvDir = Join-Path $RepoRoot '.tools\mic-bridge-venv'
$VenvPython = Join-Path $VenvDir 'Scripts\python.exe'
$Requirements = Join-Path $PSScriptRoot 'requirements.txt'
$StampFile = Join-Path $VenvDir '.requirements.sha256'

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw '未找到 python 命令，请先安装 Python 3.10+ 并加入 PATH。'
}

$pyVersionOk = & python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if ($LASTEXITCODE -ne 0) {
    throw '需要 Python 3.10 或更高版本。'
}

if (-not (Test-Path $VenvPython)) {
    Write-Host "[mic-bridge] 正在创建独立运行环境: $VenvDir"
    & python -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw '创建虚拟环境失败。' }
}

$reqHash = (Get-FileHash -Path $Requirements -Algorithm SHA256).Hash
$installedHash = if (Test-Path $StampFile) { (Get-Content $StampFile -Raw).Trim() } else { '' }

if ($reqHash -ne $installedHash) {
    Write-Host '[mic-bridge] 正在安装/更新依赖 (websockets, sounddevice, numpy)...'
    & $VenvPython -m pip install --disable-pip-version-check -r $Requirements
    if ($LASTEXITCODE -ne 0) { throw '安装 Python 依赖失败。' }
    Set-Content -Path $StampFile -Value $reqHash -Encoding ASCII
}

Push-Location $RepoRoot
try {
    & $VenvPython -m tools.antigravity_mic_bridge @BridgeArgs
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
