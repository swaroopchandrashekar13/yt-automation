<#
.SYNOPSIS
  One-time setup of the studio workspace on Windows: shared Python environment for
  both repos, tool checks, the free Kokoro voice model, and Creator OS's .env.

.DESCRIPTION
  Run from the yt-automation folder:
      powershell -ExecutionPolicy Bypass -File scripts\setup.ps1

  It installs nothing outside this folder unless you add -InstallTools, which uses
  winget to install Python 3.13, FFmpeg and eSpeak NG (all free). Without it, missing
  tools are listed with the winget command to run yourself. It's safe to run again.

.PARAMETER CreatorOsPath
  Where ai-creator-os is cloned. Default: next to this repo (..\ai-creator-os).

.PARAMETER InstallTools
  Install missing Python, FFmpeg and eSpeak NG with winget.

.PARAMETER SkipVoiceModel
  Don't download the Kokoro voice model (about 350 MB) now.
#>
param(
    [string]$CreatorOsPath = "",
    [switch]$InstallTools,
    [switch]$SkipVoiceModel
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
if (-not $CreatorOsPath) { $CreatorOsPath = Join-Path (Split-Path -Parent $Root) "ai-creator-os" }

function Step($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "ok      $t" -ForegroundColor Green }
function Note($t) { Write-Host "note    $t" -ForegroundColor Yellow }
function Miss($t) { Write-Host "MISSING $t" -ForegroundColor Red }

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}

function Find-Python {
    foreach ($cand in @(@("py", "-3.13"), @("py", "-3.12"), @("py", "-3.11"), @("python"))) {
        $exe = $cand[0]
        $pre = @($cand | Select-Object -Skip 1)
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        try {
            $out = & $exe @pre -c "import sys; print(int(sys.version_info[:2] >= (3, 11)))" 2>$null
            if ($LASTEXITCODE -eq 0 -and "$out".Trim() -eq "1") { return ,(@($exe) + $pre) }
        } catch { }
    }
    return $null
}

function Winget-Install($id, $what) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Miss "winget isn't available, so install $what yourself (see WINDOWS.md)."
        return
    }
    Write-Host "Installing $what with winget ($id)..."
    winget install --id $id -e --accept-package-agreements --accept-source-agreements
    Refresh-Path
}

# --- Python --------------------------------------------------------------------
Step "Python 3.11 or newer"
$py = Find-Python
if (-not $py -and $InstallTools) {
    Winget-Install "Python.Python.3.13" "Python 3.13"
    $py = Find-Python
}
if (-not $py) {
    Miss "Python 3.11+ not found. Install it with:  winget install --id Python.Python.3.13 -e"
    Write-Host "Then run this script again."
    exit 1
}
Ok ("Python: " + ($py -join " "))

# --- shared virtual environment -----------------------------------------------------
Step "Shared Python environment (.venv) for the studio and Creator OS"
$VenvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    $exe = $py[0]; $pre = @($py | Select-Object -Skip 1)
    & $exe @pre -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Couldn't create .venv" }
}
& $VenvPy -m pip install --upgrade pip --quiet
$reqs = @("-r", "requirements.txt")
$HasCreatorOs = Test-Path (Join-Path $CreatorOsPath "backend\pyproject.toml")
if ($HasCreatorOs) {
    $reqs += @("-r", (Join-Path $CreatorOsPath "backend\requirements.txt"))
} else {
    Note "ai-creator-os not found at $CreatorOsPath. The studio works without it; pass -CreatorOsPath to link it."
}
Write-Host "Installing packages (the first time takes a few minutes)..."
& $VenvPy -m pip install @reqs
if ($LASTEXITCODE -ne 0) { throw "pip install failed (see the lines above)" }
if ($HasCreatorOs) {
    & $VenvPy -m pip install -e (Join-Path $CreatorOsPath "backend") --quiet
    if ($LASTEXITCODE -ne 0) { throw "Installing Creator OS into .venv failed" }
    Ok "Creator OS installed into .venv (editable, so your changes there are picked up)"
    # Creator OS gets its own port, so it never mixes with another one on port 8000.
    $studioEnv = Join-Path $Root "studio.env"
    if (-not ((Test-Path $studioEnv) -and (Select-String -Path $studioEnv -Pattern '^CREATOR_OS_URL=' -Quiet))) {
        [System.IO.File]::AppendAllText($studioEnv, "CREATOR_OS_URL=http://127.0.0.1:8010`r`n")
    }
    $default = Join-Path (Split-Path -Parent $Root) "ai-creator-os"
    if ((Resolve-Path $CreatorOsPath).Path -ne $default) {
        # Tell the studio where Creator OS lives (studio.env is never committed).
        $keep = @(Get-Content $studioEnv -Encoding UTF8 | Where-Object { $_ -notlike "CREATOR_OS_HOME=*" })
        [System.IO.File]::WriteAllLines($studioEnv, [string[]](@("CREATOR_OS_HOME=$((Resolve-Path $CreatorOsPath).Path)") + $keep))
        Note "Creator OS isn't next to this repo; wrote its path to studio.env. Edit the second folder in creator-studio.code-workspace to match."
    }
}
Ok "Packages installed"

