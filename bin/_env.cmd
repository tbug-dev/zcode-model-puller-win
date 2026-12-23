@echo off
rem ============================================================
rem  Shared environment setup for the ZCode Model Puller scripts.
rem  Sourced via "call" - sets PY (python) and TOOL (inject_windows.py).
rem
rem  Python lookup order:
rem    1. ZCode's bundled python (works even with no system Python)
rem    2. py launcher
rem    3. python on PATH
rem ============================================================

set "HERE=%~dp0"
for %%I in ("%HERE%..") do set "ROOT=%%~fI"
set "TOOL=%ROOT%\inject_windows.py"

if not exist "%TOOL%" (
    echo [FAILED] inject_windows.py not found at "%TOOL%"
    echo          Please keep bin\ next to inject_windows.py.
    exit /b 1
)

set "PY="

rem ---- 1) ZCode bundled python ----
set "ZP1=%USERPROFILE%\.zcode\preinstalled-tools\production\bin\zcode-python.exe"
if exist "%ZP1%" set "PY=%ZP1%"

rem ZCode install dir may carry its own tools\python
if not defined PY (
    for %%D in ("%ProgramFiles%\ZCode" "%ProgramFiles(x86)%\ZCode" "%LOCALAPPDATA%\Programs\ZCode") do (
        if not defined PY (
            for /d %%V in ("%%~D\resources\tools\python\versions\*") do (
                if not defined PY if exist "%%~V\python\python.exe" set "PY=%%~V\python\python.exe"
            )
        )
    )
)

rem ---- 2) py launcher (skip Microsoft Store stub) ----
if not defined PY (
    where py >nul 2>&1
    if not errorlevel 1 (
        py -V >nul 2>&1
        if not errorlevel 1 set "PY=py"
    )
)

rem ---- 3) python on PATH (must actually run; the Store alias is a 0-byte
rem         stub that fails with 9009 and must not be selected) ----
if not defined PY (
    where python >nul 2>&1
    if not errorlevel 1 (
        python -c "import sys" >nul 2>&1
        if not errorlevel 1 set "PY=python"
    )
)

if not defined PY (
    echo [FAILED] Python not found.
    echo          Install Python 3, or make sure ZCode is installed so its
    echo          bundled python is available at:
    echo          %USERPROFILE%\.zcode\preinstalled-tools\production\bin\zcode-python.exe
    exit /b 1
)

exit /b 0
