@echo off
setlocal EnableExtensions
chcp 65001 >nul
title ZCode Model Puller - Restore

call "%~dp0_env.cmd"
if errorlevel 1 (
    echo.
    pause >nul
    exit /b 1
)

echo ==========================================================
echo   ZCode "Auto-pull models" button - Restore original
echo ==========================================================
echo.
echo   This restores app.asar from app.asar.original.bak.
echo   The "Auto-pull models" button will be removed.
echo.
choice /c YN /m "  Confirm restore"
if errorlevel 2 goto :cancelled

call :count_zcode
if not "%ZCODE_COUNT%"=="0" (
    echo   Detected %ZCODE_COUNT% running ZCode process^(es^).
    choice /c YN /m "  Close ZCode now"
    if errorlevel 2 goto :cancelled
    taskkill /im ZCode.exe /f >nul 2>&1
    call :wait_exit 60
    if not "%ZCODE_COUNT%"=="0" (
        echo   [FAILED] ZCode is still running. Quit it manually and retry.
        goto :fail
    )
)

echo.
"%PY%" -I "%TOOL%" --restore
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
    echo   [FAILED] Restore did not complete ^(exit %RC%^).
    goto :fail
)

call :start_zcode
echo   Done. ZCode is back to the original build.
pause
exit /b 0

:cancelled
echo.
echo   Cancelled.
pause
exit /b 1

:fail
echo.
pause
exit /b 1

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
rem Ask the Python helper for the real ZCode.exe path (path may contain spaces,
rem so a temp file is used instead of FOR /F over a quoted command).
set "ZCODE_EXE="
set "ZEXE_TMP=%TEMP%\zcode_exe_path.txt"
del /q "%ZEXE_TMP%" >nul 2>&1
"%PY%" -I "%TOOL%" --print-exe > "%ZEXE_TMP%" 2>nul
if exist "%ZEXE_TMP%" set /p ZCODE_EXE=<"%ZEXE_TMP%"
del /q "%ZEXE_TMP%" >nul 2>&1
if not defined ZCODE_EXE exit /b 0
if not exist "%ZCODE_EXE%" exit /b 0
echo   Starting ZCode ...
rem Launch via explorer.exe (no console) so ZCode does not inherit this cmd window.
explorer.exe "%ZCODE_EXE%"
exit /b 0
