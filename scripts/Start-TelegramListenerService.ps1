[CmdletBinding()]
param(
    [string]$ServiceName = 'ChatLensTelegramListener',
    [string]$NssmPath = '',
    [string]$PythonPath = ''
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'NssmServiceControl.ps1')
$repoRoot = Split-Path -Parent $PSScriptRoot
$logRoot = Join-Path $repoRoot 'logs\services'
if (-not $PythonPath) {
    $parentRoot = Split-Path -Parent $repoRoot
    $PythonPath = @(
        (Join-Path $repoRoot 'venv\Scripts\python.exe'),
        (Join-Path $parentRoot 'venv\Scripts\python.exe')
    ) | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}

if (-not $NssmPath) {
    $nssmCommand = Get-Command nssm.exe -ErrorAction SilentlyContinue
    $NssmPath = @(
        $env:NSSM_PATH,
        $(if ($nssmCommand) { $nssmCommand.Source }),
        'C:\ProgramData\chocolatey\bin\nssm.exe',
        'C:\ProgramData\chocolatey\lib\NSSM\tools\nssm.exe',
        'C:\tools\nssm\nssm.exe'
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -First 1
}

if (-not (Test-Path -LiteralPath $NssmPath -PathType Leaf)) {
    throw 'NSSM was not found. Install it with "choco install nssm -y", pass -NssmPath, or set NSSM_PATH.'
}
if ([string]::IsNullOrWhiteSpace($PythonPath) -or -not (Test-Path -LiteralPath $PythonPath -PathType Leaf)) {
    throw 'Python was not found in a repository or sibling venv. Pass -PythonPath explicitly.'
}
if (-not (Test-Path -LiteralPath (Join-Path $repoRoot 'manage.py') -PathType Leaf)) {
    throw "manage.py was not found under '$repoRoot'."
}

$service = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
if ($service -and $service.Status -eq 'Running') {
    Write-Host "$ServiceName is already running."
    exit 0
}
if ($service) {
    Stop-NssmServiceForConfiguration -NssmPath $NssmPath -ServiceName $ServiceName
}

New-Item -ItemType Directory -Path $logRoot -Force | Out-Null
$arguments = 'manage.py run_telegram_listener'
if (-not $service) {
    & $NssmPath install $ServiceName $PythonPath $arguments
    if ($LASTEXITCODE -ne 0) { throw "NSSM could not install $ServiceName." }
}

$settings = @(
    @('Application', $PythonPath),
    @('AppDirectory', $repoRoot),
    @('AppParameters', $arguments),
    @('DisplayName', 'ChatLens Telegram Listener'),
    @('Description', 'Keeps connected personal Telegram accounts synced into the Telegram Inbox and sends queued replies.'),
    @('Start', 'SERVICE_AUTO_START'),
    @('AppExit', 'Default', 'Restart'),
    @('AppRestartDelay', '5000'),
    @('AppStopMethodSkip', '0'),
    @('AppStopMethodConsole', '30000'),
    @('AppStopMethodWindow', '30000'),
    @('AppStopMethodThreads', '30000'),
    @('AppStdout', (Join-Path $logRoot 'telegram-listener.out.log')),
    @('AppStderr', (Join-Path $logRoot 'telegram-listener.err.log')),
    @('AppRotateFiles', '1'),
    @('AppRotateOnline', '1'),
    @('AppRotateBytes', '10485760')
)
foreach ($setting in $settings) {
    & $NssmPath set $ServiceName @setting | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Failed to configure NSSM setting '$($setting[0])'." }
}

Start-NssmServiceSafely -NssmPath $NssmPath -ServiceName $ServiceName | Out-Null
Write-Host "$ServiceName is running and syncing Telegram accounts."
