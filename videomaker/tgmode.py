"""Template Generator mode of Honkai Studio: the Card step's page (videomaker.tgpage) with every template.

Opened from the mode switcher. Same drafts and settings as the Template Generator (its .settings.json,
descriptions.json, output folder); nothing is pre-filled from recordings here.
"""
from __future__ import annotations

import queue
import tkinter as tk

from PIL import Image, ImageTk

from . import cardstep as cs
from studio.look import _wall_key, SIDE_W, SIDEBAR, DIM, FAINT, GOLD, WHITE, Paint, backdrop, ribbon_band
from .pages.common import APP_DIR
from .launcher import Recordings
from .tgpage import PANEL_TINT, TemplatePage
from studio.canvaspage import CanvasPage
from studio.i18n import _
from studio.switcher import draw_switch


class TemplateMode(TemplatePage, CanvasPage, tk.Frame):
    # the launcher's own pieces (notices box, yellow button, round button, text fitting)
    notices = Recordings.notices
    side_box = Recordings.side_box
    big_button = Recordings.big_button
    round_button = Recordings.round_button
    fit = Recordings.fit

    def __init__(self, master):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.hits: list = []
        self.widgets: list = []
        self.hover_key = None
        self.message = ""
        self.calls: queue.Queue = queue.Queue()
        self._fonts: dict = {}
        self._photo = None
        self._base = None
        self._job = None
        self.tg_init()
        try:
            last = cs.generator().settings().get("tab")
        except Exception:
            last = ""
        self.tg_stem = last or ""
        self.keys = [("<Escape>", lambda e: self.tg_escape()), ("<Control-g>", lambda e: self.tg_generate())]
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", lambda e: self.tg_wheel(e))
        self.init_canvas_page()
        self.after(100, self.poll)

    # ------------------------------------------------------------ events
    def poll(self):
        while True:
            try:
                self.calls.get_nowait()()
            except queue.Empty:
                break
        self.after(100, self.poll)

    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key, (x0, y0, x1, y1)
        return None, None, None

    def on_click(self, e):
        self.cv.focus_set()
        fn, _k, _b = self.hit(e)
        if fn:
            fn()

    def on_motion(self, e):
        fn, key, box = self.hit(e)
        cursor = "hand2" if fn and key else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, box)

    def tg_set_tab(self, stem: str):
        super().tg_set_tab(stem)
        try:                                  # opens on it next time (shared with the Template Generator)
            g = cs.generator()
            st = g.settings()
            st["tab"] = stem
            g.save_settings(st)
        except Exception:
            pass

    def on_hide(self):
        self.tg_commit()

    def can_close(self) -> bool:
        return True

    # ------------------------------------------------------------ drawing
    def redraw_later(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(12, self.redraw)

    def base(self, W, H) -> Image.Image:
        wall = next((str(f) for f in sorted((APP_DIR / "icons").glob("background.*"))
                     if f.suffix.lower() in (".webp", ".png", ".jpg", ".jpeg")), "")
        key = (W, H, wall, _wall_key())
        if not self._base or self._base[0] != key:
            pic = None
            if wall:
                try:
                    pic = Image.open(wall).convert("RGB")
                except OSError:
                    pic = None
            img = backdrop((W, H), pic, wallpaper=pic is not None)
            sw = round(SIDE_W * self.k)
            img.alpha_composite(Image.new("RGBA", (sw, H), SIDEBAR), (0, 0))
            img.alpha_composite(Image.new("RGBA", (1, H), (255, 255, 255, 30)), (sw, 0))
            self._base = (key, img)
        return self._base[1].copy()

    def redraw(self):
        self._job = None
        if self.defer_paint():
            return
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        p = Paint(self.base(W, H), self.k, self._base[0] if self._base else None)
        self.layout(p, W / self.k, H / self.k)
        self.present(p, self._base[1] if self._base else None)

    def layout(self, p: Paint, w: float, h: float):
        draw_switch(self, p, "templates")
        cy = 132
        p.outline((SIDE_W / 2 - 25, cy - 25, SIDE_W / 2 + 25, cy + 25), 25, GOLD + (255,), 2)
        p.rect((0, cy - 16, 3, cy + 16), GOLD + (255,))
        p.icon(SIDE_W / 2, cy, "card", 16, WHITE)
        p.text(SIDE_W / 2, cy + 31, _("Templates"), 8, fill=DIM, anchor="n")

        x0 = 128
        title = _("Template Generator")
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        stem, d = self.tg_current()
        band_w, band_h, by = 600, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        if d is not None:
            state = _("generating…") if self.tg_rendering is d else _("made") if d.made else _("every template")
            name = cs.output_path(d).stem
            parts = [d.title.title(), name if len(name) <= 44 else name[:42] + "…", state]
        else:
            parts = [_("Every template"), _("cards and thumbnails")]
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, "    ✦    ".join(parts), 11, "semi", anchor="center")

        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        self.tg_panel(p, (px0, py0, px1, py1))
        self.notices(p, w, h, self.tg_notice(d))
        if self.tg_rendering is not None:
            bx, by, bw, bh = self.big_button(p, w, h, _("Generating…"), lambda: None, False, "gen")
        else:
            ready = d is not None and not self.tg_reading and not self.sf_missing(d)
            bx, by, bw, bh = self.big_button(p, w, h, _("Generate"), self.tg_generate if ready else lambda: None,
                                             ready, "gen", primary=not self.tg_overwrites(d))

        def open_out():
            import os
            out = cs.generator().output
            out.mkdir(exist_ok=True)
            os.startfile(out)
        self.round_button(p, w - 36 - 37, by + bh / 2, "folder", open_out, "out")
