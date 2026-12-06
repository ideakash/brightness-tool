"""Monitor detection and brightness I/O.

Two ways to change brightness on Windows:
  * Laptop (internal) panel: WMI class WmiMonitorBrightnessMethods (root/WMI).
  * External monitors: DDC/CI over the video cable, VCP code 0x10 (luminance),
    through dxva2.dll (GetVCPFeatureAndVCPFeatureReply / SetVCPFeature).

Everything here is stdlib only (ctypes + a PowerShell call for WMI), so the tool
runs on a stock Python install with no pip packages.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

VCP_BRIGHTNESS = 0x10


@dataclass
class Monitor:
    uid: str                 # stable id used to key saved calibration
    name: str                # friendly name shown in the UI
    kind: str                # "laptop" | "ddc" | "unsupported"
    rect: tuple = (0, 0, 0, 0)   # left, top, right, bottom in desktop pixels
    min_value: int = 0
    max_value: int = 100
    current: int | None = None
    latency_ms: float | None = None   # measured during detection
    note: str = ""
    handle: object = field(default=None, repr=False)  # backend private

    @property
    def controllable(self) -> bool:
        return self.kind in ("laptop", "ddc")

    # brightness is exposed to the rest of the app as 0..100
    def to_raw(self, pct: float) -> int:
        pct = max(0.0, min(100.0, pct))
        return round(self.min_value + (self.max_value - self.min_value) * pct / 100.0)

    def to_pct(self, raw: int) -> int:
        span = max(1, self.max_value - self.min_value)
        return round((raw - self.min_value) * 100.0 / span)


class Backend:
    def detect(self) -> list[Monitor]:
        raise NotImplementedError

    def get(self, mon: Monitor) -> int | None:
        """Return brightness 0..100 or None if it cannot be read."""
        raise NotImplementedError

    def set(self, mon: Monitor, pct: int) -> bool:
        raise NotImplementedError

    def close(self):
        pass


# --------------------------------------------------------------------------
# Fake backend: used by tests and by `python -m brightness_tool --demo`
# --------------------------------------------------------------------------
class FakeBackend(Backend):
    def __init__(self, n_external: int = 2, laptop: bool = True):
        self.values: dict[str, int] = {}
        self.layout = []
        x = 0
        if laptop:
            self.layout.append(("laptop", "Built-in display", (x, 0, x + 1920, 1080)))
            x += 1920
        for i in range(n_external):
            self.layout.append(("ddc", f"External monitor {i + 1}", (x, 0, x + 2560, 1440)))
            x += 2560

    def detect(self):
        mons = []
        for i, (kind, name, rect) in enumerate(self.layout):
            uid = f"FAKE{i}"
            self.values.setdefault(uid, 60)
            mons.append(Monitor(uid=uid, name=name, kind=kind, rect=rect,
                                current=self.values[uid], latency_ms=1.0))
        return mons

    def get(self, mon):
        return self.values.get(mon.uid)

    def set(self, mon, pct):
        self.values[mon.uid] = int(max(0, min(100, pct)))
        return True


# --------------------------------------------------------------------------
# Windows backend
# --------------------------------------------------------------------------
_PS_QUERY = r"""
$ErrorActionPreference = 'SilentlyContinue'
$b = @(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness |
       ForEach-Object { @{ id = $_.InstanceName; cur = [int]$_.CurrentBrightness;
                           levels = @($_.Level) } })
$n = @(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorID |
       ForEach-Object { @{ id = $_.InstanceName;
         name = (($_.UserFriendlyName | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ }) -join '');
         serial = (($_.SerialNumberID | Where-Object { $_ -ne 0 } | ForEach-Object { [char]$_ }) -join '') } })
