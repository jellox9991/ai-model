<#
.SYNOPSIS
  One-time setup for My AI on Windows.

.DESCRIPTION
  1. Checks for Python 3.11+ (offers the winget command and asks before installing).
  2. Creates .venv in this folder and installs the Python packages there (project-local, nothing system-wide).
  3. Checks for Ollama (offers the official download page / winget id and asks before installing).
  4. Makes sure the Ollama server is running (starts "ollama serve" hidden if needed).
  5. Downloads the PINNED model version through Ollama (asks first, showing the size) and checks its digest
     against config\models.lock.json.

  Run it from this folder:
    powershell -ExecutionPolicy Bypass -File .\setup.ps1
    powershell -ExecutionPolicy Bypass -File .\setup.ps1 -Model qwen3:14b

  Nothing is installed system-wide without asking you first.
#>
[CmdletBinding()]
param(
    [string]$Model = "",
    # Answer "yes" to the project-local questions (model download, recording the digest).
    # System-wide installs (Python, Ollama) are ALWAYS asked.
    [switch]$AssumeYes
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'scripts\common.ps1')
$Root = $PSScriptRoot
Set-Location -LiteralPath $Root

function Confirm-Local([string]$Question) {
    if ($AssumeYes) { Write-Host "$Question [y/N] y (-AssumeYes)"; return $true }
    return (Confirm-YesNo $Question)
}

function Get-PythonVersion([string]$Exe, [string[]]$PreArgs) {
    # Returns [version] or $null. Local 'Continue' so stderr from a broken python never aborts setup.
    $ErrorActionPreference = 'Continue'
    try {
        $out = & $Exe @PreArgs -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0) { return $null }
        $line = "$($out | Select-Object -First 1)".Trim()
        if ($line -match '^(\d+)\.(\d+)$') { return [version]("{0}.{1}" -f $Matches[1], $Matches[2]) }
    } catch { }
    return $null
}

function Find-Python {
    # Returns @{ Exe = ...; PreArgs = @(...); Version = [version] } for Python >= 3.11, or $null.
    $candidates = @()
    if (Get-Command 'py' -ErrorAction SilentlyContinue) {
        foreach ($v in @('3.13', '3.12', '3.11')) { $candidates += , @('py', @("-$v")) }
        $candidates += , @('py', @('-3'))
    }
    foreach ($name in @('python', 'python3')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        # Skip the Microsoft Store alias stub (it opens the Store instead of running Python).
        if ($cmd -and ($cmd.Source -notlike '*\WindowsApps\*')) { $candidates += , @($cmd.Source, @()) }
    }
    foreach ($c in $candidates) {
        $exe = $c[0]
        $pre = [string[]]$c[1]
        $ver = Get-PythonVersion $exe $pre
        if ($ver -and $ver -ge [version]'3.11') { return @{ Exe = $exe; PreArgs = $pre; Version = $ver } }
    }
    return $null
}

Write-Host "My AI setup  (folder: $Root)" -ForegroundColor Green

# ------------------------------------------------------------------ 1. Python
Write-Step "Checking for Python 3.11 or newer"
$venvPy = Get-VenvPython
$py = $null
if (-not (Test-Path -LiteralPath $venvPy)) {
    $py = Find-Python
    if (-not $py) {
        Write-Warn "Python 3.11+ was not found."
        $wingetCmd = 'winget install -e --id Python.Python.3.12'
        if (Get-Command 'winget' -ErrorAction SilentlyContinue) {
            Write-Host "It can be installed with:  $wingetCmd"
            Write-Host "(or download it from https://www.python.org/downloads/windows/ )"
            if (Confirm-YesNo "Install Python 3.12 now with winget? This installs software on your PC") {
                & winget install -e --id Python.Python.3.12
                Update-SessionPath
                $py = Find-Python
            }
        } else {
            Write-Host "Download and install Python 3.12 from https://www.python.org/downloads/windows/"
        }
        if (-not $py) {
            Write-Err "Python 3.11+ is still not available. Install it, open a NEW PowerShell window, and run setup again."
            exit 1
        }
    }
    Write-Host ("Using Python {0} ({1} {2})" -f $py.Version, $py.Exe, ($py.PreArgs -join ' '))

    # -------------------------------------------------------------- 2. venv
    Write-Step "Creating the project-local virtual environment (.venv)"
    $pyExe = $py.Exe
    $pyPre = [string[]]$py.PreArgs
    & $pyExe @pyPre -m venv (Join-Path $Root '.venv')
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPy)) {
        Write-Err "Could not create .venv."
        exit 1
    }
} else {
    $ver = Get-PythonVersion $venvPy @()
    Write-Host "Found existing .venv (Python $ver)"
    if (-not $ver -or $ver -lt [version]'3.11') {
        Write-Err "The existing .venv uses Python $ver. Delete the .venv folder and run setup again."
        exit 1
    }
}

