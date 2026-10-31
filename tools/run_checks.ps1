# MegaOke — one command that runs every check.
#   pwsh -File tools\run_checks.ps1
# Exit code 0 = all green.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host '== unit tests ==' -ForegroundColor Cyan
python -m unittest discover -s tests -t . -v
if ($LASTEXITCODE -ne 0) { Write-Host 'UNIT TESTS FAILED' -ForegroundColor Red; exit $LASTEXITCODE }

Write-Host '== offscreen UI smoke ==' -ForegroundColor Cyan
$env:QT_QPA_PLATFORM = 'offscreen'
python tools\smoke_ui.py
if ($LASTEXITCODE -ne 0) { Write-Host 'UI SMOKE FAILED' -ForegroundColor Red; exit $LASTEXITCODE }

Write-Host '== startup smoke (real entry point) ==' -ForegroundColor Cyan
python tools\smoke_startup.py
if ($LASTEXITCODE -ne 0) { Write-Host 'STARTUP SMOKE FAILED' -ForegroundColor Red; exit $LASTEXITCODE }

Write-Host '== all checks passed ==' -ForegroundColor Green
exit 0
