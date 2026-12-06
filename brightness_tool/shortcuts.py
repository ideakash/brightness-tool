"""Keyboard shortcuts, laptop Fn-key mirroring and Windows shortcuts (.lnk).

Laptop Fn brightness keys
-------------------------
The Fn+brightness keys are handled by the laptop's firmware/driver and change
only the built-in panel. Windows does not deliver them to apps as key presses,
but it does raise a WMI event (WmiMonitorBrightnessEvent) whenever the panel's
brightness changes. We listen for that event and move the other screens to
match, so the Fn keys effectively control every screen.

Global shortcuts
----------------
Registered with RegisterHotKey, so they work from any app:
  Ctrl+Alt+Up / Down   all screens +10 / -10
  Ctrl+Alt+1 ... 9     apply preset 1..9 (alphabetical order)
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading

CREATE_NO_WINDOW = 0x08000000

_PS_WATCH = r"""
$ErrorActionPreference = 'Stop'
Register-CimIndicationEvent -Namespace root/WMI -ClassName WmiMonitorBrightnessEvent -SourceIdentifier BTWatch | Out-Null
while ($true) {
  $e = Wait-Event -SourceIdentifier BTWatch
  [Console]::Out.WriteLine([int]$e.SourceEventArgs.NewEvent.Brightness)
  [Console]::Out.Flush()
  Remove-Event -EventIdentifier $e.EventIdentifier
}
"""


class LaptopKeyWatcher:
    """Calls on_change(level) whenever the built-in panel's brightness changes."""

    def __init__(self, on_change):
        self.on_change = on_change
        self.proc = None
        self.thread = None

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        try:
            self.proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_WATCH],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                creationflags=CREATE_NO_WINDOW)
        except OSError:
            return False
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        return True

    def _read(self):
        for line in self.proc.stdout:
            line = line.strip()
            if line.isdigit():
                try:
                    self.on_change(int(line))
                except Exception:
                    pass

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.kill()


class GlobalHotkeys:
    """Registers system-wide hotkeys; calls on_hotkey(name) on a background thread."""

    MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
    VK_UP, VK_DOWN = 0x26, 0x28
    WM_HOTKEY, WM_QUIT = 0x0312, 0x0012

    def __init__(self, on_hotkey):
        self.on_hotkey = on_hotkey
        self.thread = None
        self.thread_id = None
        self.failed: list[str] = []   # shortcuts another app already owns

    def bindings(self):
        mods = self.MOD_CONTROL | self.MOD_ALT
        b = {1: ("up", mods, self.VK_UP, "Ctrl+Alt+Up"),
             2: ("down", mods, self.VK_DOWN, "Ctrl+Alt+Down")}
        for n in range(1, 10):
            b[10 + n] = (f"preset{n}", mods | self.MOD_NOREPEAT, 0x30 + n, f"Ctrl+Alt+{n}")
        return b

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(ready,), daemon=True)
        self.thread.start()
        ready.wait(2)
        return True

    def _run(self, ready):
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32")
        self.thread_id = kernel32.GetCurrentThreadId()
        binds = self.bindings()
        for hid, (_, mods, vk, label) in binds.items():
            if not user32.RegisterHotKey(None, hid, mods, vk):
                self.failed.append(label)
        ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == self.WM_HOTKEY and msg.wParam in binds:
                try:
                    self.on_hotkey(binds[msg.wParam][0])
                except Exception:
                    pass
        for hid in binds:
            user32.UnregisterHotKey(None, hid)

    def stop(self):
        if self.thread_id:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, self.WM_QUIT, 0, 0)


# ---------------------------------------------------------------------------
# .lnk shortcuts (desktop, Start menu, start with Windows)
# ---------------------------------------------------------------------------
def _folder(kind: str) -> str:
    appdata = os.environ.get("APPDATA", "")
    if kind == "desktop":
        return os.path.join(os.path.expanduser("~"), "Desktop")
    if kind == "startmenu":
        return os.path.join(appdata, r"Microsoft\Windows\Start Menu\Programs")
    if kind == "startup":
        return os.path.join(appdata, r"Microsoft\Windows\Start Menu\Programs\Startup")
    raise ValueError(kind)


def shortcut_path(kind: str) -> str:
    return os.path.join(_folder(kind), "Brightness Tool.lnk")


def has_shortcut(kind: str) -> bool:
    return sys.platform == "win32" and os.path.exists(shortcut_path(kind))


def create_shortcut(kind: str) -> str:
    """Create a .lnk that starts the tool with pythonw (no console window)."""
    pkg_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    exe = sys.executable
    tray = " --tray" if kind == "startup" else ""
    if getattr(sys, "frozen", False):          # packaged BrightnessTool.exe
        target, args = exe, tray.strip()
        pkg_dir = os.path.dirname(exe)
    else:
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        target = pyw if os.path.exists(pyw) else exe
        args = "-m brightness_tool" + tray
    path = shortcut_path(kind)
    q = lambda s: s.replace("'", "''")
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(path)}');"
          f"$s.TargetPath='{q(target)}';$s.Arguments='{q(args)}';"
          f"$s.WorkingDirectory='{q(pkg_dir)}';"
          f"$s.Description='Brightness Tool';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   check=True, creationflags=CREATE_NO_WINDOW, capture_output=True)
    return path


def remove_shortcut(kind: str):
    p = shortcut_path(kind)
    if os.path.exists(p):
        os.remove(p)