@{ brightness = $b; ids = $n } | ConvertTo-Json -Depth 4 -Compress
"""

_PS_SET = (
    "$m = Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods "
    "| Where-Object {{ $_.InstanceName -eq '{iid}' }}; "
    "Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
    "-Arguments @{{Timeout=0; Brightness=[byte]{val}}} | Out-Null"
)


def _hwid(text: str) -> str:
    """Pull the PnP hardware id (e.g. 'DEL41A8') out of a device path / WMI instance."""
    m = re.search(r"DISPLAY[#\\]([A-Z0-9]{7})", text or "", re.I)
    return m.group(1).upper() if m else ""


def _powershell(script: str, timeout: float = 10) -> str:
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=timeout, creationflags=flags)
    return r.stdout.strip()


class WindowsBackend(Backend):
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.dxva2 = ctypes.WinDLL("dxva2", use_last_error=True)
        self._lock = threading.Lock()
        self._phys_handles = []  # (count, array) to destroy on close/redetect

        class PHYSICAL_MONITOR(ctypes.Structure):
            _fields_ = [("hPhysicalMonitor", wintypes.HANDLE),
                        ("szPhysicalMonitorDescription", wintypes.WCHAR * 128)]

        class MONITORINFOEXW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD),
                        ("szDevice", wintypes.WCHAR * 32)]

        class DISPLAY_DEVICEW(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("DeviceName", wintypes.WCHAR * 32),
                        ("DeviceString", wintypes.WCHAR * 128), ("StateFlags", wintypes.DWORD),
                        ("DeviceID", wintypes.WCHAR * 128), ("DeviceKey", wintypes.WCHAR * 128)]

        # 64-bit handles must not be squeezed through ctypes' default int.
        H, D, P = wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
        self.dxva2.GetVCPFeatureAndVCPFeatureReply.argtypes = [H, ctypes.c_ubyte, ctypes.c_void_p, P, P]
        self.dxva2.SetVCPFeature.argtypes = [H, ctypes.c_ubyte, D]
        self.dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [wintypes.HMONITOR, P]
        self.dxva2.GetPhysicalMonitorsFromHMONITOR.argtypes = [wintypes.HMONITOR, D, ctypes.c_void_p]
        self.dxva2.DestroyPhysicalMonitors.argtypes = [D, ctypes.c_void_p]
        self.PHYSICAL_MONITOR = PHYSICAL_MONITOR
        self.MONITORINFOEXW = MONITORINFOEXW
        self.DISPLAY_DEVICEW = DISPLAY_DEVICEW
        self.MonitorEnumProc = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
            ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    # ---- helpers ----
    def _enum_hmonitors(self):
        out = []

        def cb(hmon, hdc, rect, lparam):
            out.append(hmon)
            return True
        self.user32.EnumDisplayMonitors(None, None, self.MonitorEnumProc(cb), 0)
        return out

    def _monitor_info(self, hmon):
        mi = self.MONITORINFOEXW()
        mi.cbSize = self.ct.sizeof(mi)
        self.user32.GetMonitorInfoW(hmon, self.ct.byref(mi))
        r = mi.rcMonitor
        return mi.szDevice, (r.left, r.top, r.right, r.bottom)

    def _device_ids(self, adapter_name):
        """Monitor device paths attached to an adapter like \\\\.\\DISPLAY1."""
        ids, i = [], 0
        while True:
            dd = self.DISPLAY_DEVICEW()
            dd.cb = self.ct.sizeof(dd)
            # 1 = EDD_GET_DEVICE_INTERFACE_NAME
            if not self.user32.EnumDisplayDevicesW(adapter_name, i, self.ct.byref(dd), 1):
                break
            if dd.StateFlags & 0x1:  # DISPLAY_DEVICE_ACTIVE
                ids.append((dd.DeviceID, dd.DeviceString))
            i += 1
        return ids

    def _physical(self, hmon):
        n = self.wt.DWORD()
        if not self.dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, self.ct.byref(n)) or n.value == 0:
            return []
        arr = (self.PHYSICAL_MONITOR * n.value)()
        if not self.dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, n.value, arr):
            return []
        self._phys_handles.append((n.value, arr))
        return list(arr)

    def _ddc_read(self, handle, tries=3):
        cur, mx = self.wt.DWORD(), self.wt.DWORD()
        for _ in range(tries):
            if self.dxva2.GetVCPFeatureAndVCPFeatureReply(
                    handle, VCP_BRIGHTNESS, None, self.ct.byref(cur), self.ct.byref(mx)):
                return cur.value, mx.value
            time.sleep(0.05)
        return None

    def _ddc_write(self, handle, raw, tries=3):
        for _ in range(tries):
            if self.dxva2.SetVCPFeature(handle, VCP_BRIGHTNESS, self.wt.DWORD(raw)):
                return True
            time.sleep(0.05)
        return False

    # ---- API ----
    def detect(self):
        self.close()
        try:
            wmi = json.loads(_powershell(_PS_QUERY) or "{}")
        except Exception:
            wmi = {}
        wmi_bright = wmi.get("brightness") or []
        if isinstance(wmi_bright, dict):
            wmi_bright = [wmi_bright]
        wmi_ids = wmi.get("ids") or []
        if isinstance(wmi_ids, dict):
            wmi_ids = [wmi_ids]
        names = {_hwid(x.get("id", "")): x for x in wmi_ids}
        laptop_by_hwid = {_hwid(x.get("id", "")): x for x in wmi_bright}

        monitors, used_laptop = [], set()
        for hmon in self._enum_hmonitors():
            adapter, rect = self._monitor_info(hmon)
            dev_ids = self._device_ids(adapter)
            phys = self._physical(hmon)
            for idx, pm in enumerate(phys or [None]):
                dev_path = dev_ids[idx][0] if idx < len(dev_ids) else ""
                hw = _hwid(dev_path)
                wmi_name = (names.get(hw) or {}).get("name") or ""
                serial = (names.get(hw) or {}).get("serial") or ""
                desc = pm.szPhysicalMonitorDescription if pm else ""
                name = wmi_name or desc or adapter
                uid = f"{hw or adapter}-{serial or idx}"

                mon = Monitor(uid=uid, name=name, kind="unsupported", rect=rect)
                if hw and hw in laptop_by_hwid:
                    inst = laptop_by_hwid[hw]
                    used_laptop.add(hw)
                    mon.kind, mon.handle = "laptop", inst["id"]
                    mon.name = wmi_name or "Built-in display"
                    mon.current = int(inst.get("cur", 0))
                    t0 = time.perf_counter()
                    self.set(mon, mon.current)  # harmless write-back to time it
                    mon.latency_ms = (time.perf_counter() - t0) * 1000
                elif pm is not None:
                    t0 = time.perf_counter()
                    got = self._ddc_read(pm.hPhysicalMonitor)
                    if got:
                        cur, mx = got
                        mon.kind, mon.handle = "ddc", pm.hPhysicalMonitor
                        mon.min_value, mon.max_value = 0, mx or 100
                        mon.current = mon.to_pct(cur)
                        self._ddc_write(pm.hPhysicalMonitor, cur)
                        mon.latency_ms = (time.perf_counter() - t0) * 1000
                    else:
                        mon.note = ("No DDC/CI reply. Turn on DDC/CI in the monitor's own "
                                    "on-screen menu, and avoid docks/KVMs that block it.")
                monitors.append(mon)

        # Fallback: WMI panel we could not match by hardware id (rare driver naming).
        leftovers = [x for h, x in laptop_by_hwid.items() if h not in used_laptop]
        unsupported = [m for m in monitors if m.kind == "unsupported"]
        if len(leftovers) == 1 and len(unsupported) == 1:
            m, inst = unsupported[0], leftovers[0]
            m.kind, m.handle, m.note = "laptop", inst["id"], ""
            m.current = int(inst.get("cur", 0))
        return monitors

    def get(self, mon):
        if mon.kind == "ddc":
            with self._lock:
                got = self._ddc_read(mon.handle)
            return mon.to_pct(got[0]) if got else None
        if mon.kind == "laptop":
            out = _powershell(
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | "
                f"Where-Object {{ $_.InstanceName -eq '{mon.handle}' }}).CurrentBrightness")
            return int(out) if out.isdigit() else None
        return None

    def set(self, mon, pct):
        pct = int(max(0, min(100, round(pct))))
        if mon.kind == "ddc":
            with self._lock:
                return self._ddc_write(mon.handle, mon.to_raw(pct))
        if mon.kind == "laptop":
            iid = str(mon.handle).replace("'", "''")
            _powershell(_PS_SET.format(iid=iid, val=pct))
            return True
        return False

    def close(self):
        for n, arr in self._phys_handles:
            try:
                self.dxva2.DestroyPhysicalMonitors(n, arr)
            except Exception:
                pass
        self._phys_handles = []


class AsyncSetter:
    """Applies brightness on a background thread and drops stale values.

    DDC/CI writes take ~50-150 ms and WMI writes spawn PowerShell, so dragging a
    slider would otherwise freeze the UI. Only the latest requested value per
    monitor is applied.
    """

    def __init__(self, backend: Backend):
        self.backend = backend
        self._pending: dict[str, tuple[Monitor, int]] = {}
        self._cv = threading.Condition()
        self._stop = False
        self.last_request: dict[str, tuple[int, float]] = {}  # uid -> (pct, time)
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def request(self, mon: Monitor, pct: int):
        with self._cv:
            self.last_request[mon.uid] = (int(pct), time.time())
            self._pending[mon.uid] = (mon, int(pct))
            self._cv.notify()

    def _run(self):
        while True:
            with self._cv:
                while not self._pending and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                uid, (mon, pct) = next(iter(self._pending.items()))
                del self._pending[uid]
            try:
                if self.backend.set(mon, pct):
                    mon.current = pct
            except Exception as e:  # keep the worker alive
                mon.note = f"Last write failed: {e}"

    def flush(self, timeout=5.0):
        end = time.time() + timeout
        while self._pending and time.time() < end:
            time.sleep(0.01)
        time.sleep(0.02)

    def stop(self):
        with self._cv:
            self._stop = True
            self._cv.notify()


def default_backend() -> Backend:
    return WindowsBackend() if sys.platform == "win32" else FakeBackend()
