"""System tray icon (the ^ overflow area on the Windows taskbar).

Uses pystray + Pillow. The tray runs on its own thread, so every menu click is
put on a queue that the Tk window drains on its own thread (Tk is not
thread-safe).
"""
from __future__ import annotations

import queue

try:
    import pystray
    from PIL import Image, ImageDraw
    AVAILABLE = True
except Exception:  # pystray/Pillow not installed
    AVAILABLE = False


def _make_image(size=64):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c, r = size / 2, size * 0.2
    import math
    for i in range(8):  # rays
        a = i * math.pi / 4
        d.line([(c + math.cos(a) * r * 1.5, c + math.sin(a) * r * 1.5),
                (c + math.cos(a) * r * 2.3, c + math.sin(a) * r * 2.3)],
               fill=(255, 196, 0, 255), width=max(2, size // 14))
    d.ellipse([c - r, c - r, c + r, c + r], fill=(255, 196, 0, 255))
    return img


class Tray:
    """Commands posted to `queue` are tuples like ("open",), ("level", 50),
    ("preset", "Evening"), ("save_preset",), ("toggle_auto",), ("timeline",), ("quit",)."""

    LEVELS = (10, 25, 50, 75, 100)

    def __init__(self, controller):
        self.c = controller
        self.queue: "queue.Queue[tuple]" = queue.Queue()
        self.icon = None

    def _post(self, *cmd):
        return lambda icon, item: self.queue.put(cmd)

    def _menu(self):
        M, I = pystray.Menu, pystray.MenuItem
        p = self.c.profile

        def level_items():
            return [I(f"{lvl}%", self._post("level", lvl),
                      checked=lambda item, lvl=lvl: round(p.master) == lvl, radio=True)
                    for lvl in self.LEVELS]

        def preset_items():
            items = [I(name, self._post("preset", name)) for name in sorted(p.presets)]
            if items:
                items.append(M.SEPARATOR)
            items.append(I("Save current as preset…", self._post("save_preset")))
            if p.presets:
                items.append(I("Delete preset", M(lambda: [
                    I(n, self._post("delete_preset", n)) for n in sorted(p.presets)])))
            return items

        return M(
            I("Open Brightness Tool", self._post("open"), default=True),
            I(lambda item: f"All screens: {round(p.master)}%", M(level_items)),
            I("Presets", M(preset_items)),
            I("Follow my learned schedule", self._post("toggle_auto"),
              checked=lambda item: p.auto),
            I("Laptop Fn keys move all screens", self._post("toggle_fn"),
              checked=lambda item: p.fn_keys_link),
            I("Shortcuts…", self._post("shortcuts")),
            I("Usage timeline…", self._post("timeline")),
            M.SEPARATOR,
            I("Quit", self._post("quit")),
        )

    def start(self):
        if not AVAILABLE:
            return False
        self.icon = pystray.Icon("BrightnessTool", _make_image(), "Brightness Tool", self._menu())
        self.icon.run_detached()
        return True

    def refresh(self):
        if self.icon:
            self.icon.title = f"Brightness Tool: {round(self.c.profile.master)}%"
            self.icon.update_menu()

    def notify(self, text, title="Brightness Tool"):
        if self.icon:
            try:
                self.icon.notify(text, title)
            except Exception:
                pass

    def stop(self):
        if self.icon:
            self.icon.stop()
