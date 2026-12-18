<#
.SYNOPSIS
  Starts the studio dashboard (http://127.0.0.1:8800) and opens it in your browser.

.DESCRIPTION
      powershell -ExecutionPolicy Bypass -File scripts\start.ps1
      powershell -ExecutionPolicy Bypass -File scripts\start.ps1 -WithCreatorOs

  -WithCreatorOs also starts Creator OS's server (http://127.0.0.1:8000) in a second
  window, from the same .venv. Press Ctrl+C in a window to stop it.
#>
param(
    [switch]$WithCreatorOs,
    [string]$CreatorOsPath = "",
    [int]$Port = 8800,
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Host "The workspace isn't set up yet. Run first:" -ForegroundColor Yellow
    Write-Host "  powershell -ExecutionPolicy Bypass -File scripts\setup.ps1"
    exit 1
}

if ($WithCreatorOs) {
    if (-not $CreatorOsPath) {
        $CreatorOsPath = Join-Path (Split-Path -Parent $Root) "ai-creator-os"
        $local = Join-Path $Root "studio.env"
        if (Test-Path $local) {
            $line = Get-Content $local | Where-Object { $_ -like "CREATOR_OS_HOME=*" } | Select-Object -First 1
            if ($line) { $CreatorOsPath = $line.Substring("CREATOR_OS_HOME=".Length) }
        }
    }
    $backend = Join-Path $CreatorOsPath "backend"
    if (-not (Test-Path $backend)) { Write-Host "Creator OS not found at $CreatorOsPath" -ForegroundColor Red; exit 1 }
    if (-not (Test-Path (Join-Path $CreatorOsPath "dashboard\dist"))) {
        Write-Host "note: Creator OS's web dashboard isn't built, so only its API runs. Building it needs Node.js (free):" -ForegroundColor Yellow
        Write-Host "      cd $CreatorOsPath\dashboard; npm ci; npm run build"
    }
    Start-Process -FilePath $VenvPy -WorkingDirectory $backend `
        -ArgumentList @("-m", "uvicorn", "creator_os.api.main:app", "--host", "127.0.0.1", "--port", "8000")
    Write-Host "Creator OS: http://127.0.0.1:8000 (in its own window)"
}

if (-not $NoBrowser) {
    # Open the page a moment after the server starts.
    Start-Job -ScriptBlock { param($u) Start-Sleep -Seconds 3; Start-Process $u } -ArgumentList "http://127.0.0.1:$Port" | Out-Null
}
& $VenvPy -m studio serve --port $Port
