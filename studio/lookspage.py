"""Looks mode: the filters given to pictures put into a card, and the looks made of them (Template_Generator/filters.json).

Left: the looks, then the filters (colour adjust, colourize, gradient map, inner glow, shadow / glow / outline, and the
curves imported from GIMP). Middle: a Library picture with the selected look or filter, as a card would show it (the
picture is worked at card size, ~900 px, then shown smaller). Right: the selected one's values.

A look = colour filters in order, then shadows in order; a column of the Card page names a look (mode.json "upload"
→ "look") and its Look pills can pick another one. Every change is written to filters.json at once; the file is
watched (studio/watch.py), so an edit made elsewhere shows here, and the next card uses it.
"""
from __future__ import annotations

import copy
import json
import tkinter as tk
from tkinter import messagebox

import numpy as np
from PIL import Image, ImageColor

from studio.canvaspage import CanvasPage, Slider
from studio.i18n import _, N_, ngettext
from studio.look import (SIDE_W, SIDEBAR, DIM, FAINT, GOLD_HEX, WHITE, UI, Paint, backdrop, ribbon_band,
                          rr_mask)
from studio.switcher import draw_switch
from studio.watch import watch
from studio import appearance as ap
from Template_Generator import filters as F
from videomaker.launcher import Recordings
from videomaker.tgpage import PANEL_TINT

WORK = 900                       # the picture is worked at this size (px of a card), like it would be in a card
SWATCHES = ["#ffffff", "#000000", "#f6d77a", "#7b4fe0", "#ff5fa2", "#4fd2ff", "#ff6a3d"]
SHORT = {"curves": N_("curve"), "adjust": N_("colour"), "colorize": N_("colourize"), "gradient_map": N_("gradient"),
         "inner_glow": N_("inner glow"), "shadow": N_("shadow")}
STYLE_NAMES = {"shadow": N_("Shadow"), "glow": N_("Glow"), "outline": N_("Outline")}
# the kinds' names as F.KIND_NAMES spells them (they are also the names new filters start with: stored, never translated)
KIND_LABELS = {"curves": N_("Curves (from GIMP)"), "adjust": N_("Colour adjust"), "colorize": N_("Colourize"),
               "gradient_map": N_("Gradient map"), "inner_glow": N_("Inner glow"),
               "shadow": N_("Shadow / glow / outline")}
# (value key, label, lo, hi, step) per kind / shadow style
FIELDS = {
    "adjust": [("hue", N_("Hue"), -180, 180, 1), ("saturation", N_("Saturation"), -100, 100, 1),
               ("lightness", N_("Lightness"), -100, 100, 1), ("brightness", N_("Brightness"), -100, 100, 1),
               ("contrast", N_("Contrast"), -100, 100, 1)],
    "colorize": [("strength", N_("Strength"), 0, 1, 0.01)],
    "gradient_map": [("strength", N_("Strength"), 0, 1, 0.01)],
    "inner_glow": [("size", N_("Size"), 1, 80, 1), ("opacity", N_("Opacity"), 0, 1, 0.01)],
    "shadow": [("x", N_("Across"), -80, 80, 0.5), ("y", N_("Down"), -80, 80, 0.5), ("radius", N_("Blur"), 0, 40, 0.5),
               ("grow_radius", N_("Spread"), 0, 30, 1), ("opacity", N_("Opacity"), 0, 1, 0.01)],
    "glow": [("radius", N_("Blur"), 0, 60, 0.5), ("grow_radius", N_("Spread"), 0, 30, 1), ("opacity", N_("Opacity"), 0, 1, 0.01)],
    "outline": [("grow_radius", N_("Width"), 1, 30, 1), ("radius", N_("Softness"), 0, 10, 0.5),
                ("opacity", N_("Opacity"), 0, 1, 0.01)],
}


def hexof(c) -> str:
    try:
        return "#%02x%02x%02x" % ImageColor.getrgb(c)[:3] if isinstance(c, str) else "#%02x%02x%02x" % tuple(
            round(v * 255) for v in c[:3])
    except (ValueError, TypeError):
        return "#ffffff"


