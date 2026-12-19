"""Score History mode: every finished video's scores (videomaker/history.py, history.json), per preset.

Left bar: the presets that have runs. Panel: one row per boss (its score over time as a small chart, best,
last, how many runs), newest-best first; right column: the latest runs. The file is watched, so a video
finished in the Video Maker shows up here without reloading.
"""
from __future__ import annotations

import queue
import tkinter as tk

from PIL import Image, ImageDraw

from studio.canvaspage import CanvasPage
from studio.i18n import _, ngettext
from studio.look import (SIDE_W, SIDEBAR, DIM, FAINT, GOLD, GOLD_HEX, WHITE, Paint, backdrop, ribbon_band)
from studio.switcher import draw_switch
from studio import appearance as ap
from videomaker import history
from videomaker.launcher import Recordings
from videomaker.pages.common import PRESET_NAMES
from videomaker.tgpage import PANEL_TINT

SS = 3


def fmt(v) -> str:
    return f"{v:,}".replace(",", " ") if isinstance(v, int) else "–"


def spark(w: int, h: int, values: list[int], best: int) -> Image.Image:
    """A small line chart of values (oldest left), the best point in gold."""
    img = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if not values:
        return img.resize((w, h), Image.LANCZOS)
    lo, hi = min(values), max(values)
    pad = 6 * SS
    span = hi - lo or 1
    n = len(values)
    pts = [(pad + (w * SS - 2 * pad) * (i / (n - 1) if n > 1 else 0.5),
            h * SS - pad - (h * SS - 2 * pad) * ((v - lo) / span if hi > lo else 0.5)) for i, v in enumerate(values)]
    d.line([(pad, h * SS - pad), (w * SS - pad, h * SS - pad)], fill=(255, 255, 255, 40), width=SS)
    if n > 1:
        d.line(pts, fill=(255, 255, 255, 210), width=2 * SS, joint="curve")
    for (x, y), v in zip(pts, values):
        r = (4 if v == best else 2.5) * SS
        d.ellipse((x - r, y - r, x + r, y + r), fill=GOLD + (255,) if v == best else (255, 255, 255, 230))
    return img.resize((w, h), Image.LANCZOS)


