@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" --ui %*
if errorlevel 1 (
    echo.
    echo [WhaleTalk Passport] Launch failed. Please check the message above.
    pause
)
