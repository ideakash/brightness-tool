@echo off
rem Builds dist\BrightnessTool\BrightnessTool.exe and, if Inno Setup 6 is installed,
rem dist\BrightnessTool-Setup.exe. Run from the project folder on Windows.
rem Optional: set APP_VERSION=1.0.0 before running.
cd /d "%~dp0.."
if "%APP_VERSION%"=="" set APP_VERSION=0.3.0
python -m pip install --upgrade pyinstaller -r requirements.txt || exit /b 1
python -m PyInstaller --noconfirm --clean --windowed --onedir --name BrightnessTool ^
  --paths . --hidden-import pystray._win32 --collect-submodules brightness_tool ^
  packaging\launcher.py || exit /b 1
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if defined ISCC "%ISCC%" /DAppVersion=%APP_VERSION% packaging\BrightnessTool.iss || exit /b 1
echo.
echo Built: dist\BrightnessTool\BrightnessTool.exe
if exist dist\BrightnessTool-Setup.exe echo Installer: dist\BrightnessTool-Setup.exe
