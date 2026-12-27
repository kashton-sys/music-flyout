@echo off
setlocal
cd /d "%~dp0"
title Music Flyout for Windows setup
echo Setting up Music Flyout for Windows...
echo.

set "PY="
for %%V in (3.13 3.12 3.11) do (
    if not defined PY (
        py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V"
    )
)
if not defined PY (
    python -c "import sys; assert (3, 9) <= sys.version_info[:2] <= (3, 13)" >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo Python 3.11, 3.12 or 3.13 is needed first.
    echo   1. Go to https://www.python.org/downloads/windows/ and install Python 3.13
    echo   2. In the installer, tick "Add python.exe to PATH"
    echo   3. Run this setup again.
    echo.
    pause
    exit /b 1
)

set "APP=%LOCALAPPDATA%\NowPlayingFlyout"
if not exist "%APP%" mkdir "%APP%"

rem If an older copy is running, ask it to close (so it leaves no ghost tray icon).
if exist "%APP%\venv\Scripts\pythonw.exe" if exist "%APP%\now_playing_flyout.pyw" (
    start "" /wait "%APP%\venv\Scripts\pythonw.exe" "%APP%\now_playing_flyout.pyw" --quit
    timeout /t 2 /nobreak >nul
)

rem Skip the slow download if the add-ons are already installed and unchanged.
fc /b requirements.txt "%APP%\installed.txt" >nul 2>nul || goto :install
"%APP%\venv\Scripts\python.exe" -c "import PySide6.QtWidgets, pycaw, winrt.windows.media.control" >nul 2>nul || goto :install
echo Add-ons are already installed, skipping the download.
goto :copy

:install
echo Creating a private Python environment...
%PY% -m venv "%APP%\venv" || goto :failed
echo Downloading the add-ons it needs (this can take a few minutes)...
rem Use the add-ons in the packs folder; download only if they do not fit this Python.
"%APP%\venv\Scripts\python.exe" -m pip install --disable-pip-version-check --no-index --find-links packs -r requirements.txt || "%APP%\venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto :failed
copy /y requirements.txt "%APP%\installed.txt" >nul

:copy
copy /y now_playing_flyout.pyw "%APP%\" >nul || goto :failed
copy /y shortcuts.ps1 "%APP%\" >nul
rem Remove the AI upscaler an earlier version installed, and its saved pictures.
rmdir /s /q "%APP%\upscaler" 2>nul
rmdir /s /q "%APP%\upscaled" 2>nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%APP%\shortcuts.ps1" -AppDir "%APP%" || goto :failed

start "" "%APP%\venv\Scripts\pythonw.exe" "%APP%\now_playing_flyout.pyw"
echo.
echo Done! Music Flyout for Windows is running and starts automatically when you sign in.
echo Find it in the Start menu as "Music Flyout for Windows". To remove it, run uninstall.bat.
echo.
pause
exit /b 0

:failed
echo.
echo Setup did not finish. Check your internet connection and try again.
pause
exit /b 1
