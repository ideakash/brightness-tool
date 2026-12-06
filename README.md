# Brightness Tool (v0.3)

Controls the laptop screen and external monitors together or one by one, on Windows 10/11.

## Install

**Easiest (works today):** unzip, then double-click **`Install.bat`**.
It installs for your Windows user only (no admin prompt) and:
* installs Python 3.13 with winget if you don't have Python 3.10+ (python.org download if winget is missing),
* copies the app to `%LOCALAPPDATA%\BrightnessTool` with its own private Python environment,
* adds Start menu and desktop shortcuts, plus an entry in **Settings > Apps** so you can uninstall it like any app,
* starts it.

Run `Install.bat` again to update. If Windows shows "Windows protected your PC" for a downloaded file,
click **More info > Run anyway**.

**Single Setup.exe (no Python at all):** download `BrightnessTool-Setup.exe` from this repo's
**Releases** page. To build it yourself, run `packaging\build_exe.bat` on Windows (PyInstaller + Inno Setup).

## Publishing a release (maintainers)

GitHub builds and publishes the installer for you: **Actions → Release Windows installer → Run workflow**,
type a version (e.g. `1.0.0`), and a few minutes later a public Release with `BrightnessTool-Setup.exe` appears.
Pushing a tag like `v1.0.0` does the same.

**Without installing:** `run.bat` runs it straight from this folder. `--demo` uses simulated screens.

## What it does

1. **Detect.** Finds every screen, then checks how to drive each one:
   the laptop panel through Windows (WMI), external monitors through DDC/CI on the cable.
   It reads the current level, writes it back and times the reply, so you can see which screens work.
2. **Calibrate (the learning step).** A white test box appears on every screen. At three levels
   (10%, 50%, 100% on the reference screen) you slide each other screen until it looks as bright as the reference.
   This builds a curve for each monitor, because 50% on one panel is not the same light as 50% on another.
3. **Control.** One "All screens" slider moves every ticked screen along its curve so they stay matched.
   Each screen also has its own slider. Untick a screen to control it separately.
   Nudging a ticked screen on its own saves an offset for it.
4. **Keeps learning.** It records the level you settle on and the time of day. "Auto" mode moves
   the slider toward your usual level for that hour, slowly, and only after 10 minutes with no manual change.

## Tray icon

Closing the window keeps the app running as a sun icon in the taskbar tray (the ^ area).
Its menu has: Open, All screens (10–100%), Presets (apply, save current, delete),
Follow my learned schedule, Usage timeline, Quit.

## Shortcuts

Offered once after setup, and any time from the tray (Shortcuts…):

* **Laptop Fn brightness keys move all screens.** The Fn keys are handled by the laptop's firmware and
  only change the built-in panel, and Windows doesn't pass them to apps as key presses. Windows does report
  every change to the panel's brightness, so the tool listens for that and moves the external monitors to match.
  Echoes of the tool's own changes are ignored.
* **Keyboard shortcuts:** Ctrl+Alt+Up / Down (all screens ±10), Ctrl+Alt+1 to 9 (presets in A–Z order).
* **Desktop / Start menu shortcut, and Start with Windows** (starts quietly in the tray).

## Presets, timeline and the one-time question

* **Presets** save every screen's level and whether it's linked. Apply them from the window or the tray.
* **Usage timeline** plots each level you settled on against the time of day (blue dots, older ones fade)
  and the pattern learned from them (orange line).
* Once it has at least 8 choices across 3 different days, it asks **once** whether to apply
  the learned pattern automatically. Either answer is remembered. You can switch it later from the tray.

Settings are saved in `%APPDATA%\BrightnessTool\profile.json`.

## If an external monitor shows "Not controllable"

* Turn on **DDC/CI** in the monitor's own on-screen menu (often under Setup or Other).
* Some USB-C docks, DisplayLink adapters and KVM switches do not pass DDC/CI. Try a direct HDMI/DP cable.

## Tests

`python -m unittest discover tests` (uses a simulated monitor backend, runs on any OS).
