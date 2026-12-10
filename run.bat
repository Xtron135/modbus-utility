@echo off
rem Modbus Utility launcher for Windows.
rem
rem   run.bat              start (sets up .venv on first run, after asking)
rem   run.bat --check      report environment status only
rem   run.bat --yes        non-interactive first-run setup
rem   run.bat --manual     print manual setup commands
rem   run.bat --repair     rebuild .venv from the lock file
rem
rem Set MODBUS_UTILITY_PYTHON=C:\path\to\python.exe to force an interpreter.
rem .venv creation, version verification and installation are done by the
rem shared Python bootstrap (modbus_utility\setup), identical to run.sh.
setlocal EnableExtensions

rem 1. Locate the project directory (folder of this script).
cd /d "%~dp0"

rem 2. Find Python 3.11+ : explicit override, then the py launcher (tested
rem    versions first), then python.exe on PATH.
set "PYCMD="
set "PYCHECK=import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"

if defined MODBUS_UTILITY_PYTHON (
    "%MODBUS_UTILITY_PYTHON%" -c "%PYCHECK%" >nul 2>&1 && set "PYCMD="%MODBUS_UTILITY_PYTHON%""
    if not defined PYCMD (
        echo MODBUS_UTILITY_PYTHON is not a working Python 3.11+: "%MODBUS_UTILITY_PYTHON%"
        exit /b 4
    )
    goto :found
)

where py >nul 2>&1
if not errorlevel 1 (
    for %%V in (3.13 3.12 3.11 3.14 3.15) do (
        if not defined PYCMD (
            py -%%V -c "%PYCHECK%" >nul 2>&1 && set "PYCMD=py -%%V"
        )
    )
)
if defined PYCMD goto :found

rem "python" may be the Microsoft Store stub; the version test rejects it.
python -c "%PYCHECK%" >nul 2>&1 && set "PYCMD=python"
if defined PYCMD goto :found

echo Modbus Utility needs Python 3.11 or newer, but none was found.
echo.
echo Install it with:
echo   winget install --id Python.Python.3.12 -e
echo or download it from https://www.python.org/downloads/windows/
echo (enable "Add python.exe to PATH" and the "py launcher").
echo See docs\INSTALLATION.md for details.
exit /b 4

:found
rem 3-7. Check/create .venv, verify locked versions, install (with consent), launch.
%PYCMD% "%~dp0main.py" %*
exit /b %ERRORLEVEL%
