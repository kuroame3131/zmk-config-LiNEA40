@echo off
setlocal
cd /d "%~dp0"
set "layer_env=%LOCALAPPDATA%\LiNEA40-Overlay\venv311"
if exist ".venv\Scripts\python.exe" set "layer_env=%CD%\.venv"
if not exist "%layer_env%\Scripts\python.exe" goto setup
"%layer_env%\Scripts\python.exe" -c "import winrt.windows.devices.bluetooth.genericattributeprofile, winrt.windows.devices.enumeration, winrt.windows.storage.streams" >nul 2>&1
if not errorlevel 1 goto launch
:setup
call "%~dp0Setup.cmd" --from-start
if errorlevel 1 exit /b 1
:launch
start "" "%layer_env%\Scripts\pythonw.exe" "%~dp0app.py"
