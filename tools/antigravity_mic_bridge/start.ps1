<#
.SYNOPSIS
    一键准备独立虚拟环境并启动 WhaleTalk Passport 无线虚拟麦克风桥接与中文网页控制台。
.EXAMPLE
    .\start.ps1 --ui
    .\start.ps1 --list-devices
    .\start.ps1 --self-test-tone
    .\start.ps1 --multi --prompt-code
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$BridgeArgs
)

$ErrorActionPreference = 'Stop'

function Resolve-PythonCommand {
    $candidates = @(
        @{ Exe = 'python'; Prefix = @() },
        @{ Exe = 'py'; Prefix = @('-3') }
    )
    foreach ($item in $candidates) {
        $cmd = Get-Command $item.Exe -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        try {
            $prefixArgs = @($item.Prefix)
            $checkArgs = $prefixArgs + @('-c', 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)')
            & $item.Exe @checkArgs 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) {
                return @{ Exe = $item.Exe; Prefix = $prefixArgs }
            }
        }
        catch {
            continue
        }
    }
    throw (
        "未找到可用的 Python 3.10+。请先从 https://www.python.org/downloads/ 下载安装 Python 3.10 或更高版本，" +
        "并在安装向导底部勾选 'Add python.exe to PATH' 后重新打开本窗口重试。"
    )
}

$pyInfo = Resolve-PythonCommand
$PyExe = $pyInfo.Exe
$PyPrefix = @($pyInfo.Prefix)

$IsStandaloneBundle = Test-Path (Join-Path $PSScriptRoot 'antigravity_mic_bridge\__init__.py')
if ($IsStandaloneBundle) {
    $RunRoot = $PSScriptRoot
    $ModuleName = 'antigravity_mic_bridge'
    $Requirements = Join-Path $PSScriptRoot 'antigravity_mic_bridge\requirements.txt'
    $VenvDir = if ($env:WHALETALK_MIC_BRIDGE_VENV) { $env:WHALETALK_MIC_BRIDGE_VENV } else { Join-Path $RunRoot '.venv' }
    $DefaultConfigPath = Join-Path $RunRoot 'config\mic-bridge-ui-config.json'
}
else {
    $RunRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
    $ModuleName = 'tools.antigravity_mic_bridge'
    $Requirements = Join-Path $PSScriptRoot 'requirements.txt'
    $VenvDir = if ($env:WHALETALK_MIC_BRIDGE_VENV) { $env:WHALETALK_MIC_BRIDGE_VENV } else { Join-Path $RunRoot '.tools\mic-bridge-venv' }
    $DefaultConfigPath = Join-Path $RunRoot '.tools\mic-bridge-ui-config.json'
}

$VenvPython = Join-Path $VenvDir 'Scripts\python.exe'
$StampFile = Join-Path $VenvDir '.requirements.sha256'

if (-not (Test-Path $VenvPython)) {
    Write-Host "[mic-bridge] 正在创建独立运行环境: $VenvDir"
    $venvArgs = $PyPrefix + @('-m', 'venv', $VenvDir)
    & $PyExe @venvArgs
    if ($LASTEXITCODE -ne 0) { throw '创建 Python 虚拟环境失败。' }
}

$reqHash = (Get-FileHash -Path $Requirements -Algorithm SHA256).Hash
$installedHash = if (Test-Path $StampFile) { (Get-Content $StampFile -Raw).Trim() } else { '' }

if ($reqHash -ne $installedHash) {
    Write-Host '[mic-bridge] 正在安装/更新依赖 (websockets, sounddevice, numpy)...'
    & $VenvPython -m pip install --disable-pip-version-check -r $Requirements
    if ($LASTEXITCODE -ne 0) {
        Write-Host '[mic-bridge] 提示：若网络连接 PyPI 较慢或失败，可先执行：' -ForegroundColor Yellow
        Write-Host '  $env:PIP_INDEX_URL = "https://pypi.tuna.tsinghua.edu.cn/simple"' -ForegroundColor Yellow
        Write-Host '  然后再重新双击 start-console.bat 或运行 .\start.ps1 --ui。' -ForegroundColor Yellow
        throw '安装 Python 依赖失败。'
    }
    Set-Content -Path $StampFile -Value $reqHash -Encoding ASCII
}

if (-not $env:WHALETALK_MIC_BRIDGE_CONFIG) {
    $env:WHALETALK_MIC_BRIDGE_CONFIG = $DefaultConfigPath
}

Push-Location $RunRoot
try {
    & $VenvPython -m $ModuleName @BridgeArgs
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
