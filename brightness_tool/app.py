"""Tkinter UI: detect -> calibrate -> control."""
from __future__ import annotations

import sys
import queue
import sys as _sys
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

from .backend import default_backend, FakeBackend
from .core import Controller, Profile, Curve, CAL_LEVELS
from .tray import Tray
from . import shortcuts as sc

KIND_LABEL = {"laptop": "Laptop panel (WMI)", "ddc": "External (DDC/CI)",
              "unsupported": "Not controllable"}


def _dpi_aware():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
        except Exception:
            pass


class App:
    def __init__(self, root: tk.Tk, controller: Controller):
        self.root, self.c = root, controller
        root.title("Brightness Tool")
        root.resizable(False, False)
        self.frame = None
        self.pattern_windows = []
        self._syncing = False
        self._timeline_win = None
        self._offer_open = False
        self.tray = Tray(controller)
        self.has_tray = self.tray.start()
        # closing the window keeps the app running in the tray
        root.protocol("WM_DELETE_WINDOW", self.hide if self.has_tray else self.quit)
        q = self.tray.queue
        self.watcher = sc.LaptopKeyWatcher(lambda v: q.put(("laptop", v)))
        self.hotkeys = sc.GlobalHotkeys(lambda name: q.put(("hotkey", name)))
        self._watcher_on = self._hotkeys_on = False
        self.show_detect()
        self._apply_shortcut_settings()
        root.after(1000, self._tick)
        root.after(150, self._poll_tray)

    # ---------------- helpers ----------------
    def _new_frame(self):
        if self.frame is not None:
            self.frame.destroy()
        self.frame = ttk.Frame(self.root, padding=14)
        self.frame.pack(fill="both", expand=True)
        return self.frame

    def quit(self):
        self._close_patterns()
        self.watcher.stop()
        self.hotkeys.stop()
        self.tray.stop()
        self.c.shutdown()
        self.root.destroy()

    def hide(self):
        if self.pattern_windows:   # mid-calibration: cancel rather than hide
            self._cancel_cal()
        self.root.withdraw()
        if not getattr(self, "_hide_tip_shown", False):
            self._hide_tip_shown = True
            self.tray.notify("Still running. Click the sun icon in the taskbar tray to open it again.")

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    # ---------------- tray commands ----------------
    def _poll_tray(self):
        while True:
            try:
                cmd = self.tray.queue.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle_tray(cmd)
            except tk.TclError:
                return   # window is gone (quit)
            except Exception as e:
                print("command failed:", cmd, e, file=_sys.stderr)
        self.root.after(150, self._poll_tray)

    def _handle_tray(self, cmd):
        kind = cmd[0]
        if kind == "open":
            self.show()
        elif kind == "level":
            self.c.set_master(cmd[1])
            self._sync_master_widgets()
        elif kind == "preset":
            self._apply_preset(cmd[1])
        elif kind == "save_preset":
            self.show()
            self._save_preset()
        elif kind == "delete_preset":
            self.c.delete_preset(cmd[1])
            self._refresh_presets()
        elif kind == "toggle_auto":
            self.c.profile.auto = not self.c.profile.auto
            if self.c.profile.auto:
                self.c.profile.auto_offer_answered = True
            self.c.profile.save()
            if hasattr(self, "auto_var"):
                self.auto_var.set(self.c.profile.auto)
        elif kind == "timeline":
            self.show_timeline()
        elif kind == "laptop":
            if self.c.on_laptop_brightness(cmd[1]) is not None:
                self._sync_master_widgets()
        elif kind == "hotkey":
            name = cmd[1]
            if name in ("up", "down"):
                self.c.nudge(10 if name == "up" else -10)
                self._sync_master_widgets()
            elif name.startswith("preset"):
                applied = self.c.preset_by_number(int(name[6:]))
                if applied:
                    self.tray.notify(f"Preset “{applied}” applied")
                    if hasattr(self, "rows") and self.root.state() != "withdrawn":
                        self.show_control()
        elif kind == "toggle_fn":
            self.c.profile.fn_keys_link = not self.c.profile.fn_keys_link
            self.c.profile.save()
            self._apply_shortcut_settings()
        elif kind == "shortcuts":
            self.show()
            self.show_shortcuts()
        elif kind == "quit":
            self.quit()
            return
        self.tray.refresh()

    def _sync_master_widgets(self):
        if not hasattr(self, "master_var"):
            return
        try:
            self._syncing = True
            self.master_var.set(self.c.profile.master)
            self.master_lbl.config(text=f"{round(self.c.profile.master)}%")
        except tk.TclError:
            pass
        finally:
            self._syncing = False
        self._sync_rows()

    # ---------------- step 1: detect ----------------
    def show_detect(self):
        f = self._new_frame()
        ttk.Label(f, text="Step 1 of 2: detecting monitors…", font=("Segoe UI", 12, "bold")).pack(anchor="w")
        self.root.update()
        mons = self.c.detect()

        f = self._new_frame()
        ttk.Label(f, text="Step 1 of 2: monitors found", font=("Segoe UI", 12, "bold")).grid(row=0, column=0, columnspan=4, sticky="w")
        hdr = ("Screen", "Type", "Now", "Response")
        for i, h in enumerate(hdr):
            ttk.Label(f, text=h, font=("Segoe UI", 9, "bold")).grid(row=1, column=i, sticky="w", padx=6, pady=(8, 2))
        r = 2
        for i, m in enumerate(mons, 1):
            ttk.Label(f, text=f"{i}. {m.name}").grid(row=r, column=0, sticky="w", padx=6)
            ttk.Label(f, text=KIND_LABEL[m.kind]).grid(row=r, column=1, sticky="w", padx=6)
            ttk.Label(f, text="" if m.current is None else f"{m.current}%").grid(row=r, column=2, sticky="w", padx=6)
            ttk.Label(f, text="" if m.latency_ms is None else f"{m.latency_ms:.0f} ms").grid(row=r, column=3, sticky="w", padx=6)
            r += 1
            if m.note:
                ttk.Label(f, text=m.note, foreground="#a33", wraplength=480).grid(row=r, column=0, columnspan=4, sticky="w", padx=18)
                r += 1

        ctrl = self.c.controllable
        if not ctrl:
            ttk.Label(f, text="No screen accepted brightness commands.", foreground="#a33").grid(row=r, column=0, columnspan=4, pady=10)
            ttk.Button(f, text="Detect again", command=self.show_detect).grid(row=r + 1, column=0, sticky="w")
            return

        r += 1
        ttk.Label(f, text="Reference screen for calibration (others are matched to it):").grid(row=r, column=0, columnspan=4, sticky="w", pady=(12, 2))
        r += 1
        self.ref_var = tk.StringVar(value=self.c.profile.reference_uid)
        for m in ctrl:
            ttk.Radiobutton(f, text=m.name, value=m.uid, variable=self.ref_var).grid(row=r, column=0, columnspan=4, sticky="w", padx=12)
            r += 1

        btns = ttk.Frame(f)
        btns.grid(row=r, column=0, columnspan=4, sticky="e", pady=(14, 0))
        ttk.Button(btns, text="Detect again", command=self.show_detect).pack(side="left", padx=4)
        if len(ctrl) >= 2:
            ttk.Button(btns, text="Skip calibration", command=self._skip_cal).pack(side="left", padx=4)
            ttk.Button(btns, text="Calibrate →", command=self._start_cal).pack(side="left", padx=4)
        else:
            ttk.Button(btns, text="Continue →", command=self._skip_cal).pack(side="left", padx=4)
        if not self.c.needs_calibration() and self.c.profile.exists:
            ttk.Button(btns, text="Use saved calibration →", command=self.show_control).pack(side="left", padx=4)

    def _skip_cal(self):
        self.c.profile.reference_uid = self.ref_var.get()
        self.c.skip_calibration()
        self.show_control()

    # ---------------- step 2: calibrate ----------------
    def _start_cal(self):
        self.c.profile.reference_uid = self.ref_var.get()
        self._open_patterns()
        self.cal_index = 0
        self.show_cal_level()

    def _open_patterns(self):
        self._close_patterns()
        ref = self.c.profile.reference_uid
        for i, m in enumerate(self.c.monitors, 1):
            if not m.controllable:
                continue
            l, t, rgt, b = m.rect
            w, h = rgt - l, b - t
            pw, ph = int(w * 0.6), int(h * 0.6)
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.geometry(f"{pw}x{ph}+{l + (w - pw) // 2}+{t + (h - ph) // 2}")
            cv = tk.Canvas(win, width=pw, height=ph, highlightthickness=0, bg="#808080")
            cv.pack(fill="both", expand=True)
            cv.create_rectangle(pw * 0.25, ph * 0.2, pw * 0.75, ph * 0.8, fill="#ffffff", outline="")
            tag = "REFERENCE" if m.uid == ref else "match me"
            cv.create_text(pw / 2, ph * 0.1, text=f"Screen {i}: {m.name}  ({tag})",
                           fill="#000", font=("Segoe UI", 16, "bold"))
            self.pattern_windows.append(win)
        self.root.attributes("-topmost", True)
        self.root.lift()

    def _close_patterns(self):
        for w in self.pattern_windows:
            try:
                w.destroy()
            except tk.TclError:
                pass
        self.pattern_windows = []
        try:
            self.root.attributes("-topmost", False)
        except tk.TclError:
            pass

    def show_cal_level(self):
        level = CAL_LEVELS[self.cal_index]
        self.c.start_calibration_level(level)
        ref = self.c.reference()
        f = self._new_frame()
        ttk.Label(f, text=f"Step 2 of 2: match brightness ({self.cal_index + 1} of {len(CAL_LEVELS)})",
                  font=("Segoe UI", 12, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(f, wraplength=460, text=(
            f"“{ref.name}” is set to {level}%. Look at the white box on each screen and move "
            "each slider until that screen looks as bright as the reference. Glance between "
            "screens rather than staring at one.")).grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 10))
        self.cal_vars = {}
        r = 2
        for m in self.c.calibration_targets():
            guess = Curve(self.c.profile.for_monitor(m).curve)(level)
            var = tk.DoubleVar(value=round(guess))
            lbl = ttk.Label(f, text=f"{round(guess)}%", width=5)
            ttk.Label(f, text=m.name, width=26).grid(row=r, column=0, sticky="w")

            def on_move(v, m=m, var=var, lbl=lbl):
                lbl.config(text=f"{round(float(v))}%")
                self.c.setter.request(m, round(float(v)))
            ttk.Scale(f, from_=0, to=100, variable=var, length=260, command=on_move).grid(row=r, column=1, padx=6)
            lbl.grid(row=r, column=2)
            self.cal_vars[m.uid] = (m, var)
            r += 1
        btns = ttk.Frame(f)
        btns.grid(row=r, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(btns, text="Cancel", command=self._cancel_cal).pack(side="left", padx=4)
        last = self.cal_index == len(CAL_LEVELS) - 1
        ttk.Button(btns, text="Finish" if last else "Looks matched →", command=self._next_cal).pack(side="left", padx=4)

    def _next_cal(self):
        level = CAL_LEVELS[self.cal_index]
        for m, var in self.cal_vars.values():
            self.c.record_match(m, level, var.get())
        self.cal_index += 1
        if self.cal_index < len(CAL_LEVELS):
            self.show_cal_level()
        else:
            self._close_patterns()
            self.c.finish_calibration()
            self.show_control()

    def _cancel_cal(self):
        self._close_patterns()
        self.c.profile.load()   # discard unsaved curve edits
        self.show_detect()

    # ---------------- step 3: control ----------------
    def show_control(self):
        f = self._new_frame()
        p = self.c.profile
        ttk.Label(f, text="All screens", font=("Segoe UI", 12, "bold")).grid(row=0, column=0, sticky="w")
        self.master_var = tk.DoubleVar(value=p.master)
        self.master_lbl = ttk.Label(f, text=f"{round(p.master)}%", width=5)
        ttk.Scale(f, from_=0, to=100, variable=self.master_var, length=300,
                  command=self._on_master).grid(row=0, column=1, padx=6)
        self.master_lbl.grid(row=0, column=2)

        self.auto_var = tk.BooleanVar(value=p.auto)
        ttk.Checkbutton(f, text="Auto: follow my learned schedule", variable=self.auto_var,
                        command=self._on_auto).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.suggest_lbl = ttk.Label(f, foreground="#555")
        self.suggest_lbl.grid(row=2, column=0, columnspan=3, sticky="w")
        ttk.Separator(f).grid(row=3, column=0, columnspan=3, sticky="ew", pady=10)

        self.rows = {}
        r = 4
        for m in self.c.controllable:
            mp = p.for_monitor(m)
            linked = tk.BooleanVar(value=mp.linked)
            ttk.Checkbutton(f, text=m.name, variable=linked, width=26,
                            command=lambda m=m, v=linked: self.c.set_linked(m, v.get())
                            ).grid(row=r, column=0, sticky="w")
            val = self.c.target_for(m, p.master) if mp.linked else (m.current or 50)
            var = tk.DoubleVar(value=val)
            lbl = ttk.Label(f, text=f"{val}%", width=5)

            def on_move(v, m=m, lbl=lbl):
                if self._syncing:
                    return
                lbl.config(text=f"{round(float(v))}%")
                self.c.set_single(m, float(v))
            ttk.Scale(f, from_=0, to=100, variable=var, length=300, command=on_move).grid(row=r, column=1, padx=6)
            lbl.grid(row=r, column=2)
            self.rows[m.uid] = (m, var, lbl)
            r += 1
        ttk.Label(f, foreground="#555", wraplength=460, text=(
            "Ticked screens follow the top slider. Moving one screen on its own while it is "
            "ticked teaches the app an offset for that screen.")).grid(row=r, column=0, columnspan=3, sticky="w", pady=(8, 0))
        r += 1
        ttk.Separator(f).grid(row=r, column=0, columnspan=3, sticky="ew", pady=10)
        r += 1
        pf = ttk.Frame(f)
        pf.grid(row=r, column=0, columnspan=3, sticky="w")
        ttk.Label(pf, text="Presets:").pack(side="left")
        self.preset_var = tk.StringVar()
        self.preset_box = ttk.Combobox(pf, textvariable=self.preset_var, state="readonly", width=18)
        self.preset_box.pack(side="left", padx=4)
        ttk.Button(pf, text="Apply", command=lambda: self._apply_preset(self.preset_var.get())).pack(side="left", padx=2)
        ttk.Button(pf, text="Save current…", command=self._save_preset).pack(side="left", padx=2)
        ttk.Button(pf, text="Delete", command=self._delete_preset).pack(side="left", padx=2)
        self._refresh_presets()
        r += 1
        btns = ttk.Frame(f)
        btns.grid(row=r, column=0, columnspan=3, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Shortcuts", command=self.show_shortcuts).pack(side="left", padx=4)
        ttk.Button(btns, text="Usage timeline", command=self.show_timeline).pack(side="left", padx=4)
        ttk.Button(btns, text="Reset offsets", command=self._reset_trims).pack(side="left", padx=4)
        ttk.Button(btns, text="Detect / recalibrate", command=self.show_detect).pack(side="left", padx=4)
        self._refresh_suggestion()
        self.c.set_master(p.master, manual=False)
        if not p.shortcut_offer_answered:
            self.root.after(600, lambda: self.show_shortcuts(first_time=True))

    # ---------------- presets ----------------
    def _refresh_presets(self):
        if hasattr(self, "preset_box") and self.preset_box.winfo_exists():
            names = sorted(self.c.profile.presets)
            self.preset_box["values"] = names
            if self.preset_var.get() not in names:
                self.preset_var.set(names[0] if names else "")
        self.tray.refresh()

    def _save_preset(self):
        name = simpledialog.askstring("Save preset", "Name for these brightness settings\n(e.g. Daytime, Movie, Night):",
                                      parent=self.root)
        if not name or not name.strip():
            return
        if name.strip() in self.c.profile.presets and not messagebox.askyesno(
                "Save preset", f"Replace the preset “{name.strip()}”?", parent=self.root):
            return
        self.c.save_preset(name)
        self._refresh_presets()
        if hasattr(self, "preset_var"):
            self.preset_var.set(name.strip())

    def _apply_preset(self, name):
        if name and name in self.c.profile.presets:
            self.c.apply_preset(name)
            if hasattr(self, "rows"):
                self.show_control()   # rebuild so link ticks and sliders match
            self.tray.refresh()

    def _delete_preset(self):
        name = self.preset_var.get()
        if name and messagebox.askyesno("Delete preset", f"Delete “{name}”?", parent=self.root):
            self.c.delete_preset(name)
            self._refresh_presets()

    # ---------------- usage timeline ----------------
    def show_timeline(self):
        if self._timeline_win is not None and self._timeline_win.winfo_exists():
            self._timeline_win.destroy()
        W, H, L, T, R, B = 720, 300, 44, 20, 16, 36
        win = tk.Toplevel(self.root)
        win.title("Usage timeline: your brightness by time of day")
        win.resizable(False, False)
        self._timeline_win = win
        cv = tk.Canvas(win, width=W, height=H, bg="white", highlightthickness=0)
        cv.pack(padx=10, pady=(10, 4))
        pw, ph = W - L - R, H - T - B
        X = lambda hour: L + pw * hour / 24
        Y = lambda lvl: T + ph * (1 - lvl / 100)
        for lvl in (0, 25, 50, 75, 100):
            cv.create_line(L, Y(lvl), W - R, Y(lvl), fill="#eee")
            cv.create_text(L - 6, Y(lvl), text=f"{lvl}%", anchor="e", fill="#666", font=("Segoe UI", 8))
        for h in range(0, 25, 3):
            cv.create_line(X(h), T, X(h), H - B, fill="#f3f3f3")
            cv.create_text(X(h), H - B + 12, text=f"{h:02d}:00", fill="#666", font=("Segoe UI", 8))
        now = time.time()
        L_ = self.c.profile.learner
        for ts, hour, lvl in L_.samples:
            age = (now - ts) / 86400
            if age > 30:
                continue
            shade = int(120 + 120 * min(1, age / 30))   # older = lighter
            col = f"#{shade:02x}{shade:02x}ff"
            cv.create_oval(X(hour) - 3, Y(lvl) - 3, X(hour) + 3, Y(lvl) + 3, fill=col, outline="")
        pts = []
        for hour, lvl in L_.timeline(now):
            if lvl is None:
                if len(pts) >= 4:
                    cv.create_line(*pts, fill="#e07b00", width=2, smooth=True)
                pts = []
            else:
                pts += [X(hour), Y(lvl)]
        if len(pts) >= 4:
            cv.create_line(*pts, fill="#e07b00", width=2, smooth=True)
        nh = L_.hour_of(now)
        cv.create_line(X(nh), T, X(nh), H - B, fill="#c00", dash=(3, 3))
        cv.create_text(X(nh), T - 8, text="now", fill="#c00", font=("Segoe UI", 8))
        days, n = L_.days_seen(), len(L_.samples)
        ttk.Label(win, foreground="#555", text=(
            f"Blue dots: levels you chose ({n} over {days} day{'s' if days != 1 else ''}, faded = older). "
            "Orange line: what the app has learned.")).pack(padx=10, pady=(0, 10), anchor="w")

    # ---------------- shortcuts ----------------
    def _apply_shortcut_settings(self):
        p = self.c.profile
        if p.fn_keys_link and self.c.laptop() and not self._watcher_on:
            self._watcher_on = self.watcher.start()
        if p.hotkeys and not self._hotkeys_on:
            self._hotkeys_on = self.hotkeys.start()
        elif not p.hotkeys and self._hotkeys_on:
            self.hotkeys.stop()
            self.hotkeys = sc.GlobalHotkeys(lambda name: self.tray.queue.put(("hotkey", name)))
            self._hotkeys_on = False

    def show_shortcuts(self, first_time=False):
        if getattr(self, "_sc_win", None) is not None and self._sc_win.winfo_exists():
            self._sc_win.lift()
            return
        p = self.c.profile
        win = tk.Toplevel(self.root)
        self._sc_win = win
        win.title("Set up shortcuts" if first_time else "Shortcuts")
        win.resizable(False, False)
        f = ttk.Frame(win, padding=14)
        f.pack()
        if first_time:
            ttk.Label(f, text="Want some shortcuts?", font=("Segoe UI", 12, "bold")).pack(anchor="w")
            ttk.Label(f, foreground="#555", text="I'll only ask this once. You can change these later from the tray menu.").pack(anchor="w", pady=(0, 8))
        lap = self.c.laptop()
        fn = tk.BooleanVar(value=p.fn_keys_link and lap is not None)
        hk = tk.BooleanVar(value=p.hotkeys)
        win_ok = _sys.platform == "win32"
        desk = tk.BooleanVar(value=sc.has_shortcut("desktop") or (first_time and win_ok))
        start = tk.BooleanVar(value=sc.has_shortcut("startmenu") or (first_time and win_ok))
        boot = tk.BooleanVar(value=sc.has_shortcut("startup"))
        cb = ttk.Checkbutton(f, text="Laptop brightness keys (Fn) move all screens together", variable=fn)
        cb.pack(anchor="w")
        if lap is None:
            cb.state(["disabled"])
        ttk.Label(f, foreground="#555", text="    Your other screens follow whenever the laptop screen changes.").pack(anchor="w")
        ttk.Checkbutton(f, text="Keyboard shortcuts", variable=hk).pack(anchor="w", pady=(6, 0))
        ttk.Label(f, foreground="#555", text="    Ctrl+Alt+Up / Down: all screens brighter / dimmer\n"
                                              "    Ctrl+Alt+1 to 9: apply your presets in A–Z order").pack(anchor="w")
        if self.hotkeys.failed:
            ttk.Label(f, foreground="#a33", text="    Already used by another app: " + ", ".join(self.hotkeys.failed)).pack(anchor="w")
        ttk.Checkbutton(f, text="Desktop shortcut", variable=desk).pack(anchor="w", pady=(6, 0))
        ttk.Checkbutton(f, text="Start menu shortcut", variable=start).pack(anchor="w")
        ttk.Checkbutton(f, text="Start with Windows (opens in the tray)", variable=boot).pack(anchor="w")
        msg = ttk.Label(f, foreground="#a33", wraplength=420)
        msg.pack(anchor="w")

        def done(save):
            p.shortcut_offer_answered = True
            if save:
                p.fn_keys_link, p.hotkeys = fn.get(), hk.get()
                errors = []
                for kind, var in (("desktop", desk), ("startmenu", start), ("startup", boot)):
                    try:
                        if var.get() and not sc.has_shortcut(kind):
                            sc.create_shortcut(kind)
                        elif not var.get() and sc.has_shortcut(kind):
                            sc.remove_shortcut(kind)
                    except Exception as e:
                        errors.append(f"{kind}: {e}")
                self._apply_shortcut_settings()
                if errors:
                    p.save()
                    msg.config(text="Some shortcuts could not be made: " + "; ".join(errors))
                    return
            p.save()
            self.tray.refresh()
            win.destroy()
        btns = ttk.Frame(f)
        btns.pack(anchor="e", pady=(12, 0))
        ttk.Button(btns, text="No thanks" if first_time else "Cancel", command=lambda: done(False)).pack(side="left", padx=4)
        ttk.Button(btns, text="Save", command=lambda: done(True)).pack(side="left", padx=4)
        win.protocol("WM_DELETE_WINDOW", lambda: done(False))

    # ---------------- one-time offer ----------------
    def _maybe_offer_auto(self):
        if self._offer_open or not self.c.should_offer_auto():
            return
        self._offer_open = True
        summary = self.c.learned_summary()
        self.tray.notify("I've learned your usual brightness through the day. Open me to review it.")
        self.show()
        self.show_timeline()
        try:
            ok = messagebox.askyesno(
                "Apply your learned brightness?",
                "I've tracked your brightness for a few days and learned a pattern"
                + (f":\n\n{summary}." if summary else ".")
                + "\n\nShall I adjust brightness automatically to follow it? "
                  "Moving a slider yourself always takes over for 10 minutes.\n\n"
                  "I'll only ask this once. You can change it later from the tray menu.",
                parent=self.root)
        finally:
            self._offer_open = False
        self.c.answer_auto_offer(ok)
        if hasattr(self, "auto_var"):
            self.auto_var.set(self.c.profile.auto)
        self.tray.refresh()

    def _on_master(self, v):
        if self._syncing:
            return
        self.master_lbl.config(text=f"{round(float(v))}%")
        self.c.set_master(float(v))
        self._sync_rows()

    def _sync_rows(self):
        self._syncing = True
        try:
            for m, var, lbl in self.rows.values():
                if self.c.profile.for_monitor(m).linked:
                    t = self.c.target_for(m, self.c.profile.master)
                    var.set(t)
                    lbl.config(text=f"{t}%")
        except tk.TclError:
            pass
        finally:
            self._syncing = False

    def _on_auto(self):
        self.c.profile.auto = self.auto_var.get()
        if self.c.profile.auto:
            self.c.profile.auto_offer_answered = True
        self.tray.refresh()
        self.c.profile.save()
        self._refresh_suggestion()

    def _reset_trims(self):
        self.c.reset_trims()
        self._sync_rows()

    def _refresh_suggestion(self):
        if not hasattr(self, "suggest_lbl") or not self.suggest_lbl.winfo_exists():
            return
        sug, conf = self.c.profile.learner.suggest()
        if sug is None:
            txt = "Still learning: it picks up your usual level for each time of day as you use it."
        else:
            txt = f"Usual level around now: {round(sug)}%  (confidence {round(conf * 100)}%)"
        self.suggest_lbl.config(text=txt)

    def _tick(self):
        try:
            moved = self.c.tick()
            if moved is not None and hasattr(self, "master_var"):
                self._syncing = True
                self.master_var.set(moved)
                self.master_lbl.config(text=f"{round(moved)}%")
                self._syncing = False
                self._sync_rows()
            self._refresh_suggestion()
            if moved is not None or int(time.time()) % 5 == 0:
                self.tray.refresh()
            if hasattr(self, "rows"):   # only once the user is past setup
                self._maybe_offer_auto()
        except tk.TclError:
            pass
        self.root.after(1000, self._tick)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    _dpi_aware()
    backend = FakeBackend() if "--demo" in argv else default_backend()
    profile = Profile()
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    app = App(root, Controller(backend, profile))
    if "--tray" in argv and app.has_tray and not app.c.needs_calibration() and profile.exists:
        app.show_control()
        root.withdraw()
    elif not app.c.needs_calibration() and profile.exists and app.c.controllable:
        app.show_control()
    root.mainloop()


if __name__ == "__main__":
    main()
