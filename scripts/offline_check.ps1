<#
.SYNOPSIS
  Verify that chat and Project mode work without the internet (wrapper for scripts\offline_check.py).

.DESCRIPTION
  Run after setup:  powershell -ExecutionPolicy Bypass -File .\scripts\offline_check.ps1
  For a true unplugged test: turn off Wi-Fi / unplug Ethernet, then run it again.
  Check a different model:  .\scripts\offline_check.ps1 -Model qwen3:14b
#>
param([string]$Model = "")
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'common.ps1')
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root

$venvPy = Get-VenvPython
if (-not (Test-Path -LiteralPath $venvPy)) {
    Write-Err "No .venv found. Run .\setup.ps1 first."
    exit 1
}
if (-not $Model) { $Model = Get-MyAiModel }
$info = Get-ModelInfo $Model
if ($info.Tag -and -not (Test-OllamaServing)) {
    $ollama = Find-Ollama
    if (-not (Start-OllamaServer $ollama)) {
        Write-Err "Ollama is not running. Open the Ollama app (or run 'ollama serve') and try again."
        exit 1
    }
}
& $venvPy (Join-Path $Root 'scripts\offline_check.py') --model $Model
exit $LASTEXITCODE