Write-Step "Installing Python packages into .venv (project-local)"
& $venvPy -m pip install --disable-pip-version-check -q --upgrade pip
& $venvPy -m pip install --disable-pip-version-check -r (Join-Path $Root 'requirements.txt') -r (Join-Path $Root 'scripts\requirements-scripts.txt')
if ($LASTEXITCODE -ne 0) {
    Write-Err "pip install failed (see the messages above). Check your internet connection and run setup again."
    exit 1
}

# ------------------------------------------------------------------ 3. Ollama
if (-not $Model) { $Model = Get-MyAiModel }
$info = Get-ModelInfo $Model
if (-not $info.Tag) {
    Write-Step "Model '$Model' uses the '$($info.Backend)' backend - Ollama is not needed for it."
} else {
    Write-Step "Checking for Ollama (the local model runtime)"
    $ollama = Find-Ollama
    if (-not $ollama) {
        Write-Warn "Ollama is not installed."
        Write-Host "Official download page:  https://ollama.com/download/windows"
        if (Get-Command 'winget' -ErrorAction SilentlyContinue) {
            Write-Host "Or with winget:          winget install -e --id Ollama.Ollama"
            if (Confirm-YesNo "Install Ollama now with winget? This installs software on your PC") {
                & winget install -e --id Ollama.Ollama
                Update-SessionPath
                $ollama = Find-Ollama
            }
        }
        if (-not $ollama) {
            Write-Err "Ollama is not available. Install it from https://ollama.com/download/windows and run setup again."
            exit 1
        }
    }
    Write-Host "Ollama: $ollama"

    # -------------------------------------------------------------- 4. Ollama server
    Write-Step "Making sure the Ollama server is running"
    if (-not (Start-OllamaServer $ollama)) {
        $u = Get-OllamaUri
        Write-Err "The Ollama server did not answer on $($u.Host):$($u.Port). Open the Ollama app (or run 'ollama serve') and run setup again."
        exit 1
    }
    Write-Host "Ollama is serving."

    # -------------------------------------------------------------- 5. pinned model
    $tag = $info.Tag
    Write-Step "Model: $tag"
    $fetch = Join-Path $Root 'scripts\fetch_model.py'
    & $venvPy $fetch $tag --check-only --quiet
    $code = $LASTEXITCODE
    if ($code -eq 2) {
        $size = 'several'
        if ($info.SizeGb) { $size = "about $($info.SizeGb)" }
        Write-Host "The model is not downloaded yet. Download size: $size GB (license: $($info.License))."
        if (-not (Confirm-Local "Download $tag now via Ollama?")) {
            Write-Warn "Skipped the model download. Run setup again when you are ready."
            exit 1
        }
        & $venvPy $fetch $tag
        $code = $LASTEXITCODE
    }
    if ($code -eq 4) {
        Write-Err "The installed $tag does not match the pinned digest (see above). Setup stops here so you can decide."
        exit 4
    } elseif ($code -ne 0) {
        Write-Err "Model check failed (exit code $code)."
        exit $code
    }
    $info = Get-ModelInfo $Model
    if (-not $info.Digest) {
        Write-Host ""
        Write-Host "No digest is pinned for $tag yet. Recording it makes future setups detect if the tag moves upstream."
        if (Confirm-Local "Record the installed digest in config\models.lock.json?") {
            & $venvPy $fetch $tag --record
        }
    }
}

Write-Host ""
Write-Host "Setup complete." -ForegroundColor Green
Write-Host "Launch My AI with:   .\start.ps1      (or double-click start.bat)"
Write-Host "Then open:           http://127.0.0.1:8765"
Write-Host "Optional offline check (run it again with the internet disconnected):"
Write-Host "  powershell -ExecutionPolicy Bypass -File .\scripts\offline_check.ps1"
exit 0
