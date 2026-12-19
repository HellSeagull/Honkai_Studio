"""Background Remover 4K: the window, in Video Maker's launcher look.

Left: the pictures (drop them on the window, click +, or paste with Ctrl+V). Middle: before / after preview
(drag across it to move the divider). Right: how to cut and how big to make it. Bottom right: the yellow button
makes every cut-out (PNG with transparency) in the output folder. Results (left bar) shows what was made.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox

import numpy as np
from PIL import Image, ImageGrab, ImageTk

from . import engine as E
from . import upscale as up
from .look import (APP_DIR, DIM, FAINT, GOLD, GOLD_HEX, SIDE_W, SIDEBAR, UI, UI_SEMI, WHITE, YELLOW, YELLOW_HEX,
                   YELLOW_HI, YELLOW_INK, Paint, backdrop, checker, fit_picture, glass, rr_mask, ribbon_band,
                   set_app_id, style_window, wallpaper, wall_key)

from studio.canvaspage import CanvasPage
from studio.i18n import _, N_, ngettext
from studio.switcher import draw_switch

try:
    from tkinterdnd2 import DND_FILES      # works when the window is a TkinterDnD.Tk (studio.shell)
except Exception:                         # drag and drop is a bonus: + and Ctrl+V still work
    DND_FILES = None

SETTINGS_FILE = APP_DIR / "user_settings.json"
PASTE_DIR = APP_DIR / "pasted"
PREVIEW_SIDE = 1400
STEPS = [("cut", N_("Cut-out")), ("done", N_("Results"))]
ROW_H = 72
RED = "#ff8f8f"
PREVIEW_BGS = {"checker": None, "dark": (18, 16, 30), "light": (236, 236, 240), "green": (0, 177, 64)}


@dataclass
class Item:
    path: str
    thumb: Image.Image | None = None
    state: str = "ready"          # ready | busy | done | error
    status: str = "ready"
    result: str = ""
    key: tuple | None = None      # background colour picked by hand (plain colour mode)
    size: tuple = (0, 0)


def short_path(p) -> str:
    parts = Path(p).parts
    return str(p) if len(parts) <= 3 else "…\\" + "\\".join(parts[-2:])


def human_size(n: int) -> str:
    return _("{size} MB").format(size=f"{n / 1e6:.1f}") if n >= 1e6 else _("{size} KB").format(size=f"{n / 1e3:.0f}")


class App(CanvasPage, tk.Frame):
    """BG Remover mode of Honkai Studio (studio.shell)."""
    def __init__(self, master, files=()):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.keys: list = []                  # bound on the window while this mode is shown
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)

        self.cfg = self.read_cfg()
        self.s = E.Settings.from_dict(self.cfg.get("settings", {}))
        if self.s.mode not in (*E.AI_MODELS, "color"):
            self.s.mode = "ai"
        self.models = up.find_models()
        if self.s.upscaler not in {m.key for m in self.models}:
            self.s.upscaler = self.models[0].key
        self.masker = E.Masker()
        self.items: list[Item] = []
        self.sel = -1
        self.page = "cut"
        self.message = ""                     # empty = the first-run hint (translated where drawn)
        self.hits: list = []
        self.hover_key = None
        self.jobs: queue.Queue = queue.Queue()        # window -> cut-out worker
        self.thumb_jobs: queue.Queue = queue.Queue()  # window -> picture reader
        self.calls: queue.Queue = queue.Queue()       # workers -> window (callables)
        self.prev: dict | None = None
        self.prev_gen = 0
        self.prev_busy = False
        self.prev_error = ""
        self.prev_area = None
        self.prev_box = None
        self._pv_cache = None
        self._prev_job = None
        self.split = 0.5
        self.picking = False
        self.prev_bg = self.cfg.get("preview_bg", "checker")
        self.list_scroll = 0
        self.res_scroll = 0
        self.busy = False
        self.cancel = threading.Event()
        self.progress = (0.0, "")
        self.dragging = False
        self._photo = None
        self._pv_photo = None
        self._base = None
        self._wall = wallpaper()
        self._thumbs: dict = {}
        self._res_thumbs: dict = {}
        self._fonts: dict = {}
        self._job = None

        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<B1-Motion>", self.on_drag)
        self.cv.bind("<ButtonRelease-1>", lambda e: setattr(self, "dragging", False))
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.init_canvas_page()
        self.keys += [("<Control-o>", lambda e: self.add_dialog()),
                      ("<Control-v>", lambda e: self.paste()),
                      ("<Delete>", lambda e: self.remove(self.sel) if self.page == "cut" else None),
                      ("<Up>", lambda e: self.select(self.sel - 1)),
                      ("<Down>", lambda e: self.select(self.sel + 1)),
                      ("<Return>", lambda e: self.make()),
                      ("<Escape>", lambda e: self.escape()),
                      ("<F5>", lambda e: self.refresh_results())]
        if DND_FILES:
            try:
                self.cv.drop_target_register(DND_FILES)
                self.cv.dnd_bind("<<Drop>>", self.on_drop)
            except Exception:
                pass
        threading.Thread(target=self.worker, daemon=True).start()
        threading.Thread(target=self.thumb_worker, daemon=True).start()
        self.after(100, self.poll)
        if files:
            self.after(80, lambda: self.add_files(files))

    # ------------------------------------------------------------ settings file
    def read_cfg(self) -> dict:
        try:
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save_cfg(self):
        self.cfg["settings"] = self.s.to_dict()
        self.cfg["preview_bg"] = self.prev_bg
        try:
            SETTINGS_FILE.write_text(json.dumps(self.cfg, indent=2), encoding="utf-8")
        except OSError:
            pass

    def out_dir(self) -> Path:
        return Path(self.s.out_dir) if self.s.out_dir else APP_DIR / "output"

    # ------------------------------------------------------------ pictures in
    def add_files(self, paths):
        new = []
        have = {os.path.normcase(i.path) for i in self.items}
        for p in paths:
            p = Path(p)
            cands = sorted(f for f in p.iterdir() if f.is_file()) if p.is_dir() else [p]
            for f in cands:
                if f.suffix.lower() in E.IMAGE_EXT and f.is_file() and os.path.normcase(str(f)) not in have:
                    have.add(os.path.normcase(str(f)))
                    it = Item(str(f))
                    self.items.append(it)
                    new.append(it)
                    self.thumb_jobs.put(it)
        if new:
            self.message = ngettext("{n} picture added.", "{n} pictures added.", len(new)).format(n=len(new)) + \
                ("" if self.models[0].key != up.LANCZOS_KEY else " " + _("No AI upscaler found: Lanczos is used."))
            self.page = "cut"
            self.select(self.items.index(new[0]))
        else:
            self.message = _("No new pictures (PNG, JPG, WebP, BMP, TIFF).")
            self.redraw()

    def add_dialog(self):
        files = filedialog.askopenfilenames(parent=self, title=_("Add pictures"), filetypes=[
            (_("Pictures"), " ".join(f"*{e}" for e in sorted(E.IMAGE_EXT))), (_("All files"), "*.*")])
        if files:
            self.add_files(files)

    def on_drop(self, e):
        self.add_files(self.tk.splitlist(e.data))

    def paste(self):
        try:
            got = ImageGrab.grabclipboard()
        except Exception:
            got = None
        if isinstance(got, list):
            return self.add_files(got)
        if isinstance(got, Image.Image):
            PASTE_DIR.mkdir(exist_ok=True)
            f = PASTE_DIR / time.strftime("pasted_%Y%m%d_%H%M%S.png")
            got.save(f)
            return self.add_files([f])
        self.message = _("Nothing to paste: copy a picture (or picture files) first.")
        self.redraw()

    def thumb_worker(self):
        while True:
            it = self.thumb_jobs.get()
            try:
                im = Image.open(it.path)
                from PIL import ImageOps
                im = ImageOps.exif_transpose(im)
                it.size = im.size
                im.draft("RGB", (256, 256))
                im = im.convert("RGBA")
                im.thumbnail((256, 256), Image.LANCZOS)
                it.thumb = im
            except Exception as e:
                it.state, it.status = "error", _("can't open: {error}").format(error=e)
            self.calls.put(self.redraw_later)

    # ------------------------------------------------------------ list
    def current(self) -> Item | None:
        return self.items[self.sel] if 0 <= self.sel < len(self.items) else None

    def select(self, i: int):
        if not self.items:
            self.sel = -1
            self.prev = None
            return self.redraw()
        self.sel = max(0, min(i, len(self.items) - 1))
        rows = self.visible_rows()
        if self.sel < self.list_scroll:
            self.list_scroll = self.sel
        elif rows and self.sel >= self.list_scroll + rows:
            self.list_scroll = self.sel - rows + 1
        self.picking = False
        self.request_preview()
        self.redraw()

    def remove(self, i: int):
        if self.busy or not (0 <= i < len(self.items)):
            return
        del self.items[i]
        if self.sel >= len(self.items) or i < self.sel:
            self.sel -= 1
        self.select(max(0, self.sel))

    def clear_done(self):
        if not self.busy:
            self.items = [i for i in self.items if i.state != "done"]
            self.select(0)

    # ------------------------------------------------------------ preview
    def preview_sig(self, it: Item) -> tuple:
        s = self.s
        return (it.path, s.mode, s.tolerance if s.mode == "color" else 0, s.softness if s.mode == "color" else 0,
                s.holes if s.mode == "color" else 0, s.shrink, s.feather, it.key if s.mode == "color" else None)

    def request_preview(self):
        it = self.current()
        if not it or it.state == "error" and not it.size:
            self.prev = None
            return
        sig = self.preview_sig(it)
        if self.prev and self.prev["sig"] == sig:
            return
        self.prev_gen += 1
        gen = self.prev_gen
        s = E.Settings.from_dict(self.s.to_dict())
        self.prev_busy = True
        self.prev_error = ""
        if s.mode in E.AI_MODELS and not self.masker.model_ready(E.AI_MODELS[s.mode][1]):
            self.message = _("Downloading the AI model (once, up to 1 GB)…")
        if self._prev_job:
            self.after_cancel(self._prev_job)
        self._prev_job = self.after(140, lambda: self.jobs.put(("preview", gen, it.path, s, it.key, sig)))

    def preview_ready(self, gen, data):
        if gen != self.prev_gen:
            return
        self.prev_busy = False
        self.prev = data
        self._pv_cache = None
        if self.masker.cpu_note:
            self.message = self.masker.cpu_note
            self.masker.cpu_note = ""
        elif self.message == _("Downloading the AI model (once, up to 1 GB)…"):
            self.message = _("AI model ready.")
        self.redraw()

    def preview_failed(self, gen, err):
        if gen != self.prev_gen:
            return
        self.prev_busy = False
        self.prev = None
        self.prev_error = str(err)
        self.message = _("Preview failed: {error}").format(error=err)
        self.redraw()

    def worker(self):
        """One thread for the AI and the cut-outs (the model sessions are not shared between threads)."""
        while True:
            job = self.jobs.get()
            if job[0] == "preview":
                _op, gen, path, s, key, sig = job
                if gen != self.prev_gen:
                    continue
                try:
                    c = E.cut(path, s, self.masker, key, max_side=PREVIEW_SIDE)
                    full_h, full_w = E.load(path)[0].shape[:2]
                    a8 = (c.alpha * 255 + 0.5).astype(np.uint8)
                    data = {"sig": sig, "path": path, "how": c.how, "key": c.key,
                            "orig": Image.fromarray(c.original).convert("RGBA"),
                            "cut": Image.fromarray(np.dstack([c.rgb, a8]), "RGBA"),
                            "crop": E.crop_box(c.alpha), "full": (full_w, full_h),
                            "f": full_w / c.alpha.shape[1]}
                    self.calls.put(lambda g=gen, d=data: self.preview_ready(g, d))
                except Exception as e:
                    self.calls.put(lambda g=gen, err=e: self.preview_failed(g, err))
            elif job[0] == "batch":
                self.run_batch(job[1], job[2])

    # ------------------------------------------------------------ making the cut-outs
    def make(self):
        if self.busy:
            return
        todo = [i for i in self.items if i.state != "error" or i.size]
        if not todo:
            self.message = _("Add pictures first.")
            return self.redraw()
        s = E.Settings.from_dict(self.s.to_dict())
        s.out_dir = str(self.out_dir())
        for it in todo:
            it.state, it.status = "ready", "waiting…"
        self.busy = True
        self.cancel.clear()
        self.progress = (0.0, _("Starting…"))
        self.message = ngettext("Making {n} cut-out…", "Making {n} cut-outs…", len(todo)).format(n=len(todo))
        self.jobs.put(("batch", todo, s))
        self.redraw()

    def run_batch(self, todo: list[Item], s: E.Settings):
        n, done, t0 = len(todo), 0, time.time()
        for i, it in enumerate(todo):
            if self.cancel.is_set():
                break

            def say(m, it=it, i=i):
                self.calls.put(lambda: self.batch_status(it, "busy", m, i / n, f"{i + 1} / {n} · {Path(it.path).name} · {m}"))
            say(_("starting…"))
            try:
                r = E.process(it.path, s, self.masker, self.models, it.key, say=say, cancel=self.cancel.is_set)
                done += 1
                txt = _("done · {w} × {h} · {secs} s").format(w=r.size[0], h=r.size[1], secs=f"{r.seconds:.0f}")
                self.calls.put(lambda it=it, r=r, txt=txt: (setattr(it, "result", r.path),
                                                             self.batch_status(it, "done", txt, (i + 1) / n, txt)))
            except InterruptedError:
                self.calls.put(lambda it=it: self.batch_status(it, "ready", _("cancelled"), i / n, _("Cancelled")))
                break
            except Exception as e:
                self.calls.put(lambda it=it, e=e: self.batch_status(it, "error", _("failed: {error}").format(error=e), (i + 1) / n, str(e)))
        self.calls.put(lambda: self.batch_done(done, n, time.time() - t0))

    def batch_status(self, it: Item, state, status, frac, line):
        it.state, it.status = state, status
        self.progress = (frac, line)
        self.redraw_later()

    def batch_done(self, done, n, secs):
        self.busy = False
        cancelled = self.cancel.is_set()
        for it in self.items:
            if it.status == "waiting…":
                it.state, it.status = "ready", "ready"
        note = self.masker.cpu_note
        self.masker.cpu_note = ""
        self.message = (_("Cancelled: {done} of {n} made.").format(done=done, n=n) if cancelled else
                        ngettext("Done: {done} of {n} cut-out in {secs} s, saved in {folder}. See them in Results.",
                                 "Done: {done} of {n} cut-outs in {secs} s, saved in {folder}. See them in Results.",
                                 n).format(done=done, n=n, secs=f"{secs:.0f}", folder=short_path(self.out_dir()))
                        ) + (f"  {note}" if note else "")
        self._res_thumbs.clear()
        self.redraw()

    def stop(self):
        if self.busy:
            self.cancel.set()
            self.progress = (self.progress[0], _("Cancelling…"))
            self.redraw()

    # ------------------------------------------------------------ settings changes
    def set(self, name, value):
        if getattr(self.s, name) == value:
            return
        setattr(self.s, name, value)
        if name == "mode":
            self.picking = False
        self.save_cfg()
        self.request_preview()
        self.redraw()

    def step(self, name, d, lo, hi):
        self.set(name, max(lo, min(hi, getattr(self.s, name) + d)))

    def cycle_upscaler(self, d):
        keys = [m.key for m in self.models]
        i = keys.index(self.s.upscaler) if self.s.upscaler in keys else 0
        self.set("upscaler", keys[(i + d) % len(keys)])

    def choose_out(self):
        d = filedialog.askdirectory(parent=self, title=_("Save the cut-outs in…"), initialdir=str(self.out_dir()))
        if d:
            self.s.out_dir = d
            self.save_cfg()
            self._res_thumbs.clear()
            self.message = _("Cut-outs will be saved in {folder}").format(folder=d)
            self.redraw()

    def open_out(self):
        self.out_dir().mkdir(parents=True, exist_ok=True)
        os.startfile(self.out_dir())

    def start_pick(self):
        if not self.prev:
            return
        self.picking = not self.picking
        self.message = _("Click the background in the preview (left of the divider shows the original).") \
            if self.picking else self.message
        self.redraw()

    def auto_key(self):
        it = self.current()
        if it:
            it.key = None
            self.request_preview()
            self.redraw()

    def pick_at(self, px, py):
        """Background colour from the original under the click (median of a small square)."""
        it, pv = self.current(), self.prev
        x0, y0, x1, y1 = self.prev_box
        o = pv["orig"]
        fx, fy = (px - x0) / max(1, x1 - x0) * o.width, (py - y0) / max(1, y1 - y0) * o.height
        a = np.asarray(o.convert("RGB"))
        xi, yi = int(np.clip(fx, 0, o.width - 1)), int(np.clip(fy, 0, o.height - 1))
        patch = a[max(0, yi - 2):yi + 3, max(0, xi - 2):xi + 3].reshape(-1, 3)
        it.key = tuple(int(v) for v in np.median(patch, axis=0))
        self.picking = False
        self.message = _("Background colour set to #{color} for this picture.").format(
            color=f"{it.key[0]:02x}{it.key[1]:02x}{it.key[2]:02x}")
        self.request_preview()
        self.redraw()

    def escape(self):
        if self.picking:
            self.picking = False
            self.redraw()
        elif self.busy:
            self.stop()

    # ------------------------------------------------------------ results page
    def results(self) -> list[Path]:
        d = self.out_dir()
        try:
            files = [f for f in d.iterdir() if f.suffix.lower() == ".png" and "_cutout_" in f.name]
        except OSError:
            return []
        return sorted(files, key=lambda f: f.stat().st_mtime, reverse=True)

    def refresh_results(self):
        self._res_thumbs.clear()
        self.redraw()

    def res_thumb(self, f: Path, px: int) -> Image.Image | None:
        try:
            k = (str(f), f.stat().st_mtime, px)
        except OSError:
            return None
        hit = self._res_thumbs.get(k)
        if hit is None:
            try:
                im = Image.open(f)
                im.thumbnail((px * 2, px * 2), Image.LANCZOS)
                im = im.convert("RGBA")
                size = Image.open(f).size
            except OSError:
                return None
            hit = self._res_thumbs[k] = (im, size)
        return hit

    # ------------------------------------------------------------ events
    def poll(self):
        while True:
            try:
                self.calls.get_nowait()()
            except queue.Empty:
                break
        self.after(60, self.poll)

    def units(self, e):
        return e.x / self.k, e.y / self.k

    def hit_at(self, x, y):
        for box, fn, key in reversed(self.hits):
            if box[0] <= x <= box[2] and box[1] <= y <= box[3]:
                return fn, key
        return None, None

    def in_preview(self, e) -> bool:
        b = self.prev_box
        return bool(b and self.page == "cut" and self.prev and b[0] <= e.x <= b[2] and b[1] <= e.y <= b[3])

    def on_click(self, e):
        fn, key = self.hit_at(*self.units(e))
        if fn is None and self.in_preview(e):
            if self.picking:
                return self.pick_at(e.x, e.y)
            self.dragging = True
            return self.on_drag(e)
        if fn:
            fn()

    def on_drag(self, e):
        if self.dragging and self.prev_box:
            x0, _y0, x1, _y1 = self.prev_box
            self.split = min(1.0, max(0.0, (e.x - x0) / max(1, x1 - x0)))
            self.draw_preview()

    def on_motion(self, e):
        fn, key = self.hit_at(*self.units(e))
        cursor = "hand2" if fn else ("crosshair" if self.picking else "sb_h_double_arrow") if self.in_preview(e) else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, self.box_of(key))   # an overlay: the page is not repainted

    def on_wheel(self, e):
        x, y = self.units(e)
        d = -1 if e.delta > 0 else 1
        if self.page == "cut" and x < 340:
            self.list_scroll = max(0, min(self.list_scroll + d, max(0, len(self.items) - self.visible_rows())))
            self.redraw()
        elif self.page == "done":
            self.res_scroll = max(0, self.res_scroll + d)
            self.redraw()

    def show_page(self, pg):
        self.page = pg
        self.picking = False
        if pg == "done":
            self._res_thumbs.clear()
        self.redraw()

    def can_close(self) -> bool:
        if self.busy and not messagebox.askyesno(_("Background Remover"), _("Cut-outs are being made. Stop and close?"),
                                                 parent=self):
            return False
        self.cancel.set()
        return True

    def save(self):
        self.save_cfg()

    def reopen(self, files=()):
        """Opened again from outside (pictures dropped on BG Remover.bat)."""
        if files:
            self.add_files(files)

    # ------------------------------------------------------------ drawing
    def redraw_later(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(10, self.redraw)

    def font(self, size, weight):
        k = (size, weight)
        if k not in self._fonts:
            self._fonts[k] = tkfont.Font(family=UI_SEMI if weight == "semi" else UI, size=size)
        return self._fonts[k]

    def fit(self, text, size, weight, width) -> str:
        f = self.font(size, weight)
        px = width * self.k
        if f.measure(text) <= px:
            return text
        while text and f.measure(text + "…") > px:
            text = text[:-1]
        return text + "…"

    def panels(self, w, h) -> dict:
        """Where the frosted panels are (96-dpi units)."""
        top, bot = 160, h - 140
        if self.page == "done":
            return {"grid": (120, top, w - 36, bot), "notes": self.notice_box(w, h)}
        sx1 = w - 36
        sx0 = sx1 - 340
        return {"list": (120, top, 330, bot), "preview": (346, top, sx0 - 16, bot), "settings": (sx0, top, sx1, bot),
                "notes": self.notice_box(w, h)}

    def notice_box(self, w, h):
        return 120, h - 122, w - 36 - 74 - 18 - 320 - 24, h - 24

    def base(self, W, H) -> Image.Image:
        """Backdrop, side bar and frosted panels, rebuilt only when the size or the page changes."""
        wk = wall_key()
        if getattr(self, "_wk", None) != wk:          # Settings changed the backdrop
            self._wk, self._wall = wk, wallpaper()
        key = (W, H, self.page, wk)
        if not self._base or self._base[0] != key:
            img = backdrop((W, H), self._wall)
            sw = round(SIDE_W * self.k)
            img.alpha_composite(Image.new("RGBA", (sw, H), SIDEBAR), (0, 0))
            img.alpha_composite(Image.new("RGBA", (1, H), (255, 255, 255, 30)), (sw, 0))
            self._bare = img.copy()                   # without the panels: what a mode change slides them over
            k = self.k
            for name, (x0, y0, x1, y1) in self.panels(W / k, H / k).items():
                tint = (10, 8, 30, 110) if name == "notes" else (18, 14, 48, 120)   # dark enough for small text
                glass(img, tuple(round(v * k) for v in (x0, y0, x1, y1)), round((16 if name == "notes" else 20) * k),
                      tint=tint, blur=round(16 * k))
            self._base = (key, img)
        return self._base[1].copy()

    def redraw(self):
        self._job = None
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        p = Paint(self.base(W, H), self.k)
        p.glass_boxes = [tuple(round(v * self.k) for v in b) for b in self.panels(W / self.k, H / self.k).values()]
        self.layout(p, W / self.k, H / self.k)
        self.present(p, getattr(self, "_bare", None))
        self.draw_preview()

    def rrect(self, p: Paint, box, r, color):
        x0, y0, x1, y1 = p.B(box)
        if x1 - x0 > 1 and y1 - y0 > 1:
            m = rr_mask((x1 - x0, y1 - y0), p.K(r))
            layer = Image.new("RGBA", (x1 - x0, y1 - y0), color)
            layer.putalpha(Image.eval(m, lambda v: v * color[3] // 255))
            p.composite(layer, x0, y0)

    def layout(self, p: Paint, w: float, h: float):
        # side bar
        draw_switch(self, p, "cutout")
        for i, (pg, name) in enumerate(STEPS):
            cy = 132 + i * 80
            active = pg == self.page
            self.hits.append(((0, cy - 34, SIDE_W, cy + 46), lambda pg=pg: self.show_page(pg), f"step:{pg}"))
            if not active and self.hover_key == f"step:{pg}":
                p.circle(SIDE_W / 2, cy, 50, (255, 255, 255, 28))
            if active:
                p.outline((SIDE_W / 2 - 25, cy - 25, SIDE_W / 2 + 25, cy + 25), 25, GOLD + (255,), 2)
                p.rect((0, cy - 16, 3, cy + 16), GOLD + (255,))
            p.icon(SIDE_W / 2, cy, "cut" if pg == "cut" else "done", 16, WHITE if active else FAINT)
            p.text(SIDE_W / 2, cy + 31, self.fit(_(name), 8, "", SIDE_W - 6), 8, fill=DIM if active else FAINT, anchor="n")

        # title + ribbon
        x0 = 128
        title = self.fit(_("Background Remover 4K") if self.page == "cut" else _("Results"), 30, "semi", max(200, w - 128 - 330))
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        band_w, band_h, by = 640, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, self.fit("    ✦    ".join(self.ribbon()), 11, "semi", band_w - 30), 11, "semi", anchor="center")

        # round buttons, top right: add pictures, output folder
        for i, (ic, fn, tip) in enumerate((("folder", self.choose_out, _("Output folder")),
                                           ("add", self.add_dialog, _("Add pictures")))):
            cx, cy = w - 46 - i * 58, 44
            hot = self.hover_key == f"top{i}"
            p.circle(cx, cy, 42, (255, 255, 255, 60 if hot else 34))
            p.icon(cx, cy, ic, 13)
            self.hits.append(((cx - 21, cy - 21, cx + 21, cy + 21), fn, f"top{i}"))
            if hot:
                p.text(cx, cy + 30, tip, 8, fill=DIM, anchor="n")
        p.text(w - 46 - 58 - 34, 44, self.fit(_("Saving to {folder}").format(folder=short_path(self.out_dir())), 9, "", 260), 9, fill=DIM, anchor="e")

        boxes = self.panels(w, h)
        if self.page == "done":
            self.layout_results(p, boxes["grid"])
        else:
            self.draw_list(p, boxes["list"])
            self.draw_preview_panel(p, boxes["preview"])
            self.draw_settings(p, boxes["settings"])
        self.draw_notices(p, boxes["notes"])

        # the yellow button + the round one next to it
        if self.page == "done":
            self.big_button(p, w, h, _("Open folder"), self.open_out, True, "make")
            self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "refresh", self.refresh_results, "round")
        elif self.busy:
            self.big_button(p, w, h, _("Working… {pct} %").format(pct=int(self.progress[0] * 100)), lambda: None, False, "make")
            self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "close", self.stop, "round")
        else:
            n = len([i for i in self.items if i.state != "error" or i.size])
            label = _("Make cut-out") if n <= 1 else _("Make {n} cut-outs").format(n=n)
            self.big_button(p, w, h, label, self.make, n > 0, "make")
            self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "open", self.open_out, "round")

    def ribbon(self) -> list[str]:
        s = self.s
        if self.page == "done":
            n = len(self.results())
            return [ngettext("{n} cut-out", "{n} cut-outs", n).format(n=n), short_path(self.out_dir())]
        label, frame = E.TARGETS[s.target]
        label = _(label)
        parts = [ngettext("{n} picture", "{n} pictures", len(self.items)).format(n=len(self.items)),
                 _("Plain colour") if s.mode == "color" else _(E.AI_MODELS[s.mode][0])]
        parts.append(label if not frame else f"{label} · {frame[0]} × {frame[1]}")
        if frame:
            m = next((m for m in self.models if m.key == s.upscaler), None)
            parts.append(_(m.label) if m else "Lanczos")
        return parts

    def header(self, p, x, y, text, right=""):
        p.text(x, y, self.fit(text, 12, "semi", 250), 12, "semi")
        p.rect((x + 1, y + 28, x + 19, y + 31), YELLOW + (255,))
        if right:
            p.text(x, y, right, 9, fill=FAINT)
        return y + 40

    # ---- list
    def visible_rows(self) -> int:
        h = self.cv.winfo_height() / self.k
        return max(1, int((h - 140 - 12 - (160 + 58)) // ROW_H))

    def draw_list(self, p, box):
        x0, y0, x1, y1 = box
        self.header(p, x0 + 18, y0 + 14, _("Pictures"))
        if self.items:
            n_done = sum(i.state == "done" for i in self.items)
            p.text(x1 - 18, y0 + 18, _("{done}/{n} done").format(done=n_done, n=len(self.items)) if n_done else str(len(self.items)), 9,
                   fill=FAINT, anchor="ne")
        if not self.items:
            hot = self.hover_key == "emptyadd"
            p.circle((x0 + x1) / 2, (y0 + y1) / 2 - 30, 64, (255, 255, 255, 50 if hot else 26))
            p.icon((x0 + x1) / 2, (y0 + y1) / 2 - 30, "add", 20)
            p.text((x0 + x1) / 2, (y0 + y1) / 2 + 16, _("Drop pictures here,\nclick to add them,\nor paste (Ctrl+V)"),
                   10, fill=DIM, anchor="n", width=x1 - x0 - 30)
            self.hits.append(((x0, y0 + 50, x1, y1), self.add_dialog, "emptyadd"))
            return
        rows = max(1, int((y1 - 12 - (y0 + 58)) // ROW_H))
        self.list_scroll = max(0, min(self.list_scroll, len(self.items) - rows))
        for i in range(self.list_scroll, min(len(self.items), self.list_scroll + rows)):
            it = self.items[i]
            ry = y0 + 58 + (i - self.list_scroll) * ROW_H
            rb = (x0 + 10, ry, x1 - 10, ry + ROW_H - 8)
            hot = self.hover_key in (f"row{i}", f"rm{i}")
            if i == self.sel:
                self.rrect(p, rb, 14, (255, 255, 255, 46))
                p.outline(rb, 14, GOLD + (200,), 1)
            elif hot:
                self.rrect(p, rb, 14, (255, 255, 255, 22))
            ts = 52
            if it.thumb is not None:
                key = (it.path, p.K(ts))
                t = self._thumbs.get(key)
                if t is None:
                    t = self._thumbs[key] = fit_picture(it.thumb, (p.K(ts), p.K(ts)), p.K(10))
                p.composite(t, p.K(rb[0] + 6), p.K(ry + 6))
            else:
                self.rrect(p, (rb[0] + 6, ry + 6, rb[0] + 6 + ts, ry + 6 + ts), 10, (255, 255, 255, 30))
            tx = rb[0] + 6 + ts + 10
            tw = rb[2] - tx - (26 if hot else 8)
            p.text(tx, ry + 9, self.fit(Path(it.path).name, 10, "semi", tw), 10, "semi")
            color = {"done": GOLD_HEX, "error": RED, "busy": YELLOW_HEX}.get(it.state, FAINT)
            status = it.status
            if status == "waiting…":
                status = _("waiting…")
            elif it.state == "ready" and status == "ready":
                status = f"{it.size[0]} × {it.size[1]}" if it.size[0] else _("ready")
            elif status == "ready":
                status = _("ready")
            if it.key and self.s.mode == "color":
                status += f" · #{it.key[0]:02x}{it.key[1]:02x}{it.key[2]:02x}"
            p.text(tx, ry + 32, self.fit(status, 9, "", tw), 9, fill=color)
            self.hits.append((rb, lambda i=i: self.select(i), f"row{i}"))
            if hot and not self.busy:
                cx, cy = rb[2] - 16, ry + 32
                if self.hover_key == f"rm{i}":
                    p.circle(cx, cy, 24, (255, 255, 255, 50))
                p.icon(cx, cy, "close", 9, DIM)
                self.hits.append(((cx - 12, cy - 12, cx + 12, cy + 12), lambda i=i: self.remove(i), f"rm{i}"))
        if len(self.items) > rows:                     # scroll bar
            th = (y1 - y0 - 70) * rows / len(self.items)
            ty = y0 + 58 + (y1 - y0 - 70 - th) * self.list_scroll / max(1, len(self.items) - rows)
            self.rrect(p, (x1 - 6, ty, x1 - 3, ty + th), 2, (255, 255, 255, 70))
        if any(i.state == "done" for i in self.items) and not self.busy:
            hot = self.hover_key == "cleardone"
            p.text(x1 - 18, y1 - 22, self.fit(_("Clear done"), 9, "", 74), 9, fill=WHITE if hot else FAINT, anchor="e")
            self.hits.append(((x1 - 90, y1 - 32, x1 - 10, y1 - 10), self.clear_done, "cleardone"))

    # ---- preview
    def draw_preview_panel(self, p, box):
        x0, y0, x1, y1 = box
        self.header(p, x0 + 18, y0 + 14, _("Preview"))
        # background swatches (what the cut-out is shown over)
        bx = x1 - 18
        for name in reversed(list(PREVIEW_BGS)):
            cx, cy = bx - 11, y0 + 27
            col = PREVIEW_BGS[name]
            on = self.prev_bg == name
            if on:
                p.circle(cx, cy, 28, GOLD + (255,))
            if col is None:
                p.paste(fit_picture(checker((p.K(22), p.K(22)), max(2, p.K(5))), (p.K(22), p.K(22)), p.K(11)),
                        cx - 11, cy - 11)
            else:
                p.circle(cx, cy, 22, col + (255,))
            self.hits.append(((cx - 13, cy - 13, cx + 13, cy + 13), lambda n=name: self.set_prev_bg(n), f"bg:{name}"))
            bx -= 32
        p.text(bx - 4, y0 + 27, self.fit(_("Show over"), 9, "", max(40, bx - 4 - (x0 + 120))), 9, fill=DIM, anchor="e")
        self.prev_area = (x0 + 18, y0 + 56, x1 - 18, y1 - 44)
        it = self.current()
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if not it:
            p.text(cx, cy, _("Add a picture to see its cut-out here."), 12, "semi", fill=DIM, anchor="center", width=x1 - x0 - 60)
            self.prev_area = None
            return
        pv = self.prev if self.prev and self.prev["path"] == it.path else None
        if pv is None:
            msg = _("Could not cut this picture:\n{error}").format(error=self.prev_error) if self.prev_error else _("Cutting out…")
            p.text(cx, cy, msg, 12, "semi", fill=RED if self.prev_error else DIM, anchor="center",
                   width=x1 - x0 - 60)
            self.prev_area = None
            return
        # info line: sizes
        p.text(x0 + 18, y1 - 30, self.fit(self.size_line(pv), 9, "", x1 - x0 - 36), 9, fill=DIM)

    def set_prev_bg(self, name):
        self.prev_bg = name
        self._pv_cache = None
        self.save_cfg()
        self.redraw()

    def size_line(self, pv) -> str:
        fw, fh = pv["full"]
        f = pv["f"]
        if self.s.crop:
            cx0, cy0, cx1, cy1 = pv["crop"]
            cw, ch = min(fw, round((cx1 - cx0) * f)), min(fh, round((cy1 - cy0) * f))
        else:
            cw, ch = fw, fh
        (ow, oh), frame = E.out_size(cw, ch, self.s)
        label = E.TARGETS[self.s.target][0]
        scale = ow / cw
        how = _("AI upscale") if scale > 1.05 and self.s.upscaler != up.LANCZOS_KEY else _("resize") \
            if abs(scale - 1) > 0.01 else _("same size")
        out = (_("{w} × {h} on a {fw} × {fh} frame").format(w=ow, h=oh, fw=frame[0], fh=frame[1]) if frame
               else f"{ow} × {oh}")
        return f"{fw} × {fh}" + ("  ·  " + _("crop {w} × {h}").format(w=cw, h=ch) if self.s.crop else "") + \
            "  →  " + _("{out} ({label}, {how} ×{scale})").format(out=out, label=_(label), how=how,
                                                                 scale=f"{scale:.2f}") + f"  ·  {pv['how']}"

    def draw_preview(self):
        """The before / after picture and its divider: canvas items of their own (dragging redraws only them)."""
        self.cv.delete("pv")
        self.prev_box = None
        it = self.current()
        if self.page != "cut" or not self.prev_area or not it or not self.prev or self.prev["path"] != it.path:
            return
        pv = self.prev
        k = self.k
        ax0, ay0, ax1, ay1 = (round(v * k) for v in self.prev_area)
        aw, ah = ax1 - ax0, ay1 - ay0
        o = pv["orig"]
        s = min(aw / o.width, ah / o.height)
        fw, fh = max(1, int(o.width * s)), max(1, int(o.height * s))
        ck = (id(pv), fw, fh, self.prev_bg)
        if not self._pv_cache or self._pv_cache[0] != ck:
            orig = o.resize((fw, fh), Image.LANCZOS)
            col = PREVIEW_BGS.get(self.prev_bg)
            bg = checker((fw, fh), max(6, round(10 * k))) if col is None else Image.new("RGBA", (fw, fh), col + (255,))
            cut = bg.copy()
            cut.alpha_composite(pv["cut"].resize((fw, fh), Image.LANCZOS))
            self._pv_cache = (ck, orig, cut)
        _ck, orig, cut = self._pv_cache
        sx = int(fw * self.split)
        comp = cut.copy()
        if sx > 0:
            comp.paste(orig.crop((0, 0, sx, fh)), (0, 0))
        m = rr_mask((fw, fh), round(12 * k))
        shown = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
        shown.paste(comp, (0, 0), m)
        if self._pv_photo is not None and (self._pv_photo.width(), self._pv_photo.height()) == (fw, fh):
            self._pv_photo.paste(shown)
        else:
            self._pv_photo = ImageTk.PhotoImage(shown)
        px0, py0 = ax0 + (aw - fw) // 2, ay0 + (ah - fh) // 2
        self.prev_box = (px0, py0, px0 + fw, py0 + fh)
        self.cv.create_image(px0, py0, image=self._pv_photo, anchor="nw", tags="pv")
        # crop frame (on the cut-out side)
        if self.s.crop:
            cx0, cy0, cx1, cy1 = pv["crop"]
            r = fw / pv["cut"].width
            self.cv.create_rectangle(px0 + cx0 * r, py0 + cy0 * r, px0 + cx1 * r, py0 + cy1 * r, outline=GOLD_HEX,
                                     dash=(4, 4), tags="pv")
        # labels
        for text, x, anchor in ((_("Original"), px0 + 12 * k, "nw"), (_("Cut-out"), px0 + fw - 12 * k, "ne")):
            for dx, dy, col in ((1, 1, "#0c0a20"), (0, 0, WHITE)):
                self.cv.create_text(x + dx, py0 + 10 * k + dy, text=text, font=(UI_SEMI, 10), fill=col,
                                    anchor=anchor, tags="pv")
        # divider + handle
        dx = px0 + sx
        self.cv.create_line(dx, py0, dx, py0 + fh, fill=WHITE, width=max(1, round(2 * k)), tags="pv")
        r = 16 * k
        cy = py0 + fh / 2
        self.cv.create_oval(dx - r, cy - r, dx + r, cy + r, fill=WHITE, outline="", tags="pv")
        self.cv.create_text(dx, cy, text="", font=("Segoe Fluent Icons", 8), fill="#1c1838", tags="pv")
        if self.prev_busy:
            self.cv.create_text(px0 + fw / 2, py0 + fh - 14 * k, text=_("Updating…"), font=(UI_SEMI, 10),
                                fill=YELLOW_HEX, anchor="s", tags="pv")
        if self.picking:
            self.cv.create_text(px0 + fw / 2, py0 + 12 * k, text=_("Click the background colour"), font=(UI_SEMI, 11),
                                fill=YELLOW_HEX, anchor="n", tags="pv")

    # ---- settings
    def draw_settings(self, p, box):
        x0, y0, x1, y1 = box
        X, W = x0 + 20, x1 - x0 - 40
        s = self.s
        y = self.header(p, X, y0 + 14, _("Background"))
        y = self.seg(p, X, y, W, [(k, _(v[0])) for k, v in E.AI_MODELS.items()] + [("color", _("Colour"))], s.mode,
                     lambda v: self.set("mode", v), "mode")
        about = _(E.AI_MODELS[s.mode][2]) if s.mode in E.AI_MODELS else \
            _("Removes one colour (green screen, white, any flat colour), picked from the border.")
        p.text(X, y + 2, about, 9, fill=DIM, width=W)
        lines = int(self.font(9, "").measure(about) / (W * self.k)) + 1       # wrapped: reserve what it takes
        y += max(48 if s.mode == "color" else 36, lines * 17 + (14 if s.mode == "color" else 2))
        if s.mode == "color":
            it = self.current()
            key = (it.key if it and it.key else None) or (self.prev["key"] if self.prev and self.prev.get("key") else None)
            p.text(X, y + 14, _("Colour"), 10, fill=DIM, anchor="w")
            if key:
                picked = bool(it and it.key)
                p.circle(X + 76, y + 14, 24, GOLD + (255,) if picked else (255, 255, 255, 200))
                p.circle(X + 76, y + 14, 18, tuple(key) + (255,))
                p.text(X + 94, y + 14, f"#{key[0]:02x}{key[1]:02x}{key[2]:02x}", 9, "semi", fill=WHITE, anchor="w")
            bx = X + W
            for label, fn, kk, on in ((_("Pick"), self.start_pick, "pick", self.picking), (_("Auto"), self.auto_key, "auto", False)):
                bw = 50
                self.small_pill(p, (bx - bw, y + 2, bx, y + 26), label, on, kk)
                self.hits.append(((bx - bw, y + 2, bx, y + 26), fn, kk))
                bx -= bw + 6
            y += 34
            y = self.stepper(p, X, y, W, _("Tolerance"), str(s.tolerance), lambda d: self.step("tolerance", d * 2, 0, 100), "tol")
            y = self.stepper(p, X, y, W, _("Softness"), str(s.softness), lambda d: self.step("softness", d * 2, 0, 100), "soft")
            y = self.switch(p, X, y, W, _("Also inside (gaps, holes)"), s.holes, lambda: self.set("holes", not s.holes), "holes")
            y += 6
        y = self.header(p, X, y + 4, _("Edges"))
        y = self.stepper(p, X, y, W, _("Shrink"), f"{s.shrink} px", lambda d: self.step("shrink", d, 0, 8), "shrink")
        y = self.stepper(p, X, y, W, _("Feather"), f"{s.feather} px", lambda d: self.step("feather", d, 0, 8), "feather")
        y = self.header(p, X, y + 10, _("Size"))
        y = self.seg(p, X, y, W, [(k, _(v[0])) for k, v in E.TARGETS.items()], s.target, lambda v: self.set("target", v),
                     "target")
        if E.TARGETS[s.target][1]:
            y = self.seg(p, X, y + 2, W, [("fit", _("Fit inside")), ("full", _("Full frame"))], s.frame,
                         lambda v: self.set("frame", v), "frame")
            fw, fh = E.TARGETS[s.target][1]
            note = (_("The cut-out fits inside {w} × {h}, on a transparent frame of that size.") if s.frame == "full"
                    else _("The cut-out fits inside {w} × {h}.")).format(w=fw, h=fh)
            p.text(X, y + 2, note, 9, fill=DIM, width=W)
            y += max(24, (int(self.font(9, "").measure(note) / (W * self.k)) + 1) * 17 + 6)
        y = self.switch(p, X, y, W, _("Crop to the character"), s.crop, lambda: self.set("crop", not s.crop), "crop")
        if E.TARGETS[s.target][1]:
            m = next((m for m in self.models if m.key == s.upscaler), self.models[0])
            y = self.stepper(p, X, y, W, _("Upscaler"), _(m.label), self.cycle_upscaler, "ups", value_w=170)

    def small_pill(self, p, box, label, on, key):
        hot = self.hover_key == key
        if on:
            p.pill(box, (255, 255, 255, 235), False)
        else:
            p.pill(box, (255, 255, 255, 60 if hot else 30), False)
        p.text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, self.fit(label, 9, "semi", box[2] - box[0] - 10), 9, "semi",
               fill="#1c1838" if on else WHITE, anchor="center")

    def seg(self, p, x, y, w, options, current, fn, key):
        """A row of pills, the chosen one filled."""
        gap = 6
        bw = (w - gap * (len(options) - 1)) / len(options)
        for i, (val, label) in enumerate(options):
            b = (x + i * (bw + gap), y, x + i * (bw + gap) + bw, y + 30)
            self.small_pill(p, b, label, val == current, f"{key}:{val}")
            self.hits.append((b, lambda v=val: fn(v), f"{key}:{val}"))
        return y + 38

    def stepper(self, p, x, y, w, label, value, fn, key, value_w=70):
        p.text(x, y + 14, self.fit(label, 10, "", w - value_w - 62), 10, fill=DIM, anchor="w")
        r = x + w
        for d, ic, cx in ((1, "right", r - 12), (-1, "left", r - 12 - value_w - 24)):
            hot = self.hover_key == f"{key}{d}"
            p.circle(cx, y + 14, 24, (255, 255, 255, 60 if hot else 28))
            p.icon(cx, y + 14, ic, 8)
            self.hits.append(((cx - 13, y, cx + 13, y + 28), lambda d=d: fn(d), f"{key}{d}"))
        p.text(r - 24 - value_w / 2, y + 14, self.fit(value, 10, "semi", value_w), 10, "semi", anchor="center")
        return y + 32

    def switch(self, p, x, y, w, label, on, fn, key):
        p.text(x, y + 14, self.fit(label, 10, "", w - 52), 10, fill=DIM, anchor="w")
        bx1, bx0 = x + w, x + w - 40
        hot = self.hover_key == key
        p.pill((bx0, y + 4, bx1, y + 24), (YELLOW + (255,)) if on else (255, 255, 255, 60 if hot else 34), False)
        kx = bx1 - 10 if on else bx0 + 10
        p.circle(kx, y + 14, 14, (28, 26, 18, 255) if on else (255, 255, 255, 230))
        self.hits.append(((x, y, bx1, y + 28), fn, key))
        return y + 32

    # ---- results
    def layout_results(self, p, box):
        x0, y0, x1, y1 = box
        files = self.results()
        self.header(p, x0 + 22, y0 + 16, _("Cut-outs"))
        p.text(x1 - 22, y0 + 20, self.fit(_("Click one to open it · F5 reads the folder again"), 9, "", x1 - x0 - 250), 9, fill=FAINT,
               anchor="ne")
        if not files:
            p.text((x0 + x1) / 2, (y0 + y1) / 2, _("No cut-outs in this folder yet."), 13, "semi", fill=DIM,
                   anchor="center")
            return
        tw, th, gap = 200, 236, 18
        cols = max(1, int((x1 - x0 - 44 + gap) // (tw + gap)))
        rows_vis = max(1, int((y1 - y0 - 70 + gap) // (th + gap)))
        rows = (len(files) + cols - 1) // cols
        self.res_scroll = max(0, min(self.res_scroll, rows - rows_vis))
        for idx in range(self.res_scroll * cols, min(len(files), (self.res_scroll + rows_vis) * cols)):
            f = files[idx]
            r, c = divmod(idx - self.res_scroll * cols, cols)
            tx, ty = x0 + 22 + c * (tw + gap), y0 + 64 + r * (th + gap)
            hot = self.hover_key == f"res{idx}"
            self.rrect(p, (tx, ty, tx + tw, ty + th), 14, (255, 255, 255, 40 if hot else 20))
            if hot:
                p.outline((tx, ty, tx + tw, ty + th), 14, GOLD + (220,), 1)
            got = self.res_thumb(f, p.K(tw - 16))
            if got:
                im, size = got
                S = p.K(tw - 16)
                cell = checker((S, S), max(4, p.K(8)))
                pic = fit_picture(im, (S, S), 0, cover=False)
                cell.alpha_composite(pic)
                out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
                out.paste(cell, (0, 0), rr_mask((S, S), p.K(10)))
                p.composite(out, p.K(tx + 8), p.K(ty + 8))
                try:
                    mb = human_size(f.stat().st_size)
                except OSError:
                    mb = ""
                p.text(tx + 10, ty + tw - 4, self.fit(f.name, 9, "semi", tw - 20), 9, "semi")
                p.text(tx + 10, ty + tw + 14, f"{size[0]} × {size[1]} · {mb}", 8, fill=FAINT)
            self.hits.append(((tx, ty, tx + tw, ty + th), lambda f=f: os.startfile(f), f"res{idx}"))
        if rows > rows_vis:
            p.text(x1 - 22, y1 - 22, _("Rows {a}-{b} of {n} · scroll for more").format(
                a=self.res_scroll + 1, b=min(rows, self.res_scroll + rows_vis), n=rows), 9, fill=FAINT, anchor="e")

    # ---- bottom
    def draw_notices(self, p, box):
        nx0, ny0, nx1, ny1 = box
        p.text(nx0 + 22, ny0 + 12, _("Notices"), 12, "semi")
        p.rect((nx0 + 23, ny0 + 40, nx0 + 41, ny0 + 43), YELLOW + (255,))
        if self.busy:
            frac, line = self.progress
            p.text(nx0 + 22, ny0 + 52, self.fit(line, 10, "", nx1 - nx0 - 44), 10, fill=DIM)
            bx0, bx1, by = nx0 + 22, nx1 - 22, ny0 + 78
            self.rrect(p, (bx0, by, bx1, by + 6), 3, (255, 255, 255, 40))
            if frac > 0:
                self.rrect(p, (bx0, by, bx0 + max(6, (bx1 - bx0) * frac), by + 6), 3, YELLOW + (255,))
        else:
            p.text(nx0 + 22, ny0 + 52, self.message or _("Drop pictures on the window, click + to add them, or paste one with Ctrl+V."), 10, fill=DIM,
                   width=nx1 - nx0 - 44)

    def big_button(self, p, w, h, label, fn, ready=True, key="make"):
        bw, bh = 320, 74
        bx, by = w - 36 - 74 - 18 - bw, h - 24 - bh - 12
        hot = self.hover_key == key
        color = ((YELLOW_HI if hot else YELLOW) + (255,)) if ready else (120, 112, 150, 255)
        p.pill((bx, by, bx + bw, by + bh), color, ink_circle=True)
        p.icon(bx + bh / 2 + bh * 0.12, by + bh / 2, "play", 13, YELLOW_HEX if ready else "#8a84a8")
        p.text(bx + bh + (bw - bh) / 2 - 6, by + bh / 2, self.fit(label, 17, "semi", bw - bh - 24), 17, "semi",
               fill=YELLOW_INK if ready else "#3b3656", anchor="center")
        self.hits.append(((bx, by, bx + bw, by + bh), fn, key))

    def round_button(self, p, cx, cy, icon, fn, key):
        p.circle(cx, cy, 74, (40, 36, 70, 235 if self.hover_key == key else 200))
        p.icon(cx, cy, icon, 17, WHITE if self.hover_key == key else DIM)
        self.hits.append(((cx - 37, cy - 37, cx + 37, cy + 37), fn, key))


def dpi_aware():
    """Sharp on scaled screens (125 %, 150 %…): the layout is scaled by hand (Paint), like Video Maker."""
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def main(files=()):
    """Honkai Studio's window, in BG Remover mode."""
    from studio.shell import run
    run("cutout", files=list(files))
