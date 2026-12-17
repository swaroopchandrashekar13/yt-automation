<#
.SYNOPSIS
  Starts Creator OS (research and scripts) and the studio (video, uploads, dashboard) together.

.DESCRIPTION
      .\start.cmd            on this computer: http://127.0.0.1:8800
      .\start.cmd -Phone     also on your phone, on the same Wi-Fi, with a private link shown here

  Both run in this one window. Close it, or press Ctrl+C, to stop both. Work in progress is kept and
  carries on the next time you start.

  Creator OS uses port 8010, so it doesn't collide with another Creator OS on port 8000.
#>
param(
    [switch]$Phone,
    [switch]$NoBrowser,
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

# studio.env holds this computer's own settings (never committed)
$EnvFile = Join-Path $Root "studio.env"
$Local = @{}
if (Test-Path $EnvFile) {
    foreach ($line in Get-Content $EnvFile -Encoding UTF8) {
        if ($line -match '^\s*([A-Z_]+)\s*=\s*(.*)$') { $Local[$Matches[1]] = $Matches[2].Trim().Trim('"') }
    }
}
$Home2 = if ($Local["CREATOR_OS_HOME"]) { $Local["CREATOR_OS_HOME"] } else { Join-Path (Split-Path -Parent $Root) "ai-creator-os" }
$Url = if ($Local["CREATOR_OS_URL"]) { $Local["CREATOR_OS_URL"].TrimEnd("/") } else { "http://127.0.0.1:8010" }
$CreatorPort = ([Uri]$Url).Port

function Test-Port([int]$p) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { $c.Connect("127.0.0.1", $p); return $true } catch { return $false } finally { $c.Dispose() }
}

if (Test-Port $Port) {
    Write-Host "Something is already running on port $Port, most likely the studio itself. Opening it." -ForegroundColor Yellow
    if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$Port" }
    exit 0
}

$Logs = Join-Path $Root "output\logs"
New-Item -ItemType Directory -Force $Logs | Out-Null
$Creator = $null
try {
    $Backend = Join-Path $Home2 "backend"
    if (Test-Port $CreatorPort) {
        Write-Host "Creator OS is already running on port $CreatorPort."
    } elseif (-not (Test-Path (Join-Path $Backend ".env"))) {
        Write-Host "Creator OS isn't set up at $Home2, so no new scripts can be written. Run scripts\setup.ps1." -ForegroundColor Yellow
    } else {
        $CreatorPython = Join-Path $Backend ".venv\Scripts\python.exe"
        if (-not (Test-Path $CreatorPython)) { $CreatorPython = $Python }
        $Creator = Start-Process -FilePath $CreatorPython -WorkingDirectory $Backend -NoNewWindow -PassThru `
            -ArgumentList @("-m", "uvicorn", "creator_os.api.main:app", "--host", "127.0.0.1", "--port", "$CreatorPort") `
            -RedirectStandardOutput (Join-Path $Logs "creator-os.log") -RedirectStandardError (Join-Path $Logs "creator-os-errors.log")
        Write-Host "Starting Creator OS..." -NoNewline
        $up = $false
        foreach ($i in 1..60) {
            if ($Creator.HasExited) { break }
            if (Test-Port $CreatorPort) { $up = $true; break }
            Start-Sleep -Milliseconds 500
        }
        if ($up) { Write-Host " ready." }
        else { Write-Host " it didn't start. See output\logs\creator-os-errors.log. The studio works without it, but no new scripts are written." -ForegroundColor Yellow }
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
    Write-Host ""
    Write-Host "Studio: http://127.0.0.1:$Port   (close this window or press Ctrl+C to stop both apps)" -ForegroundColor Cyan
    if (-not $NoBrowser) {
        Start-Job -ScriptBlock { param($u) Start-Sleep -Seconds 3; Start-Process $u } -ArgumentList "http://127.0.0.1:$Port" | Out-Null
    }
    & $Python -m studio serve --host $BindTo --port $Port
} finally {
    if ($Creator -and -not $Creator.HasExited) {
        # /T: the venv's python.exe starts the real one as a child
        & taskkill.exe /PID $Creator.Id /T /F 2>&1 | Out-Null
    }
}
