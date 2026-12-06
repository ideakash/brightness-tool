# Brightness Tool

Control the brightness of your laptop screen and all your external monitors from one place on Windows 10/11, together or one by one.

## ⬇️ Download

### [**Download BrightnessTool-Setup.exe for Windows**](https://github.com/ideakash/brightness-tool/releases/latest/download/BrightnessTool-Setup.exe)

1. Run `BrightnessTool-Setup.exe`. **Nothing else to install:** no Python, no admin rights.
2. If Windows shows "Windows protected your PC", click **More info → Run anyway** (the installer isn't code-signed yet).
3. Brightness Tool opens and finds your screens. Follow the two short setup steps.

All versions: [Releases page](https://github.com/ideakash/brightness-tool/releases). To uninstall, go to **Settings → Apps**.

## Screenshots

**One slider for every screen**, with per-screen sliders and presets:

![Main window: All screens slider, per-screen sliders and presets](docs/screenshots/03-control.png)

**Match your screens by eye** during the two-step setup:

![Calibration: matching each monitor to the reference screen](docs/screenshots/02-calibrate.png)

**Learns your habits** and shows them on a timeline:

![Usage timeline: brightness chosen through the day and the learned pattern](docs/screenshots/04-timeline.png)

More in [docs/screenshots](docs/screenshots).

## What it does

1. **Finds your screens.** It finds the laptop screen and every external monitor and checks which ones it can control.
2. **Matches them by eye.** A white box appears on every screen. At three levels you slide each screen until it looks as bright as the others.
   It does this because 50% on one monitor isn't the same light as 50% on another.
3. **One slider for everything.** "All screens" moves every screen together and keeps them matched.
   Each screen also has its own slider. Untick a screen to control it separately.
4. **Learns your habits.** It notes the brightness you choose at each time of day and shows it on a timeline.
   Once it has seen a pattern, it asks you **once** whether to follow it automatically.

### Tray icon

Closing the window keeps it running as a ☀ icon in the taskbar tray (the ^ area). From there you can open it, set all
screens to a level, apply or save **presets**, turn the learned schedule on or off, see the usage timeline, or quit.

### Shortcuts

It offers these once after setup, and you can change them any time from the tray:

* **Laptop brightness keys (Fn) move all screens.** Your external monitors follow whenever the laptop screen changes.
* **Ctrl+Alt+Up / Down:** all screens brighter or dimmer. **Ctrl+Alt+1 to 9:** apply your presets.
* Desktop and Start menu shortcuts, and **Start with Windows**, which opens it quietly in the tray.

### If an external monitor shows "Not controllable"

* Turn on **DDC/CI** in the monitor's own on-screen menu (often under Setup or Other).
* Some USB-C docks, DisplayLink adapters and KVM switches don't pass DDC/CI through. Try a direct HDMI or DisplayPort cable.

Your settings are saved in `%APPDATA%\BrightnessTool\profile.json`.

---

## For developers

You only need this section if you want to run or change the source code. **Normal users should use the Download link above.**

* **Run from source** (needs Python 3.10+): `run.bat`, or `python -m brightness_tool`. Add `--demo` to use simulated screens.
* **Install from source:** `Install.bat` sets up Python if needed and installs to `%LOCALAPPDATA%\BrightnessTool`.
* **Tests:** `python -m unittest discover tests`. They use simulated monitors, so they run on any OS.
* **Build the installer locally:** `packaging\build_exe.bat` (PyInstaller + Inno Setup 6).
* **Publish a release:** push a tag such as `v1.0.1`, or go to **Actions → Release Windows installer → Run workflow**.
  GitHub builds `BrightnessTool-Setup.exe` and attaches it to a new Release, and the Download link above updates automatically.

How it works: the laptop panel is controlled through WMI (`WmiMonitorBrightnessMethods`) and external monitors through
DDC/CI VCP code 0x10 (`dxva2.dll`). Fn-key changes are picked up from `WmiMonitorBrightnessEvent`.