def checker(w: int, h: int, n: int) -> Image.Image:
    """A dark checkerboard (what's see-through in the picture)."""
    yy, xx = np.mgrid[0:h, 0:w]
    a = (((yy // n) + (xx // n)) % 2).astype(np.uint8)
    rgb = np.where(a[..., None] == 1, np.array([34, 29, 70], np.uint8), np.array([26, 22, 56], np.uint8))
    return Image.fromarray(np.dstack([rgb, np.full((h, w), 255, np.uint8)]), "RGBA")


class LooksPage(CanvasPage, tk.Frame):
    notices = Recordings.notices
    fit = Recordings.fit

    def __init__(self, master):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.hits: list = []
        self.hover_key = None
        self.message = ""
        self._base = None
        self._job = None
        self._prev_cache: dict = {}
        self.entries: dict = {}
        self.keys = []
        self.data = F.load()
        self.sel = ("look", next(iter(self._looks()), "")) if self._looks() else ("preset", next(iter(self._presets()), ""))
        self.adding = ""                 # "colour" / "shadow" (a look's + Add), "new" (+ New filter)
        self.undone = None               # the last deleted (what, name, value): Undo puts it back
        self.lscroll = 0
        self.rscroll = 0
        self.game = "HSR"
        self.pic_i = 0
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.init_canvas_page()
        watch(self, F.FILE, self.reload)

    def save(self):
        self.commit_entries()

    # ------------------------------------------------------------ data
    def _looks(self) -> dict:
        return {k: v for k, v in self.data.get("looks", {}).items() if not k.startswith("_") and isinstance(v, dict)}

    def _presets(self) -> dict:
        return self.data.get("presets", {})

    def reload(self):
        self.data = F.load()
        what, name = self.sel
        if name not in (self._looks() if what == "look" else self._presets()):
            self.sel = ("look", next(iter(self._looks()), ""))
        self.redraw_later()

    def write(self, msg: str = ""):
        try:
            F.save(self.data)
            self.message = msg
        except OSError as e:
            self.message = _("Not saved: {error}").format(error=e)
        self.redraw_later()

    def select(self, what: str, name: str):
        self.commit_entries()
        self.sel, self.adding, self.rscroll = (what, name), "", 0
        self.message = ""
        self.redraw_later()

    def new_name(self, base: str, table: dict) -> str:
        n, name = 1, base
        while name in table:
            n += 1
            name = f"{base} {n}"
        return name

    def new_look(self):
        name = self.new_name("New look", self.data.setdefault("looks", {}))
        self.data["looks"][name] = {"curves": [], "shadows": []}
        self.sel = ("look", name)
        self.write(_("{name} made: add colour filters and shadows on the right.").format(name=name))

    def new_preset(self, kind: str):
        name = self.new_name(F.KIND_NAMES[kind].split(" (")[0].split(" /")[0], self.data.setdefault("presets", {}))
        p = {"kind": kind, "values": copy.deepcopy(F.DEFAULTS[kind])}
        if kind == "shadow":
            p["style"] = "shadow"
        self.data["presets"][name] = p
        self.sel, self.adding = ("preset", name), ""
        self.write(_("{name} made.").format(name=name))

    def duplicate(self):
        what, name = self.sel
        table = self.data["looks" if what == "look" else "presets"]
        new = self.new_name(f"{name} copy", table)
        table[new] = copy.deepcopy(table[name])
        self.sel = (what, new)
        self.write(_("{new} made from {name}.").format(new=new, name=name))

    def delete(self):
        what, name = self.sel
        used = F.used_by(name)
        if used:
            self.message = _("{name} is used by {used}: take it out there first.").format(name=name, used=", ".join(used))
            self.redraw_later()
            return
        if not messagebox.askyesno(_("Delete"), _(
                "Delete {name} from filters.json?\n\nIts values go with it. Undo (in this panel) brings it back; it is "
                "also kept in filters.deleted.json next to filters.json.").format(name=name), parent=self):
            return
        table = self.data["looks" if what == "look" else "presets"]
        value = copy.deepcopy(table.get(name))
        try:
            from videomaker.cleanup import keep_deleted
            keep_deleted(F.FILE, {"table": "looks" if what == "look" else "presets", "name": name, "value": value})
        except OSError as e:
            self.message = _("⚠ {name} was not deleted: filters.deleted.json could not be written ({error}).").format(
                name=name, error=e)
            return self.redraw_later()
        table.pop(name, None)
        self.undone = (what, name, value)
        self.sel = ("look", next(iter(self._looks()), ""))
        self.write(_("{name} removed from filters.json.").format(name=name))

    def undo_delete(self):
        if not self.undone:
            return
        what, name, value = self.undone
        table = self.data.setdefault("looks" if what == "look" else "presets", {})
        back = name if name not in table else self.new_name(name, table)
        table[back] = value
        self.undone = None
        self.sel, self.adding, self.rscroll = (what, back), "", 0
        self.write(_("{name} is back in filters.json.").format(name=back))

    def rename(self, text: str):
        what, old = self.sel
        new = text.strip()
        if not new or new == old:
            return
        try:
            F.rename(old, new, "looks" if what == "look" else "presets")
        except ValueError as e:
            self.message = (_("That name is taken.") if "taken" in str(e)
                            else _("Nothing to rename.") if "Nothing" in str(e) else str(e))
            self.redraw_later()
            return
        self.data = F.load()
        self.sel = (what, new)
        self.message = _("Renamed to {new} (filters.json and the modes that name it).").format(new=new)
        self.redraw_later()

    def preset_values(self) -> dict:
        return self._presets()[self.sel[1]].setdefault("values", {})

    def set_value(self, key, v):
        self.preset_values()[key] = round(v, 3) if isinstance(v, float) else v
        self.write()

    def set_style(self, style: str):
        p = self._presets()[self.sel[1]]
        col = p.get("values", {}).get("color")
        p["style"], p["values"] = style, copy.deepcopy(F.STYLE_DEFAULTS[style])
        if col:
            p["values"]["color"] = col
        self.write()

    def look_list(self, key: str) -> list:
        return self._looks()[self.sel[1]].setdefault(key, [])

    def look_move(self, key: str, i: int, d: int):
        lst = self.look_list(key)
        j = i + d
        if 0 <= j < len(lst):
            lst[i], lst[j] = lst[j], lst[i]
            self.write()

    def look_remove(self, key: str, i: int):
        self.look_list(key).pop(i)
        self.write()

    def look_add(self, key: str, name: str):
        self.look_list(key).append(name)
        self.adding = ""
        self.write()

    # ------------------------------------------------------------ preview
    def pictures(self) -> list:
        from videomaker.slotform import library
        lib = library(self.game)
        if lib is None:
            return []
        out = []
        for kind in ("character", "splash", "boss", "king"):
            for it in lib.of_kind(kind):
                for rels in (it.get("pictures") or {}).values():
                    for rel in rels:
                        out.append((it.get("name", ""), lib.path(rel)))
        return out

    def steps(self) -> tuple[list, list]:
        """(colour presets, shadow values) of what's selected, as dicts."""
        what, name = self.sel
        pre = self._presets()
        if what == "preset":
            p = pre.get(name) or {}
            return ([p], []) if p.get("kind") in F.COLOUR_KINDS else ([], [p.get("values", {})] if p else [])
        lk = self._looks().get(name) or {}
        cols = [pre[n] for n in lk.get("curves") or [] if n in pre]
        shs = [pre[n].get("values", {}) for n in lk.get("shadows") or [] if (pre.get(n) or {}).get("kind") == "shadow"]
        return cols, shs

    def preview(self, path, box_w: int, box_h: int) -> Image.Image | None:
        cols, shs = self.steps()
        key = (str(path), json.dumps([cols, shs], sort_keys=True), box_w, box_h)
        got = self._prev_cache.get(key)
        if got is not None:
            return got

        def make():
            try:
                im = Image.open(path).convert("RGBA")
            except OSError:
                return None
            im.thumbnail((WORK, WORK), Image.LANCZOS)
            im = F.apply(im, cols)
            arr = np.asarray(im, np.float32) / 255
            if shs:
                from Template_Generator import piltext
                for sh in shs:
                    sh = dict(sh)
                    sh["grow-radius"] = sh.pop("grow_radius", 0)
                    arr, _a, _b = piltext.drop_shadow(arr, sh)
            out = Image.fromarray((np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA")
            out.thumbnail((box_w, box_h), Image.LANCZOS)
            return out

        def keep(out):
            if len(self._prev_cache) > 24:
                self._prev_cache.clear()
            self._prev_cache[key] = out
        if not getattr(self, "_prev_once", False):   # the first one (a big Library picture, a second or so): in the
            def done(out):                               # background, the page shown meanwhile
                self._prev_once = True
                if out is not None:
                    keep(out)
                    self.redraw_later()
            self.in_background("preview", make, done)
            return None
        out = make()
        if out is not None:
            keep(out)
        return out

    # ------------------------------------------------------------ events
    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key
        return None, None

    def on_click(self, e):
        self.cv.focus_set()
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
        d = -1 if e.delta > 0 else 1
        if e.x / self.k < 420:
            self.lscroll = max(0, self.lscroll + d)
        else:
            self.rscroll = max(0, self.rscroll + d * 60)
        self.redraw_later()

    def pick_pic(self, d: int):
        self.pic_i += d
        self.redraw_later()

    # ------------------------------------------------------------ entries
    def entry(self, key, box, value, apply):
        got = self.entries.get(key)
        if got is None:
            fr = tk.Frame(self.cv, bg="#231d4e", highlightthickness=1, highlightbackground="#4b4385",
                          highlightcolor=GOLD_HEX)
            e = tk.Entry(fr, bg="#231d4e", fg=WHITE, insertbackground=WHITE, relief="flat", bd=0, font=(UI, 10),
                         highlightthickness=0, selectbackground="#5a4ea0", selectforeground=WHITE)
            e.pack(fill="both", expand=True, padx=round(6 * self.k))
            e.frame, e._shown = fr, None
            e.bind("<Return>", lambda ev, k=key: (self.commit_one(k), self.cv.focus_set()))
            e.bind("<FocusOut>", lambda ev, k=key: self.commit_one(k))
            e.bind("<Escape>", lambda ev: self.cv.focus_set())
            got = [e, apply]
            self.entries[key] = got
        e = got[0]
        got[1] = apply
        try:
            focused = self.focus_get() is e
        except (tk.TclError, KeyError):
            focused = False
        if not focused and e._shown != value:
            e.delete(0, "end")
            e.insert(0, value)
            e._shown = value
        self.widgets.append((e.frame, box))

    def commit_one(self, key):
        got = self.entries.get(key)
        if not got:
            return
        e, apply = got
        try:
            text = e.get()
        except tk.TclError:
            return
        if text != e._shown:
            e._shown = text
            apply(text)

    def commit_entries(self):
        for k in list(self.entries):
            self.commit_one(k)

    # ------------------------------------------------------------ drawing helpers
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
        if self.defer_paint():
            return
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        p = Paint(self.base(W, H), self.k, self._base[0] if self._base else None)
        self.layout(p, W / self.k, H / self.k)
        self.present(p, self._base[1] if self._base else None)

    def button(self, p, box, label, fn, key, on=False, enabled=True):
        hot = self.hover_key == key
        p.pill(box, (255, 255, 255, 235) if on else (255, 255, 255, (58 if hot else 28) if enabled else 12), False)
        p.text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, self.fit(label, 9, "semi", box[2] - box[0] - 8), 9,
               "semi", fill="#1c1838" if on else WHITE if enabled else FAINT, anchor="center")
        if enabled:
            self.hits.append((box, fn, key))

    def pills(self, p, x, y, w, options, current, fn, key, h=26):
        """[(value, label)] side by side over w; returns the y under them."""
        gap = 5
        bw = (w - gap * (len(options) - 1)) / max(1, len(options))
        for i, (val, lab) in enumerate(options):
            b = (x + i * (bw + gap), y, x + i * (bw + gap) + bw, y + h)
            self.button(p, b, lab, lambda v=val: fn(v), f"{key}:{val}", on=val == current)
        return y + h

    def icon_btn(self, p, cx, cy, glyph, fn, key, enabled=True):
        b = (cx - 12, cy - 12, cx + 12, cy + 12)
        p.icon(cx, cy, glyph, 9, WHITE if enabled else FAINT)
        if enabled:
            self.hits.append((b, fn, key))

    def slider(self, p, x, y, w, label, key, value, lo, hi, step, apply, default=None):
        value = min(hi, max(lo, float(value)))
        p.text(x, y + 11, self.fit(label, 9, "", 88), 9, fill=DIM, anchor="w")
        tx0, tx1 = x + 92, x + w - 50
        p.pill((tx0, y + 8, tx1, y + 14), (255, 255, 255, 40))
        dec = 2 if step < 0.1 else 1 if step < 1 else 0
        shown = f"{value:+.{dec}f}" if lo < 0 and value else f"{value:.{dec}f}"
        p.text(x + w, y + 11, shown, 9, fill=WHITE, anchor="e")
        sl = Slider(key, (tx0, y, tx1, y + 22), value, lo, hi, apply=apply, step=step, reset=default)
        sl.draw(self, p)
        self.drags.append(((tx0 - 8, y, tx1 + 8, y + 22), sl))
        return y + 30

    def colour(self, p, x, y, w, label, key, value, apply):
        """A colour: its swatch, its #hex (typed), the quick swatches and Pick…"""
        p.text(x, y + 13, self.fit(label, 9, "", 88), 9, fill=DIM, anchor="w")
        sx = x + 92
        p.rect((sx, y + 3, sx + 22, y + 23), ImageColor.getrgb(hexof(value)) + (255,))
        p.outline((sx, y + 3, sx + 22, y + 23), 2, (255, 255, 255, 90), 1)
        self.entry(key, (sx + 30, y, sx + 112, y + 26), hexof(value),
                   lambda t: apply(t.strip()) if self._valid(t.strip()) else None)
        pick = _("Pick…")
        bw = max(40, int(p.tw(pick, 9, "semi")) + 24)
        bx = sx + 122
        for c in SWATCHES:
            if bx + 16 > x + w - bw - 4:
                break
            b = (bx, y + 5, bx + 16, y + 21)
            p.rect(b, ImageColor.getrgb(c) + (255,))
            self.hits.append((b, lambda c=c: apply(c), f"{key}:sw:{c}"))
            bx += 20
        self.button(p, (x + w - bw, y + 1, x + w, y + 25), pick, lambda: self.pick_colour(value, apply), f"{key}:pick")
        return y + 34

    @staticmethod
    def _valid(c: str) -> bool:
        try:
            ImageColor.getrgb(c)
            return True
        except ValueError:
            return False

    def pick_colour(self, value, apply):
        from tkinter import colorchooser
        got = colorchooser.askcolor(hexof(value), parent=self, title=_("Colour"))
        if got and got[1]:
            apply(got[1])

    # ------------------------------------------------------------ layout
    def layout(self, p: Paint, w: float, h: float):
        draw_switch(self, p, "looks")
        x0 = 128
        title = self.fit(_("Looks"), 30, "semi", w - x0 - 40)
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        band_w, band_h, by = 600, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        parts = [ngettext("{n} look", "{n} looks", len(self._looks())).format(n=len(self._looks())),
                 ngettext("{n} filter", "{n} filters", len(self._presets())).format(n=len(self._presets())),
                 "filters.json"]
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, self.fit("    ✦    ".join(parts), 11, "semi", band_w - 24), 11,
               "semi", anchor="center")
        py0, py1 = 160, h - 140
        lx0, lx1 = 120, 400
        rx1 = w - 36
        rx0 = rx1 - 400
        self.layout_list(p, lx0, py0, lx1, py1)
        self.layout_preview(p, lx1 + 16, py0, rx0 - 16, py1)
        self.layout_editor(p, rx0, py0, rx1, py1)
        self.notices(p, w, h, self.message or _("Every change is saved in filters.json at once; the next card uses it. "
                                                            "Double-click a slider: back to its default."))

    def layout_list(self, p, x0, y0, x1, y1):
        p.glass((x0, y0, x1, y1), 20, tint=PANEL_TINT)
        X, X1 = x0 + 18, x1 - 18
        rows = [("head", _("LOOKS"))] + [("look", n) for n in self._looks()] + [("newlook", "")]
        rows += [("head", _("FILTERS"))] + [("preset", n) for n in self._presets()] + [("newpreset", "")]
        if self.adding == "new":
            rows += [("kind", k) for k in F.KINDS if k != "curves"]
        room = int((y1 - y0 - 30) // 32)
        self.lscroll = min(self.lscroll, max(0, len(rows) - room))
        y = y0 + 16
        for kind, name in rows[self.lscroll:self.lscroll + room]:
            if kind == "head":
                p.text(X, y + 16, self.fit(name, 10, "semi", X1 - X), 10, "semi", fill=GOLD_HEX, anchor="w")
            elif kind in ("look", "preset"):
                on = self.sel == (kind, name)
                b = (X - 8, y + 2, X1 + 8, y + 30)
                if on:
                    p.pill(b, (255, 255, 255, 40), False)
                tag = "" if kind == "look" else _(SHORT.get(self._presets()[name].get("kind"), ""))
                tw = p.tw(tag, 8) + 10 if tag else 0
                p.text(X, y + 16, self.fit(name, 10, "semi" if on else "", X1 - X - tw), 10, "semi" if on else "",
                       fill=WHITE if on else DIM, anchor="w")
                if tag:
                    p.text(X1, y + 16, tag, 8, fill=FAINT, anchor="e")
                self.hits.append((b, lambda k=kind, n=name: self.select(k, n), f"row:{kind}:{name}"))
            elif kind == "newlook":
                self.button(p, (X, y + 4, X1, y + 28), _("+ New look"), self.new_look, "newlook")
            elif kind == "newpreset":
                self.button(p, (X, y + 4, X1, y + 28), _("+ New filter"), lambda: self.toggle_adding("new"),
                            "newpreset", on=self.adding == "new")
            elif kind == "kind":
                self.button(p, (X + 16, y + 4, X1, y + 28), _(KIND_LABELS[name]), lambda k=name: self.new_preset(k),
                            f"kind:{name}")
            y += 32
        if len(rows) > room:
            p.text(X1, y1 - 10, self.fit(_("mouse wheel: more"), 8, "", X1 - X), 8, fill=FAINT, anchor="se")

    def toggle_adding(self, what: str):
        self.adding = "" if self.adding == what else what
        self.redraw_later()

    def layout_preview(self, p, x0, y0, x1, y1):
        p.glass((x0, y0, x1, y1), 20, tint=PANEL_TINT)
        X, X1 = x0 + 22, x1 - 22
        self.pills(p, X, y0 + 16, 140, [("HI3", "Hi3rd"), ("HSR", "Star Rail")], self.game,
                   lambda g: (setattr(self, "game", g), setattr(self, "pic_i", 0), self.redraw_later()), "game")
        pics = self.pictures()
        if not pics:
            p.text((x0 + x1) / 2, (y0 + y1) / 2, _("No pictures in this game's Library yet."), 10, fill=DIM,
                   anchor="center", width=X1 - X, lines=2)
            return
        name, path = pics[self.pic_i % len(pics)]
        self.icon_btn(p, X1 - 60, y0 + 29, "", lambda: self.pick_pic(-1), "pic-prev")
        self.icon_btn(p, X1 - 12, y0 + 29, "", lambda: self.pick_pic(1), "pic-next")
        room = X1 - 84 - X - 156
        count = f"{self.pic_i % len(pics) + 1} / {len(pics)}"
        label = f"{name}  ·  {count}"
        if p.tw(label, 9) > room and room - p.tw(f"  ·  {count}", 9) < 60:           # a name cut to a few letters says nothing: only the count
            label = count
        p.text(X + 156, y0 + 29, self.fit(label, 9, "", room), 9, fill=DIM, anchor="w")
        bx0, by0, bx1, by1 = X, y0 + 56, X1, y1 - 18
        bw, bh = p.K(bx1 - bx0), p.K(by1 - by0)
        if bw < 40 or bh < 40:
            return
        bg = checker(bw, bh, p.K(12))
        bg.putalpha(rr_mask((bw, bh), p.K(14)))
        p.composite(bg, p.K(bx0), p.K(by0))
        im = self.preview(path, bw - p.K(24), bh - p.K(24))
        if im is not None:
            p.composite(im, p.K(bx0) + (bw - im.width) // 2, p.K(by0) + (bh - im.height) // 2)

    def layout_editor(self, p, x0, y0, x1, y1):
        p.glass((x0, y0, x1, y1), 20, tint=PANEL_TINT)
        X, X1 = x0 + 22, x1 - 22
        what, name = self.sel
        table = self._looks() if what == "look" else self._presets()
        # a short window (panel under 360 px: under ~660 px high): smaller gaps, so Duplicate / Delete stay inside
        compact = y1 - y0 < 360
        gap = (lambda big, small: small if compact else big)
        if name not in table:
            hint = _("Pick a look or a filter on the left, or make a new one.")
            p.text(X, y0 + 24, hint, 10, fill=DIM, width=X1 - X, lines=3)
            if self.undone:                      # one-step Undo of the last Delete
                y = y0 + 24 + p.text_h(hint, 10, "", X1 - X, lines=3) + 12
                self.button(p, (X, y, X1, y + 28), _("Undo: bring back {name}").format(name=self.undone[1]),
                            self.undo_delete, "undo-del")
            return
        y = y0 + gap(18, 12) - self.rscroll
        head = (_("LOOK") if what == "look"
                else _(KIND_LABELS[table[name].get("kind")]).upper() if table[name].get("kind") in KIND_LABELS
                else _("FILTER"))
        p.text(X, y + 4, self.fit(head, 10, "semi", X1 - X), 10, "semi", fill=GOLD_HEX)
        y += gap(28, 24)
        self.entry(f"name:{what}:{name}", (X, y, X1, y + 28), name, self.rename)
        y += gap(40, 34)
        y = (self.look_editor if what == "look" else self.preset_editor)(p, X, y, X1, name)
        used = F.used_by(name)
        y += gap(8, 4)
        note = _("Used by {names}").format(names=", ".join(used)) if used else _("Not used by any template yet.")
        p.text(X, y, note, 9, fill=FAINT, width=X1 - X, lines=3)
        y += p.text_h(note, 9, "", X1 - X, lines=3) + gap(14, 8)
        if self.undone:                          # one-step Undo of the last Delete, beside the buttons (no extra row)
            third = (X1 - X - 16) / 3
            self.button(p, (X, y, X + third, y + 28), _("Duplicate"), self.duplicate, "dup")
            self.button(p, (X + third + 8, y, X + 2 * third + 8, y + 28), _("Delete"), self.delete, "del",
                        enabled=not used)
            self.button(p, (X1 - third, y, X1, y + 28), _("Undo"), self.undo_delete, "undo-del")
        else:
            half = (X1 - X - 8) / 2
            self.button(p, (X, y, X + half, y + 28), _("Duplicate"), self.duplicate, "dup")
            self.button(p, (X1 - half, y, X1, y + 28), _("Delete"), self.delete, "del", enabled=not used)
        bottom = y + 28 + self.rscroll
        if bottom > y1 - 10 and self.rscroll == 0:
            p.text(X1, y1 - 8, self.fit(_("mouse wheel: more"), 8, "", X1 - X), 8, fill=FAINT, anchor="se")
        self.rscroll = min(self.rscroll, max(0, bottom - (y1 - 20)))

    def look_editor(self, p, X, y, X1, name) -> float:
        pre = self._presets()
        for key, title, kinds in (("curves", _("COLOUR FILTERS (in order)"), F.COLOUR_KINDS),
                                  ("shadows", _("SHADOWS, GLOWS, OUTLINES (in order)"), ("shadow",))):
            p.text(X, y, self.fit(title, 9, "semi", X1 - X), 9, "semi", fill=DIM)
            y += 24
            lst = self.look_list(key)
            for i, n in enumerate(lst):
                missing = n not in pre
                p.text(X, y + 12, self.fit(n + ("  " + _("(missing)") if missing else ""), 10, "", X1 - X - 90), 10,
                       fill=FAINT if missing else WHITE, anchor="w")
                if not missing:
                    self.hits.append(((X, y, X1 - 90, y + 24), lambda n=n: self.select("preset", n), f"open:{key}:{i}"))
                self.icon_btn(p, X1 - 72, y + 12, "", lambda i=i, k=key: self.look_move(k, i, -1),
                              f"up:{key}:{i}", i > 0)
                self.icon_btn(p, X1 - 44, y + 12, "", lambda i=i, k=key: self.look_move(k, i, 1),
                              f"dn:{key}:{i}", i < len(lst) - 1)
                self.icon_btn(p, X1 - 14, y + 12, "", lambda i=i, k=key: self.look_remove(k, i), f"rm:{key}:{i}")
                y += 28
            if not lst:
                p.text(X, y + 10, _("none"), 9, fill=FAINT, anchor="w")
                y += 24
            self.button(p, (X, y + 2, X + 110, y + 26), _("+ Add"), lambda k=key: self.toggle_adding(k), f"add:{key}",
                        on=self.adding == key)
            y += 34
            if self.adding == key:
                for n, pr in pre.items():
                    if pr.get("kind") in kinds and n not in lst:
                        self.button(p, (X + 16, y, X1, y + 24), f"{n}   ·   {_(SHORT.get(pr.get('kind'), ''))}",
                                    lambda n=n, k=key: self.look_add(k, n), f"pick:{key}:{n}")
                        y += 28
                y += 6
            y += 8
        return y

    def preset_editor(self, p, X, y, X1, name) -> float:
        pr = self._presets()[name]
        kind = pr.get("kind")
        v = pr.setdefault("values", {})
        W = X1 - X
        if kind == "curves":
            chans = ", ".join(pr.get("channels", {})) or _("nothing")
            note = (_("A GIMP Curves preset (on {channels}). Change it in GIMP, then import it again: {command}")
                    .format(channels=chans, command=f'python -m Template_Generator.filters import-curve "{name}"'))
            p.text(X, y, note, 9, fill=DIM, width=W, lines=4)
            return y + p.text_h(note, 9, "", W, lines=4) + 8
        if kind == "shadow":
            style = pr.get("style") or F.shadow_style(v)
            y = self.pills(p, X, y, W, [(k, _(v)) for k, v in STYLE_NAMES.items()], style, self.set_style, "style") + 14
            fields = FIELDS[style]
            dflt = F.STYLE_DEFAULTS[style]
        else:
            fields = FIELDS.get(kind, [])
            dflt = F.DEFAULTS.get(kind, {})
        if "color" in v or kind in ("colorize", "inner_glow", "shadow"):
            y = self.colour(p, X, y, W, _("Colour"), f"col:{name}", v.get("color", "#ffffff"),
                            lambda c: self.set_value("color", c))
        if kind == "gradient_map":
            y = self.gradient(p, X, y, X1, name, v)
        for key, label, lo, hi, step in fields:
            y = self.slider(p, X, y, W, _(label), f"{name}:{key}", v.get(key, dflt.get(key, 0)), lo, hi, step,
                            lambda val, key=key: self.set_value(key, val), dflt.get(key))
        return y

    def gradient(self, p, X, y, X1, name, v) -> float:
        stops = v.setdefault("stops", copy.deepcopy(F.DEFAULTS["gradient_map"]["stops"]))
        bw, bh = p.K(X1 - X), p.K(16)
        xs = np.linspace(0, 1, max(2, bw))
        st = sorted(stops, key=lambda s: float(s[0]))
        cols = np.array([ImageColor.getrgb(hexof(s[1]))[:3] for s in st], np.float32)
        pos = [float(s[0]) for s in st]
        row = np.stack([np.interp(xs, pos, cols[:, i]) for i in range(3)], -1).astype(np.uint8)
        bar = Image.fromarray(np.repeat(row[None], bh, 0), "RGB").convert("RGBA")
        bar.putalpha(rr_mask((bw, bh), p.K(6)))
        p.composite(bar, p.K(X), p.K(y))
        y += 26

        def put(i, j, val):
            stops[i][j] = round(val, 3) if j == 0 else val
            self.write()

        def drop(i):
            if len(stops) > 2:
                stops.pop(i)
                self.write()
        for i, s in enumerate(stops):
            p.text(X, y + 13, _("Stop {n}").format(n=i + 1), 9, fill=DIM, anchor="w")
            sx = X + 60
            p.rect((sx, y + 3, sx + 20, y + 23), ImageColor.getrgb(hexof(s[1])) + (255,))
            self.entry(f"stop:{name}:{i}", (sx + 26, y, sx + 104, y + 26), hexof(s[1]),
                       lambda t, i=i: put(i, 1, t.strip()) if self._valid(t.strip()) else None)
            self.button(p, (sx + 110, y + 1, sx + 154, y + 25), _("Pick…"),
                        lambda i=i, c=s[1]: self.pick_colour(c, lambda col: put(i, 1, col)), f"stoppick:{i}")
            self.icon_btn(p, X1 - 10, y + 13, "", lambda i=i: drop(i), f"stoprm:{i}", len(stops) > 2)
            y += 30
            y = self.slider(p, X + 60, y, X1 - X - 60, _("at"), f"{name}:stop{i}", float(s[0]), 0, 1, 0.01,
                            lambda val, i=i: put(i, 0, val))
        self.button(p, (X, y, X + 110, y + 24), _("+ Add stop"),
                    lambda: (stops.append([1.0, "#ffffff"]), self.write()), "addstop")
        return y + 34
