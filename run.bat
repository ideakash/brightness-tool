@echo off
cd /d "%~dp0"
rem First run: install the tray icon libraries (pystray, Pillow) if missing.
python -c "import pystray, PIL" 2>nul || python -m pip install --user -r requirements.txt
start "" pythonw -m brightness_tool %*
