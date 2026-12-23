@echo off
rem ============================================================
rem  Non-interactive installer. Runs fully detached.
rem
rem  The critical detail: after taskkill, Windows may take a moment
rem  to release the app.asar handle. We therefore poll the exclusive
rem  open until it actually succeeds instead of injecting right after
rem  the process count hits zero.
rem ============================================================
setlocal EnableExtensions

set "LOG=%TEMP%\zcode-model-puller-install.log"
set "OUT=%TEMP%\zp_install_out.txt"
set "ASAR="

rem Resolve the repo root (parent of bin\). Note: assign directly inside the
rem for loop - going through an intermediate "%~dp0.." variable loses the
rem directory and yields "E:\\inject_windows.py".
for %%I in ("%~dp0..") do set "ROOT=%%~fI"
set "TOOL=%ROOT%\inject_windows.py"

if exist "%LOG%" del /q "%LOG%" >nul 2>&1

call "%~dp0_env.cmd" >nul 2>&1
if not defined PY ( where py >nul 2>&1 && py -V >nul 2>&1 && set "PY=py" )
if not defined PY ( where python >nul 2>&1 && python -c "import sys" >nul 2>&1 && set "PY=python" )

>"%LOG%" echo [%DATE% %TIME%] installer started
>>"%LOG%" echo   PY=%PY%
>>"%LOG%" echo   TOOL=%TOOL%

if not defined PY      ( >>"%LOG%" echo   [FAILED] python not found & goto :end )
if not exist "%TOOL%"  ( >>"%LOG%" echo   [FAILED] inject_windows.py not found & goto :end )

rem ---- resolve app.asar via the tool (handles any install location) ----
set "ASAR_TMP=%TEMP%\zp_asar_path.txt"
del /q "%ASAR_TMP%" >nul 2>&1
"%PY%" -I "%TOOL%" --print-asar > "%ASAR_TMP%" 2>nul
if exist "%ASAR_TMP%" set /p ASAR=<"%ASAR_TMP%"
del /q "%ASAR_TMP%" >nul 2>&1
if not defined ASAR ( >>"%LOG%" echo   [FAILED] could not locate app.asar & goto :end )
if not exist "%ASAR%" ( >>"%LOG%" echo   [FAILED] app.asar not found: %ASAR% & goto :end )
>>"%LOG%" echo   ASAR=%ASAR%

rem ---- 1) grace period -------------------------------------------
>>"%LOG%" echo   waiting 15s before closing ZCode
ping -n 16 127.0.0.1 >nul

rem ---- 2) close ZCode --------------------------------------------
taskkill /im ZCode.exe >nul 2>&1
>>"%LOG%" echo   graceful close requested
ping -n 5 127.0.0.1 >nul
taskkill /im ZCode.exe /f >nul 2>&1
>>"%LOG%" echo   force close issued

rem ---- 3) wait for the file lock to be released -------------------
rem  Poll with the same exclusive-open check the installer uses.
set /a lockwait=0
:lockloop
set /a lockwait+=1
"%PY%" -I "%~dp0lock_probe.py" "%ASAR%" >nul 2>&1
if errorlevel 1 (
    if %lockwait% LSS 25 (
        if %lockwait%==1 >>"%LOG%" echo   app.asar still locked, waiting for handle release...
        ping -n 2 127.0.0.1 >nul
        goto :lockloop
    )
    >>"%LOG%" echo   [WARN] lock did not clear after %lockwait% checks, trying install anyway
) else (
    >>"%LOG%" echo   app.asar unlocked after %lockwait% check(s)
)

rem ---- 4) inject once --------------------------------------------
"%PY%" -I "%TOOL%" --install >"%OUT%" 2>&1
set "RC=%ERRORLEVEL%"
>>"%LOG%" echo   install rc=%RC%
type "%OUT%" >>"%LOG%"
del /q "%OUT%" >nul 2>&1

if "%RC%"=="0" ( >>"%LOG%" echo   [OK] injected ) else ( >>"%LOG%" echo   [FAILED] rc=%RC% )

rem ---- 5) relaunch -----------------------------------------------
set "ZCODE_EXE="
set "ZEXE_TMP=%TEMP%\zcode_exe_path.txt"
del /q "%ZEXE_TMP%" >nul 2>&1
"%PY%" -I "%TOOL%" --print-exe > "%ZEXE_TMP%" 2>nul
if exist "%ZEXE_TMP%" set /p ZCODE_EXE=<"%ZEXE_TMP%"
del /q "%ZEXE_TMP%" >nul 2>&1
if defined ZCODE_EXE if exist "%ZCODE_EXE%" (
    explorer.exe "%ZCODE_EXE%"
    >>"%LOG%" echo   relaunched: %ZCODE_EXE%
) else (
    >>"%LOG%" echo   [WARN] ZCode.exe not found
)

:end
>>"%LOG%" echo [%DATE% %TIME%] installer finished
endlocal
