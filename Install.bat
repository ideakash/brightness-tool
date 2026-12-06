@echo off
title Brightness Tool installer
echo Installing Brightness Tool for this Windows user (no admin needed)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\install.ps1"
if errorlevel 1 (
  echo.
  echo Installation failed. See the message above.
  pause
  exit /b 1
)
timeout /t 4 >nul
