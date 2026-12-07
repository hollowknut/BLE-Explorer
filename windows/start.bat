@echo off
rem Start BLE Explorer on Windows and open its page in your browser.
rem
rem   Double-click this file, or run:  windows\start.bat [--port 8771] [--no-browser]
rem
rem The first run makes a .venv folder next to ble_explorer.py and installs
rem bleak and aiohttp into it, which needs the internet once. The explorer then
rem runs in this window: stop it with Ctrl+C, or close the window.
setlocal
title BLE Explorer
pushd "%~dp0.." || goto lost
if not exist "ble_explorer.py" goto lost

set "VENV_PY=.venv\Scripts\python.exe"
if not exist "%VENV_PY%" goto find_python
"%VENV_PY%" -c "import bleak, aiohttp" 2>nul && goto run
"%VENV_PY%" -m pip --version >nul 2>&1 && goto install

:find_python
rem Python 3.10 or newer: the py launcher first (python.org's installer adds it), then python.
set "BASE_PY=py -3"
%BASE_PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" 2>nul && goto make_venv
set "BASE_PY=python"
%BASE_PY% -c "import sys; sys.exit(sys.version_info < (3, 10))" 2>nul && goto make_venv
echo.
echo BLE Explorer needs Python 3.10 or newer, and none was found.
echo Install it from https://www.python.org/downloads/ and run this again.
echo.
pause
exit /b 2

:make_venv
echo Setting up .venv for BLE Explorer, the first time only ...
%BASE_PY% -m venv --clear .venv
if errorlevel 1 goto failed

:install
echo Installing bleak and aiohttp into .venv ...
"%VENV_PY%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed

:run
"%VENV_PY%" ble_explorer.py --open %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" pause
exit /b %CODE%

:failed
echo.
echo Setup did not finish: the lines above say why.
pause
exit /b 1

:lost
echo Cannot find ble_explorer.py. Keep start.bat in the windows folder beside it.
pause
exit /b 1
