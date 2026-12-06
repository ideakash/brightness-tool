"""Calibration curves, preference learning, saved profile and the controller.

How "linked" control works
--------------------------
The master slider is a level from 0 to 100. Each monitor has a calibration
curve that maps the master level to that monitor's own brightness value, so
that at any master level the screens *look* equally bright (a 50% on a dim
laptop panel is not the same light as 50% on a bright external monitor).
The curve is learned in the calibration step by matching screens by eye at a
few reference levels. On top of the curve each monitor has a "trim" offset
that the app learns when you nudge a single monitor while it is linked.

How preference learning works
-----------------------------
Every time you settle on a master level, the app records (time of day,
level). For any hour it can suggest a level: a weighted average of past
choices, weighted by how close in time of day they were (circular Gaussian,
sigma 1.5 h) and how recent they were (half-life 14 days). In Auto mode the
master slider drifts to that suggestion when you haven't touched it lately.
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field, asdict

from .backend import Backend, Monitor, AsyncSetter

CAL_LEVELS = (10, 50, 100)   # master levels matched by eye during calibration


# --------------------------------------------------------------------------
# Calibration curve
# --------------------------------------------------------------------------
@dataclass
class Curve:
    """Piecewise-linear map master(0..100) -> monitor(0..100)."""
    points: list = field(default_factory=lambda: [[0, 0], [100, 100]])

    def __post_init__(self):
        self.points = sorted([list(map(float, p)) for p in self.points])

    def __call__(self, x: float) -> float:
        pts = self.points
        if x <= pts[0][0]:
            # below first calibrated point: scale linearly toward (0, 0)
            x0, y0 = pts[0]
            return y0 * (x / x0) if x0 > 0 else y0
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            if x <= x1:
                return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 != x0 else y1
        return pts[-1][1]

    def inverse(self, y: float) -> float:
        """Best master level for a monitor value (for syncing the master slider)."""
        best, best_err = 0.0, 1e9
        for i in range(0, 1001):
            x = i / 10
            err = abs(self(x) - y)
            if err < best_err:
                best, best_err = x, err
        return best

    def set_point(self, x: float, y: float):
        self.points = [p for p in self.points if abs(p[0] - x) > 1e-6] + [[float(x), float(y)]]
        self.points.sort()


# --------------------------------------------------------------------------
# Preference learner
# --------------------------------------------------------------------------
class PreferenceLearner:
    SIGMA_H = 1.5
    HALF_LIFE_DAYS = 14.0
    MAX_SAMPLES = 2000

    def __init__(self, samples=None):
        self.samples: list = samples or []   # [epoch_seconds, hour_float, level]

    @staticmethod
    def hour_of(ts: float) -> float:
        t = time.localtime(ts)
        return t.tm_hour + t.tm_min / 60.0

    def record(self, level: float, ts: float | None = None):
        ts = time.time() if ts is None else ts
        self.samples.append([ts, self.hour_of(ts), float(level)])
        self.samples = self.samples[-self.MAX_SAMPLES:]

    def days_seen(self) -> int:
        return len({time.strftime("%Y-%m-%d", time.localtime(s[0])) for s in self.samples})

    def timeline(self, ts: float | None = None, step_min: int = 15):
        """Learned level across one day: list of (hour_float, level or None)."""
        ts = time.time() if ts is None else ts
        t = time.localtime(ts)
        midnight = ts - (t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec)
        out = []
        for i in range(0, 24 * 60 + 1, step_min):
            lvl, conf = self.suggest(midnight + i * 60)
            out.append((i / 60, lvl if conf > 0.15 else None))
        return out

    def suggest(self, ts: float | None = None):
        """Return (level, confidence 0..1) or (None, 0) if nothing learned yet."""
        ts = time.time() if ts is None else ts
        h = self.hour_of(ts)
        wsum = vsum = 0.0
        for sts, sh, lvl in self.samples:
            d = abs(h - sh)
            d = min(d, 24 - d)
            w_time = math.exp(-(d * d) / (2 * self.SIGMA_H ** 2))
            age_days = max(0.0, (ts - sts) / 86400)
            w_age = 0.5 ** (age_days / self.HALF_LIFE_DAYS)
            w = w_time * w_age
            wsum += w
            vsum += w * lvl
        if wsum < 1e-6:
            return None, 0.0
        conf = 1 - math.exp(-wsum / 3)   # ~3 nearby samples -> 63% confident
        return vsum / wsum, conf


# --------------------------------------------------------------------------
# Profile (what is saved to disk)
# --------------------------------------------------------------------------
def profile_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    d = os.path.join(base, "BrightnessTool")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "profile.json")


@dataclass
class MonitorProfile:
    name: str = ""
    curve: list = field(default_factory=lambda: [[0, 0], [100, 100]])
    trim: float = 0.0
    linked: bool = True
    calibrated: bool = False


class Profile:
    def __init__(self, path: str | None = None):
        self.path = path or profile_path()
        self.monitors: dict[str, MonitorProfile] = {}
        self.master: float = 50
        self.auto: bool = False
        self.reference_uid: str | None = None
        self.learner = PreferenceLearner()
        self.presets: dict[str, dict] = {}
        self.auto_offer_answered: bool = False
        self.fn_keys_link: bool = True        # laptop Fn brightness keys move all screens
        self.hotkeys: bool = True             # Ctrl+Alt+Up/Down, Ctrl+Alt+1..9
        self.shortcut_offer_answered: bool = False
        self.load()

    @property
    def exists(self) -> bool:
        return os.path.exists(self.path)

    def load(self):
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return
        self.master = d.get("master", 50)
        self.auto = d.get("auto", False)
        self.reference_uid = d.get("reference_uid")
        self.monitors = {k: MonitorProfile(**v) for k, v in d.get("monitors", {}).items()}
        self.learner = PreferenceLearner(d.get("samples", []))
        self.presets = d.get("presets", {})
        self.auto_offer_answered = d.get("auto_offer_answered", False)
        self.fn_keys_link = d.get("fn_keys_link", True)
        self.hotkeys = d.get("hotkeys", True)
        self.shortcut_offer_answered = d.get("shortcut_offer_answered", False)

    def save(self):
        d = {"version": 1, "master": self.master, "auto": self.auto,
             "reference_uid": self.reference_uid,
             "monitors": {k: asdict(v) for k, v in self.monitors.items()},
             "presets": self.presets,
             "auto_offer_answered": self.auto_offer_answered,
             "fn_keys_link": self.fn_keys_link, "hotkeys": self.hotkeys,
             "shortcut_offer_answered": self.shortcut_offer_answered,
             "samples": self.learner.samples}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.path)

    def for_monitor(self, mon: Monitor) -> MonitorProfile:
        if mon.uid not in self.monitors:
            self.monitors[mon.uid] = MonitorProfile(name=mon.name)
        return self.monitors[mon.uid]


# --------------------------------------------------------------------------
# Controller: glue between UI, profile and hardware
# --------------------------------------------------------------------------
class Controller:
    SETTLE_SECONDS = 3.0     # a master level counts as "chosen" after this long
    AUTO_IDLE_SECONDS = 600  # auto mode only acts after 10 min without manual input

    def __init__(self, backend: Backend, profile: Profile):
        self.backend = backend
        self.profile = profile
        self.setter = AsyncSetter(backend)
        self.monitors: list[Monitor] = []
        self.last_manual = 0.0
        self._pending_record: tuple[float, float] | None = None  # (time, level)

    # ---- detection ----
    def detect(self) -> list[Monitor]:
        self.monitors = self.backend.detect()
        for m in self.monitors:
            mp = self.profile.for_monitor(m)
            if not mp.name:
                mp.name = m.name
        if self.profile.reference_uid not in {m.uid for m in self.monitors}:
            ctrl = [m for m in self.controllable]
            # default reference: the laptop panel if present, else the first screen
            ref = next((m for m in ctrl if m.kind == "laptop"), ctrl[0] if ctrl else None)
            self.profile.reference_uid = ref.uid if ref else None
        return self.monitors

    @property
    def controllable(self) -> list[Monitor]:
        return [m for m in self.monitors if m.controllable]

    def needs_calibration(self) -> bool:
        ctrl = self.controllable
        if len(ctrl) < 2:
            return False
        return any(not self.profile.for_monitor(m).calibrated
                   for m in ctrl if m.uid != self.profile.reference_uid)

    # ---- mapping ----
    def target_for(self, mon: Monitor, master: float) -> int:
        mp = self.profile.for_monitor(mon)
        val = Curve(mp.curve)(master) + mp.trim
        return int(round(max(0, min(100, val))))

    # ---- actions from the UI ----
    def set_master(self, level: float, manual: bool = True):
        level = max(0.0, min(100.0, float(level)))
        self.profile.master = level
        for m in self.controllable:
            if self.profile.for_monitor(m).linked:
                self.setter.request(m, self.target_for(m, level))
        if manual:
            self.last_manual = time.time()
            self._pending_record = (self.last_manual, level)

    def set_single(self, mon: Monitor, value: float, learn_trim: bool = True):
        """User moved one monitor's own slider."""
        value = max(0.0, min(100.0, float(value)))
        self.setter.request(mon, int(round(value)))
        mp = self.profile.for_monitor(mon)
        if mp.linked and learn_trim:
            # remember the nudge so the master slider keeps it from now on
            mp.trim = value - Curve(mp.curve)(self.profile.master)
        self.last_manual = time.time()

    def set_linked(self, mon: Monitor, linked: bool):
        self.profile.for_monitor(mon).linked = linked
        if linked:
            self.setter.request(mon, self.target_for(mon, self.profile.master))

    def reset_trims(self):
        for m in self.controllable:
            self.profile.for_monitor(m).trim = 0.0
        self.set_master(self.profile.master, manual=False)

    # ---- periodic tick (call every ~1 s from the UI loop) ----
    def tick(self, now: float | None = None) -> float | None:
        """Returns a new master level if auto mode moved it, else None."""
        now = time.time() if now is None else now
        if self._pending_record and now - self._pending_record[0] >= self.SETTLE_SECONDS:
            self.profile.learner.record(self._pending_record[1], self._pending_record[0])
            self._pending_record = None
            self.profile.save()
        if self.profile.auto and now - self.last_manual >= self.AUTO_IDLE_SECONDS:
            sug, conf = self.profile.learner.suggest(now)
            if sug is not None and conf > 0.3 and abs(sug - self.profile.master) >= 1:
                # glide at most 2 points per tick so the change is gentle
                step = max(-2.0, min(2.0, sug - self.profile.master))
                new = self.profile.master + step
                self.set_master(new, manual=False)
                return new
        return None

    # ---- laptop Fn keys and global shortcuts ----
    ECHO_SECONDS = 2.5   # a panel change this soon after our own write is our echo

    def laptop(self) -> Monitor | None:
        return next((m for m in self.controllable if m.kind == "laptop"), None)

    def on_laptop_brightness(self, value: int, now: float | None = None) -> float | None:
        """The built-in panel changed (e.g. Fn keys). Returns the new master level
        if the other screens were moved to follow, else None."""
        now = time.time() if now is None else now
        lap = self.laptop()
        if lap is None:
            return None
        lr = self.setter.last_request.get(lap.uid)
        lap.current = value
        if lr and now - lr[1] < self.ECHO_SECONDS:
            return None
        mp = self.profile.for_monitor(lap)
        if not (self.profile.fn_keys_link and mp.linked):
            return None
        master = Curve(mp.curve).inverse(max(0.0, min(100.0, value - mp.trim)))
        self.profile.master = master
        for m in self.controllable:
            if m.uid != lap.uid and self.profile.for_monitor(m).linked:
                self.setter.request(m, self.target_for(m, master))
        self.last_manual = now
        self._pending_record = (now, master)
        return master

    def nudge(self, delta: float):
        self.set_master(round(self.profile.master + delta))

    def preset_by_number(self, n: int) -> str | None:
        names = sorted(self.profile.presets)
        if 1 <= n <= len(names):
            self.apply_preset(names[n - 1])
            return names[n - 1]
        return None

    # ---- presets ----
    def save_preset(self, name: str):
        name = name.strip()
        if not name:
            raise ValueError("Preset needs a name")
        mons = {}
        for m in self.controllable:
            mp = self.profile.for_monitor(m)
            val = self.target_for(m, self.profile.master) if mp.linked else (m.current or 0)
            mons[m.uid] = {"value": val, "linked": mp.linked, "trim": mp.trim}
        self.profile.presets[name] = {"master": self.profile.master, "monitors": mons}
        self.profile.save()

    def apply_preset(self, name: str):
        pr = self.profile.presets[name]
        for m in self.controllable:
            saved = pr["monitors"].get(m.uid)
            if not saved:
                continue
            mp = self.profile.for_monitor(m)
            mp.linked, mp.trim = saved["linked"], saved.get("trim", 0.0)
            if not mp.linked:
                self.setter.request(m, saved["value"])
        self.set_master(pr["master"])

    def delete_preset(self, name: str):
        self.profile.presets.pop(name, None)
        self.profile.save()

    # ---- one-time offer to use the learned schedule ----
    MIN_DAYS_TO_OFFER = 3
    MIN_SAMPLES_TO_OFFER = 8

    def should_offer_auto(self) -> bool:
        p = self.profile
        L = p.learner
        return (not p.auto and not p.auto_offer_answered
                and len(L.samples) >= self.MIN_SAMPLES_TO_OFFER
                and L.days_seen() >= self.MIN_DAYS_TO_OFFER)

    def learned_summary(self, ts: float | None = None) -> str:
        ts = time.time() if ts is None else ts
        t = time.localtime(ts)
        midnight = ts - (t.tm_hour * 3600 + t.tm_min * 60 + t.tm_sec)
        parts = []
        for label, hour in (("morning", 9), ("afternoon", 14), ("evening", 19), ("night", 23)):
            lvl, conf = self.profile.learner.suggest(midnight + hour * 3600)
            if lvl is not None and conf > 0.3:
                parts.append(f"{label} about {round(lvl)}%")
        return ", ".join(parts)

    def answer_auto_offer(self, accept: bool):
        self.profile.auto_offer_answered = True
        self.profile.auto = bool(accept)
        if accept:
            self.last_manual = 0.0   # allow auto to act right away
        self.profile.save()

    # ---- calibration ----
    def calibration_targets(self):
        """Monitors the user has to match against the reference."""
        return [m for m in self.controllable if m.uid != self.profile.reference_uid]

    def reference(self) -> Monitor | None:
        return next((m for m in self.monitors if m.uid == self.profile.reference_uid), None)

    def start_calibration_level(self, level: int):
        """Put the reference at `level` and every other screen at its current guess."""
        ref = self.reference()
        if ref:
            self.setter.request(ref, level)
        for m in self.calibration_targets():
            self.setter.request(m, int(round(Curve(self.profile.for_monitor(m).curve)(level))))

    def record_match(self, mon: Monitor, level: int, value: float):
        mp = self.profile.for_monitor(mon)
        c = Curve(mp.curve)
        c.set_point(level, value)
        mp.curve = c.points

    def finish_calibration(self):
        ref = self.reference()
        if ref:
            rp = self.profile.for_monitor(ref)
            rp.curve, rp.calibrated = [[0, 0], [100, 100]], True
        for m in self.calibration_targets():
            mp = self.profile.for_monitor(m)
            # drop the default anchors where the user gave real data
            mp.curve = [p for p in mp.curve if p[0] in CAL_LEVELS or p[0] == 0] or mp.curve
            mp.calibrated, mp.trim = True, 0.0
        self.profile.save()
        self.set_master(self.profile.master, manual=False)

    def skip_calibration(self):
        for m in self.controllable:
            mp = self.profile.for_monitor(m)
            mp.curve, mp.calibrated = [[0, 0], [100, 100]], True
        self.profile.save()

    def shutdown(self):
        self.profile.save()
        self.setter.flush(2)
        self.setter.stop()
        self.backend.close()
