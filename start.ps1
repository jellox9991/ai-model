<#
.SYNOPSIS
  Launch My AI (the one launch command):  .\start.ps1   (or double-click start.bat)

.DESCRIPTION
  - Uses the project's .venv (runs setup.ps1 first if it does not exist yet).
  - Makes sure the Ollama server is running (starts it hidden if needed).
  - Checks that the pinned model is installed (no download; warns and starts anyway - the UI shows the problem).
  - Starts the app on http://127.0.0.1:8765 and opens your browser. Press Ctrl+C in this window to stop.
#>
[CmdletBinding()]
param(
    [int]$Port = 0,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scripts\common.ps1')
$Root = $PSScriptRoot
Set-Location -LiteralPath $Root

if ($Port -le 0) {
    $Port = 8765
    if ($env:MYAI_PORT) { $Port = [int]$env:MYAI_PORT }
}

# ------------------------------------------------------------------ venv
$venvPy = Get-VenvPython
if (-not (Test-Path -LiteralPath $venvPy)) {
    Write-Host "First run: .venv not found, running setup..." -ForegroundColor Yellow
    & (Join-Path $Root 'setup.ps1')
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPy)) {
        Write-Err "Setup did not finish. Fix the problem above and run .\start.ps1 again."
        exit 1
    }
}
# "Activate" the venv for this process (same effect as Activate.ps1, without needing script execution).
$env:VIRTUAL_ENV = Join-Path $Root '.venv'
$env:Path = (Join-Path $Root '.venv\Scripts') + ';' + $env:Path

# ------------------------------------------------------------------ already running?
if (Test-TcpPort '127.0.0.1' $Port) {
    $isMyAi = $false
    try {
        $st = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/status" -TimeoutSec 3 -UseBasicParsing
        if ($st.assistant_name) { $isMyAi = $true }
    } catch { }
    if ($isMyAi) {
        Write-Host "My AI is already running at http://127.0.0.1:$Port - opening it."
        if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$Port" }
        exit 0
    }
    Write-Err "Port $Port is used by another program. Close it, or start on another port:  .\start.ps1 -Port 8766"
    exit 1
}

# ------------------------------------------------------------------ Ollama + model
$model = Get-MyAiModel
$info = Get-ModelInfo $model
if ($info.Tag) {
    if (-not (Test-OllamaServing)) {
        $ollama = Find-Ollama
        if (-not $ollama) {
            Write-Warn "Ollama is not installed. Run .\setup.ps1 (the app will start, but cannot answer)."
        } elseif (-not (Start-OllamaServer $ollama)) {
            Write-Warn "The Ollama server did not start. Open the Ollama app; the UI will show the error until then."
        }
    }
    if (Test-OllamaServing) {
        & $venvPy (Join-Path $Root 'scripts\fetch_model.py') $info.Tag --check-only --quiet
        if ($LASTEXITCODE -ne 0) {
            Write-Warn "Model check did not pass (see above). Starting anyway; the UI shows the problem."
        }
    }
}

# ------------------------------------------------------------------ app
$appArgs = @('-m', 'app', '--port', "$Port")
if ($NoBrowser) { $appArgs += '--no-browser' }
& $venvPy @appArgs
exit $LASTEXITCODE
