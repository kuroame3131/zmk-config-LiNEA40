@echo off
setlocal
cd /d "%~dp0"
set "layer_env=%LOCALAPPDATA%\LiNEA40-Overlay\venv311"
if exist ".venv\Scripts\python.exe" set "layer_env=%CD%\.venv"
if exist "%layer_env%\Scripts\python.exe" goto install
py -3.11 -m venv "%layer_env%" || goto fail
:install
"%layer_env%\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt" || goto fail
"%layer_env%\Scripts\python.exe" -c "import winrt.windows.devices.bluetooth.genericattributeprofile, winrt.windows.devices.enumeration, winrt.windows.storage.streams" || goto fail
if /i "%~1"=="--from-start" exit /b 0
echo Setup complete. Open Start.cmd.
pause
exit /b 0
:fail
echo Bluetooth setup failed. See the error above.
pause
exit /b 1
