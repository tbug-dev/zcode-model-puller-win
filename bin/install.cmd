@echo off
setlocal EnableExtensions
chcp 65001 >nul
title ZCode Model Puller - Install

call "%~dp0_env.cmd"
if errorlevel 1 (
    echo.
    pause >nul
    exit /b 1
)

echo ==========================================================
echo   ZCode "Auto-pull models" button - Windows installer
echo ==========================================================
echo.

rem ---- 1. Make sure ZCode is fully closed ----
call :count_zcode
if not "%ZCODE_COUNT%"=="0" (
    echo   Detected %ZCODE_COUNT% running ZCode process^(es^).
    echo   app.asar is locked while ZCode runs, so it must be closed first.
    echo.
    choice /c YN /m "  Close ZCode now"
    if errorlevel 2 goto :cancelled
    echo   Closing ZCode ...
    taskkill /im ZCode.exe /f >nul 2>&1
    call :wait_exit 60
    if not "%ZCODE_COUNT%"=="0" (
        echo.
        echo   [FAILED] ZCode is still running. Quit it manually and re-run.
        goto :fail
    )
    echo   All ZCode processes closed.
    echo.
)

rem ---- 2. Back up and inject ----
echo   Backing up original app.asar and injecting ...
echo.
"%PY%" -I "%TOOL%" --install
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
    if "%RC%"=="2" (
        echo   [NOTE] app.asar is still locked. Quit ZCode completely and retry.
    ) else (
        echo   [FAILED] Install did not complete ^(exit %RC%^). Original files untouched.
    )
    rem also restart ZCode on failure so it does not look broken
    call :start_zcode
    goto :fail
)

rem ---- 3. Restart ZCode ----
call :start_zcode

echo.
echo   Done. In ZCode open:
echo     Settings - Model Settings - Custom Provider - Add model
echo   An "Auto-pull models" button should appear next to "Add model".
echo.
echo   This window closes automatically in 5 seconds.
timeout /t 5 /nobreak >nul
exit /b 0

:cancelled
echo.
echo   Cancelled. Nothing was changed.
timeout /t 5 /nobreak >nul
exit /b 1

:fail
echo.
echo   Press any key to close.
pause >nul
exit /b 1

rem ================= helpers =================
:count_zcode
set "ZCODE_COUNT=0"
for /f %%i in ('tasklist /fi "imagename eq ZCode.exe" /nh ^| find /c "ZCode.exe"') do set "ZCODE_COUNT=%%i"
exit /b 0

:wait_exit
set /a _tries=0
:wait_loop
call :count_zcode
if "%ZCODE_COUNT%"=="0" exit /b 0
set /a _tries+=1
if %_tries% GEQ %1 exit /b 1
ping -n 2 127.0.0.1 >nul
goto :wait_loop

:start_zcode
rem Ask the Python helper for the real ZCode.exe path instead of hardcoding
rem directories. A temp file is used because the path may contain spaces,
rem which breaks a plain FOR /F over a quoted command.
set "ZCODE_EXE="
set "ZEXE_TMP=%TEMP%\zcode_exe_path.txt"
del /q "%ZEXE_TMP%" >nul 2>&1
"%PY%" -I "%TOOL%" --print-exe > "%ZEXE_TMP%" 2>nul
if exist "%ZEXE_TMP%" set /p ZCODE_EXE=<"%ZEXE_TMP%"
del /q "%ZEXE_TMP%" >nul 2>&1
if not defined ZCODE_EXE (
    echo   Please start ZCode manually.
    exit /b 0
)
if not exist "%ZCODE_EXE%" (
    echo   Please start ZCode manually.
    exit /b 0
)
echo   Starting ZCode ...
rem Launch via explorer.exe: it has no console, so ZCode starts with NO console
rem attached. Using "start" here would make ZCode inherit this cmd window, which
rem both floods the window with host logs and dies when the window is closed.
explorer.exe "%ZCODE_EXE%"
exit /b 0
