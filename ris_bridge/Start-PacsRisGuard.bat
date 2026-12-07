@echo off
chcp 65001 >nul
setlocal
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and $_.CommandLine -like '*pacs_ris_guard.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
start "" pythonw "%~dp0pacs_ris_guard.py"
if errorlevel 1 (
    python "%~dp0pacs_ris_guard.py"
    pause
)
