@echo off
rem MegaOke - run every check. No PowerShell execution policy needed.
rem Usage:  tools\run_checks.cmd
setlocal
cd /d "%~dp0.."

echo == unit tests ==
python -m unittest discover -s tests -t .
if errorlevel 1 goto :failed

echo == offscreen UI smoke ==
set "QT_QPA_PLATFORM=offscreen"
python tools\smoke_ui.py
if errorlevel 1 goto :failed

echo == startup smoke (real entry point) ==
python tools\smoke_startup.py
if errorlevel 1 goto :failed

echo == all checks passed ==
exit /b 0

:failed
echo.
echo CHECKS FAILED
exit /b 1
