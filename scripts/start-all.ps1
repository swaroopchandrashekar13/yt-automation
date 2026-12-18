<#
.SYNOPSIS
  Starts Creator OS and the studio together, in one process.

.DESCRIPTION
      .\start.cmd            on this computer: the dashboard is http://127.0.0.1:8800
      .\start.cmd -Phone     also on your phone, on the same Wi-Fi, with a private link shown here
      .\start.cmd -OnDemand  stop when there's nothing to do, and let Windows start it when the next video is due

  Creator OS (all four channels, Fatal Flaws included) answers on http://127.0.0.1:8000, as it always has.
  Close this window, or press Ctrl+C, to stop it. Work in progress is kept.

  It stays on. Windows starts it (minimized) when you sign in, and every 10 minutes starts it again if it has stopped.
  While a video is being made the computer doesn't go to sleep. Turn the automatic start off with:
      .venv\Scripts\python -m studio keep-on --off
#>
param(
    [switch]$Phone,
    [switch]$NoBrowser,
    [switch]$Background,
    [switch]$StayOn,     # the default now; kept so older shortcuts still work
    [switch]$OnDemand,
    [int]$Port = 8800
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    Write-Host "Not set up yet. Run this first:" -ForegroundColor Yellow
    Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1"
    exit 1
}
if ($Background) { $NoBrowser = $true }

# studio.env holds this computer's own settings (never committed)
$EnvFile = Join-Path $Root "studio.env"
$Local = @{}
if (Test-Path $EnvFile) {
    foreach ($line in Get-Content $EnvFile -Encoding UTF8) {
        if ($line -match '^\s*([A-Z_]+)\s*=\s*(.*)$') { $Local[$Matches[1]] = $Matches[2].Trim().Trim('"') }
    }
}
$Url = if ($Local["CREATOR_OS_URL"]) { $Local["CREATOR_OS_URL"].TrimEnd("/") } else { "http://127.0.0.1:8000" }
$CreatorPort = ([Uri]$Url).Port

function Test-Port([int]$p) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { $c.Connect("127.0.0.1", $p); return $true } catch { return $false } finally { $c.Dispose() }
}

if (Test-Port $Port) {
    Write-Host "It's already running. Opening the dashboard."
    if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$Port" }
    exit 0
}

$BindTo = "127.0.0.1"
if ($Phone) {
    $Key = $Local["STUDIO_ACCESS_KEY"]
    if (-not $Key) {
        $Key = & $Python -c "import secrets; print(secrets.token_urlsafe(18))"
        [System.IO.File]::AppendAllText($EnvFile, "STUDIO_ACCESS_KEY=$Key`r`n")
    }
    $env:STUDIO_ACCESS_KEY = $Key
    $BindTo = "0.0.0.0"
    $Ip = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway -and $_.NetAdapter.Status -eq "Up" } | Select-Object -First 1).IPv4Address.IPAddress
    Write-Host ""
    Write-Host "On your phone (same Wi-Fi), open this private link once:" -ForegroundColor Cyan
    Write-Host "  http://${Ip}:$Port/?key=$Key"
    Write-Host "If Windows asks, allow Python on private networks only."
}

if (-not $NoBrowser) {
    Start-Job -ScriptBlock { param($u) Start-Sleep -Seconds 4; Start-Process $u } -ArgumentList "http://127.0.0.1:$Port" | Out-Null
}
Write-Host ""
Write-Host "Studio: http://127.0.0.1:$Port   Creator OS: $Url" -ForegroundColor Cyan
Write-Host "Close this window or press Ctrl+C to stop." -ForegroundColor Cyan

if (Test-Port $CreatorPort) {
    # A Creator OS started some other way is already on its port: use it, and run the studio on its own.
    Write-Host "Creator OS is already running on port $CreatorPort, so only the studio starts here." -ForegroundColor Yellow
    & $Python -m studio serve --host $BindTo --port $Port
} else {
    $flags = @("-m", "studio", "together", "--host", $BindTo, "--port", "$Port", "--creator-port", "$CreatorPort")
    if ($OnDemand -and -not $StayOn) { $flags += "--on-demand" }
    & $Python @flags
}
