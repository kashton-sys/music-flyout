@echo off
setlocal
title Remove Music Flyout for Windows
set "APP=%LOCALAPPDATA%\NowPlayingFlyout"
rem Ask the running copy to close itself (removes its tray icon properly)...
if exist "%APP%\venv\Scripts\pythonw.exe" start "" /wait "%APP%\venv\Scripts\pythonw.exe" "%APP%\now_playing_flyout.pyw" --quit
timeout /t 2 /nobreak >nul
rem ...and stop it the hard way only if it is still there.
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*now_playing_flyout.pyw*' } | Invoke-CimMethod -MethodName Terminate | Out-Null"
if exist "%APP%\shortcuts.ps1" powershell -NoProfile -ExecutionPolicy Bypass -File "%APP%\shortcuts.ps1" -Remove
timeout /t 1 /nobreak >nul
rmdir /s /q "%APP%" 2>nul
reg delete "HKCU\Software\NowPlayingFlyout" /f >nul 2>nul
echo Music Flyout for Windows has been removed.
pause