# --- FFmpeg and eSpeak NG -----------------------------------------------------------
Step "FFmpeg (required) and eSpeak NG (optional draft voice)"
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue) -and $InstallTools) { Winget-Install "Gyan.FFmpeg" "FFmpeg" }
if (Get-Command ffmpeg -ErrorAction SilentlyContinue) { Ok "ffmpeg" }
else { Miss "ffmpeg. Install it with:  winget install --id Gyan.FFmpeg -e   then open a new terminal." }

$espeak = Join-Path $env:ProgramFiles "eSpeak NG\espeak-ng.exe"
$hasEspeak = (Get-Command espeak-ng -ErrorAction SilentlyContinue) -or (Test-Path $espeak)
if (-not $hasEspeak -and $InstallTools) { Winget-Install "eSpeak-NG.eSpeak-NG" "eSpeak NG"; $hasEspeak = Test-Path $espeak }
if ($hasEspeak) { Ok "espeak-ng" }
else { Note "espeak-ng not found (only used if Kokoro isn't set up):  winget install --id eSpeak-NG.eSpeak-NG -e" }

# --- Kokoro voice model ---------------------------------------------------------------
Step "Kokoro voice model (free, runs on this computer)"
if ($SkipVoiceModel) { Note "Skipped. Run later:  .venv\Scripts\python -m studio setup" }
else {
    & $VenvPy -m studio setup
    if ($LASTEXITCODE -ne 0) { Note "Voice model download didn't finish. Run again later:  .venv\Scripts\python -m studio setup" }
}

# --- Creator OS settings ------------------------------------------------------------------
if ($HasCreatorOs) {
    Step "Creator OS settings (backend\.env)"
    $envFile = Join-Path $CreatorOsPath "backend\.env"
    if (Test-Path $envFile) {
        Note "backend\.env already exists, so it was left as it is."
        Note "To share the studio's voice model, set CREATOR_OS_KOKORO_MODEL_PATH=$Root\models\kokoro-v1.0.onnx and CREATOR_OS_KOKORO_VOICES_PATH=$Root\models\voices-v1.0.bin there."
    } else {
        $lines = Get-Content (Join-Path $CreatorOsPath ".env.example") -Encoding UTF8
        $token = & $VenvPy -c "import secrets; print(secrets.token_urlsafe(32))"
        $key = & $VenvPy -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
        $set = @{
            "CREATOR_OS_OWNER_TOKEN"         = $token
            "CREATOR_OS_ENCRYPTION_KEY"      = $key
            "CREATOR_OS_KOKORO_MODEL_PATH"   = "$Root\models\kokoro-v1.0.onnx"
            "CREATOR_OS_KOKORO_VOICES_PATH"  = "$Root\models\voices-v1.0.bin"
            "CREATOR_OS_CALIBRATION_PRIVACY" = "private"
            "CREATOR_OS_PRIVATE_ONLY"        = "true"
            "CREATOR_OS_STUDIO_DIR"          = "$Root"
        }
        $out = foreach ($l in $lines) {
            $k = ($l -split "=", 2)[0].Trim()
            if ($set.ContainsKey($k)) { "$k=$($set[$k])"; $set.Remove($k) } else { $l }
        }
        $out += $set.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }
        [System.IO.File]::WriteAllLines($envFile, [string[]]$out)  # UTF-8 without a BOM
        Ok "Wrote backend\.env with a new owner token and encryption key (kept only on this computer)"
        Note "The Creator OS dashboard asks for the owner token: it's the CREATOR_OS_OWNER_TOKEN line in backend\.env."
    }
}

# --- final check ----------------------------------------------------------------------------
Step "Checking everything"
& $VenvPy -m studio doctor
Write-Host ""
Write-Host "Next: open creator-studio.code-workspace in VS Code, or start both apps with" -ForegroundColor Cyan
Write-Host "      .\start.cmd"
Write-Host "To upload, connect your channels first (WINDOWS.md, 'Connect your channels')."
