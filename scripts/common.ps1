# Shared helpers for setup.ps1 / start.ps1 / offline_check.ps1.
# Compatible with Windows PowerShell 5.1 and PowerShell 7. Keep this file ASCII-only
# (PowerShell 5.1 reads BOM-less scripts in the system code page).

$script:MyAiRoot = Split-Path -Parent $PSScriptRoot

# Never send localhost requests from this PowerShell process through a system proxy.
try { [System.Net.WebRequest]::DefaultWebProxy = $null } catch { }

function Write-Step([string]$Text) {
    Write-Host ""
    Write-Host "==> $Text" -ForegroundColor Cyan
}

function Write-Warn([string]$Text) {
    Write-Host "WARNING: $Text" -ForegroundColor Yellow
}

function Write-Err([string]$Text) {
    Write-Host "ERROR: $Text" -ForegroundColor Red
}

function Confirm-YesNo([string]$Question) {
    # Default is No. Only "y" or "yes" counts as consent.
    # In a non-interactive host (powershell -NonInteractive, scheduled task, CI) Read-Host throws;
    # treat that as "No" instead of aborting with a stack trace.
    try {
        $answer = Read-Host "$Question [y/N]"
    } catch {
        Write-Host "$Question [y/N] -> no answer possible (non-interactive session), treating as No."
        return $false
    }
    if ($null -eq $answer) { return $false }
    return ($answer.Trim() -match '^(y|yes)$')
}

function Update-SessionPath {
    # Pick up PATH changes made by an installer without opening a new window.
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = (@($machine, $user) | Where-Object { $_ }) -join ';'
}

function Test-TcpPort([string]$HostName, [int]$Port, [int]$TimeoutMs = 700) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $ar = $client.BeginConnect($HostName, $Port, $null, $null)
        if ($ar.AsyncWaitHandle.WaitOne($TimeoutMs)) {
            $client.EndConnect($ar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Get-OllamaUri {
    $url = 'http://127.0.0.1:11434'
    if ($env:MYAI_OLLAMA_URL) {
        $url = $env:MYAI_OLLAMA_URL
    } else {
        try {
            $s = Get-Content -Raw -Path (Join-Path $script:MyAiRoot 'config\settings.default.json') | ConvertFrom-Json
            if ($s.ollama -and $s.ollama.base_url) { $url = $s.ollama.base_url }
        } catch { }
    }
    return [System.Uri]$url
}

function Find-Ollama {
    $cmd = Get-Command 'ollama' -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @()
    if ($env:LOCALAPPDATA) { $candidates += (Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe') }
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles 'Ollama\ollama.exe') }
    foreach ($c in $candidates) {
        if (Test-Path -LiteralPath $c) { return $c }
    }
    return $null
}

function Test-OllamaServing {
    $u = Get-OllamaUri
    return (Test-TcpPort $u.Host $u.Port)
}

function Start-OllamaServer([string]$OllamaExe, [int]$WaitSeconds = 30) {
    # Returns $true when the Ollama API port answers.
    if (Test-OllamaServing) { return $true }
    $u = Get-OllamaUri
    if (@('127.0.0.1', 'localhost', '::1', '[::1]') -notcontains $u.Host) {
        Write-Warn "MYAI_OLLAMA_URL points at $($u.Host), which is not this computer. Start Ollama there."
        return $false
    }
    if (-not $OllamaExe) { return $false }
    Write-Host "Starting the Ollama server in the background (hidden window)..."
    Start-Process -FilePath $OllamaExe -ArgumentList 'serve' -WindowStyle Hidden | Out-Null
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 500
        if (Test-OllamaServing) { return $true }
    }
    return $false
}

function Get-MyAiModel {
    # The configured model: data\settings.json (Settings dialog) overrides config\settings.default.json.
    if ($env:MYAI_MODEL) { return $env:MYAI_MODEL }
    $model = 'qwen3:8b'
    try {
        $s = Get-Content -Raw -Path (Join-Path $script:MyAiRoot 'config\settings.default.json') | ConvertFrom-Json
        if ($s.model) { $model = $s.model }
    } catch { }
    $userSettings = Join-Path $script:MyAiRoot 'data\settings.json'
    if (Test-Path -LiteralPath $userSettings) {
        try {
            $u = Get-Content -Raw -Path $userSettings | ConvertFrom-Json
            if ($u.model) { $model = $u.model }
        } catch { }
    }
    return $model
}

function Get-ModelInfo([string]$Model) {
    # Returns @{ Tag = <ollama tag or $null>; Backend = ...; SizeGb = ...; License = ... }
    $info = @{ Tag = $Model; Backend = 'ollama'; SizeGb = $null; License = $null }
    try {
        $reg = Get-Content -Raw -Path (Join-Path $script:MyAiRoot 'config\models.json') | ConvertFrom-Json
        $p = $reg.models.PSObject.Properties[$Model]
        if ($p) {
            if ($p.Value.backend) { $info.Backend = $p.Value.backend }
            if ($p.Value.ollama_tag) { $info.Tag = $p.Value.ollama_tag }
            if ($p.Value.approx_size_gb) { $info.SizeGb = $p.Value.approx_size_gb }
            if ($p.Value.license) { $info.License = $p.Value.license }
        }
    } catch { }
    if ($info.Backend -ne 'ollama') { $info.Tag = $null; return $info }
    try {
        $lock = Get-Content -Raw -Path (Join-Path $script:MyAiRoot 'config\models.lock.json') | ConvertFrom-Json
        $l = $lock.models.PSObject.Properties[$info.Tag]
        if ($l) {
            if ($l.Value.approx_size_gb) { $info.SizeGb = $l.Value.approx_size_gb }
            if ($l.Value.license) { $info.License = $l.Value.license }
            $info.Digest = $l.Value.digest
        }
    } catch { }
    return $info
}

function Get-VenvPython {
    return (Join-Path $script:MyAiRoot '.venv\Scripts\python.exe')
}
