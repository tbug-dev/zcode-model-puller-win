@echo off
setlocal EnableExtensions
chcp 65001 >nul
title ZCode Model Puller - Status

call "%~dp0_env.cmd"
if errorlevel 1 (
    echo.
    pause >nul
    exit /b 1
)

"%PY%" -I "%TOOL%" --status
echo.
pause