class HistoryPage(CanvasPage, tk.Frame):
    notices = Recordings.notices
    fit = Recordings.fit

    def __init__(self, master):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.hits: list = []
        self.hover_key = None
        self.message = ""
        self.calls: queue.Queue = queue.Queue()
        self._fonts: dict = {}
        self._base = None
        self._job = None
        self._sparks: dict = {}
        self.preset = ""
        self.scroll = 0
        self.keys = []
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.init_canvas_page()
        self._mtime = None
        self.after(100, self.poll)

    def save(self):
        pass

    # ------------------------------------------------------------ data
    def runs(self) -> list[dict]:
        return history.load()["runs"]

    def presets(self, runs) -> list[str]:
        seen = []
        for r in sorted(runs, key=lambda r: r.get("date", ""), reverse=True):
            if r.get("preset") and r["preset"] not in seen:
                seen.append(r["preset"])
        return seen

    # ------------------------------------------------------------ events
    def poll(self):
        try:
            m = history.FILE.stat().st_mtime
        except OSError:
            m = 0
        changed = m != self._mtime
        self._mtime = m
        while True:
            try:
                self.calls.get_nowait()()
                changed = True
            except queue.Empty:
                break
        if changed:
            self.redraw_later()
        self.after(700, self.poll)

    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key
        return None, None

    def on_click(self, e):
        fn, _key = self.hit(e)
        if fn:
            fn()

    def on_motion(self, e):
        fn, key = self.hit(e)
        cursor = "hand2" if fn and key else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, self.box_of(key))

    def on_wheel(self, e):
        self.scroll = max(0, self.scroll + (-1 if e.delta > 0 else 1))
        self.redraw_later()

    def pick(self, preset: str):
        self.preset, self.scroll = preset, 0
        self.slide(1)
        self.redraw_later()

    # ------------------------------------------------------------ drawing
    def redraw_later(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(12, self.redraw)

    def base(self, W, H) -> Image.Image:
        key = (W, H, ap.wallpaper_key())
        if not self._base or self._base[0] != key:
            p = ap.wallpaper_path()
            try:
                pic = Image.open(p).convert("RGB") if p else None
            except OSError:
                pic = None
            img = backdrop((W, H), pic, wallpaper=True)
            sw = round(SIDE_W * self.k)
            img.alpha_composite(Image.new("RGBA", (sw, H), SIDEBAR), (0, 0))
            img.alpha_composite(Image.new("RGBA", (1, H), (255, 255, 255, 30)), (sw, 0))
            self._base = (key, img)
        return self._base[1].copy()

    def redraw(self):
        self._job = None
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        p = Paint(self.base(W, H), self.k, self._base[0] if self._base else None)
        self.layout(p, W / self.k, H / self.k)
        self.present(p, self._base[1] if self._base else None)

    def layout(self, p: Paint, w: float, h: float):
        draw_switch(self, p, "history")
        runs = self.runs()
        presets = self.presets(runs)
        if self.preset not in presets:
            self.preset = presets[0] if presets else ""
        for i, key in enumerate(presets):
            cy = 132 + i * 80
            active = key == self.preset
            self.hits.append(((0, cy - 34, SIDE_W, cy + 46), lambda k=key: self.pick(k), f"page:{key}"))
            if active:
                p.outline((SIDE_W / 2 - 25, cy - 25, SIDE_W / 2 + 25, cy + 25), 25, GOLD + (255,), 2)
                p.rect((0, cy - 16, 3, cy + 16), GOLD + (255,))
            p.text(SIDE_W / 2, cy, key[:2], 12, "semi", fill=WHITE if active else FAINT, anchor="center")
            p.text(SIDE_W / 2, cy + 31, self.fit(PRESET_NAMES.get(key, key.title()), 8, "", SIDE_W - 8), 8,
                   fill=DIM if active else FAINT, anchor="n")

        x0 = 128
        title = self.fit(_("Score History"), 30, "semi", w - x0 - 40)
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        mine = [r for r in runs if r.get("preset") == self.preset]
        bosses = history.by_boss(self.preset) if self.preset else {}
        band_w, band_h, by = 600, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        parts = [PRESET_NAMES.get(self.preset, self.preset.title()) or _("No runs yet"),
                 ngettext("{n} video", "{n} videos", len(mine)).format(n=len(mine)),
                 ngettext("{n} boss", "{n} bosses", len(bosses)).format(n=len(bosses))]
        p.text(x0 - 10 + band_w / 2, by + band_h / 2,
               self.fit("    ✦    ".join(parts), 11, "semi", band_w - 24), 11, "semi", anchor="center")

        side = 340
        px0, py0, px1, py1 = 120, 160, w - 36 - side - 16, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, Y, X1 = px0 + 28, py0 + 22, px1 - 28
        p.text(X, Y, self.fit(_("EACH BOSS"), 10, "semi", X1 - X), 10, "semi", fill=GOLD_HEX)
        if not bosses:
            p.text(X, Y + 34, _("Nothing here yet. Each video you finish on the Done page (“It's done”) adds its scores."),
                   10, fill=DIM, width=X1 - X, lines=3)
        cw = max(120, min(320, (X1 - X) * 0.4))
        rh = 64
        y = Y + 34
        order = sorted(bosses.items(), key=lambda kv: max(d for d, _x in kv[1]), reverse=True)
        room = max(1, int((py1 - 16 - y) // rh))
        self.scroll = min(self.scroll, max(0, len(order) - room))
        for i, (boss, pts) in enumerate(order[self.scroll:self.scroll + room]):
            vals = [s for _x, s in pts]
            best, last = max(vals), vals[-1]
            if i:
                p.rect((X, y - 6, X1, y - 5), (255, 255, 255, 22))
            tw = X1 - X - cw - 24
            p.text(X, y + 4, self.fit(boss, 12, "semi", tw), 12, "semi")
            p.text(X, y + 28, self.fit(_("best {best}  ·  last {last}  ·  {runs}").format(
                best=fmt(best), last=fmt(last), runs=ngettext("{n} run", "{n} runs", len(vals)).format(n=len(vals))),
                9, "", tw), 9, fill=DIM)
            key = (boss, tuple(vals), p.K(cw), p.K(rh - 14))
            if key not in self._sparks:
                self._sparks[key] = spark(p.K(cw), p.K(rh - 14), vals, best)
            p.composite(self._sparks[key], p.K(X1 - cw), p.K(y))
            y += rh
        if len(order) > room:
            p.text(X1, py1 - 12, self.fit(_("{a}–{b} of {total} (mouse wheel)").format(
                a=self.scroll + 1, b=min(len(order), self.scroll + room), total=len(order)), 8, "", X1 - X), 8,
                fill=FAINT, anchor="se")

        sx0, sx1 = px1 + 16, w - 36
        p.glass((sx0, py0, sx1, py1), 20, tint=PANEL_TINT)
        X, X1 = sx0 + 22, sx1 - 22
        y = py0 + 22
        p.text(X, y, self.fit(_("LATEST VIDEOS"), 10, "semi", X1 - X), 10, "semi", fill=GOLD_HEX)
        y += 32
        for r in sorted(mine, key=lambda r: r.get("date", ""), reverse=True):
            th = p.text_h(r.get("title", ""), 10, "semi", X1 - X, lines=2)
            if y + th + 26 > py1 - 12:
                break
            p.text(X, y, r.get("title", ""), 10, "semi", width=X1 - X, lines=2)
            y += th + 4
            what = (ngettext("{n} cycle", "{n} cycles", r["cycles"]).format(n=r["cycles"])
                    if r.get("cycles") is not None else _("total {n}").format(n=fmt(r.get("total"))))
            line = f"{r.get('date', '')}  ·  {what}"
            if r.get("youtube"):
                line += "  ·  " + _("on YouTube")
            p.text(X, y, self.fit(line, 9, "", X1 - X), 9, fill=DIM)
            y += 26
        self.notices(p, w, h, self.message or _("Scores of every video finished on the Done page (history.json). "
                                                            "Gold dot: the best."))
