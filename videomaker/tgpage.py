"""The Template Generator as a page of Honkai Studio (launcher look).

TemplatePage is mixed into a mode's frame (Video Maker's Card step, the Template Generator mode): a row of
template tabs, the template's whole form (laid out from profiles.py like the Template Generator's own window,
Superstring with its own form), the output and YouTube description settings, and Generate. The picture made
opens in CardViewer, a window centred over the app with a round yellow close button under it.

Everything is painted with the launcher's Paint (studio.look); text fields are Tk entries on the canvas.
The host frame gives: cv, k, hits, widgets, hover_key, calls, message, redraw(), redraw_later(), fit().
It may override tg_tabs() (which templates get a tab), tg_prefilled(stem) (a draft filled from the recordings)
and tg_rendered(draft, result).
"""
from __future__ import annotations

import colorsys
import json
import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog

from PIL import Image, ImageDraw, ImageTk

from studio.canvaspage import ScrollDrag, Slider, hue_track
from studio.i18n import _, N_, ngettext

from . import cardstep as cs
from . import gamedata as gd
from .slotform import SlotForm
from studio.look import (GOLD, GOLD_HEX, ICONS, UI, UI_SEMI, WHITE, DIM, FAINT, YELLOW, YELLOW_HI, YELLOW_INK, IC,
                          SS, rr_mask, rr_outline)

RANKS = ["SSS", "SS", "S3", "S2", "S1", "S", "A", "B"]
LW = 100                    # label column of a form row
ROW = 30                    # height of a field
HUE_W = 220                 # a hue slider (bar, value, preview)
RED = "#ff8a9a"
PANEL_TINT = (18, 14, 48, 125)          # the page's panel: darker than the launcher's, for small text
GREEN = "#7fe3b4"
_OFFERS = (N_("new"), N_("suggested"), N_("Left"), N_("Middle"), N_("Right"))          # gamedata.offer() words, translated where shown
SIZE_LABELS = {"Template size": N_("Template"), "1080p (1920×1080)": "1080p", "1440p (2560×1440)": "1440p",
               "4K (3840×2160)": "4K", "8K (7680×4320)": "8K"}

_hue_cache: dict = {}


def tr_lines(text) -> str:
    """An engine message (maybe several lines) in the interface language."""
    text = str(text)
    whole = cs.tr_engine(text)
    return whole if whole != text else "\n".join(cs.tr_engine(ln) for ln in text.split("\n"))


class _T(str):
    """A section title written in this file (translated where drawn); titles from templates stay as they are."""


def hue_picture(path: str, degrees: int, h: int) -> Image.Image | None:
    """A small picture (h pixels high) with its hue turned like GIMP's Hue slider (HSV here: close enough
    for a preview)."""
    key = (path, degrees, h)
    if key not in _hue_cache:
        try:
            im = Image.open(path).convert("RGBA")
        except OSError:
            return None
        im.thumbnail((h * 3, h), Image.LANCZOS)
        if degrees:
            a = im.getchannel("A")
            hh, ss, vv = im.convert("RGB").convert("HSV").split()
            shift = round(degrees / 360 * 256)
            hh = hh.point(lambda v: (v + shift) % 256)
            im = Image.merge("HSV", (hh, ss, vv)).convert("RGBA")
            im.putalpha(a)
        if len(_hue_cache) > 200:
            _hue_cache.clear()
        _hue_cache[key] = im
    return _hue_cache[key]


def swatch_color(sample: str) -> tuple | None:
    """Average colour of a text's letters (its sample picture), or None."""
    key = ("swatch", sample)
    if key not in _hue_cache:
        try:
            im = Image.open(sample).convert("RGBA")
            im.thumbnail((120, 40))
            px = [p for p in im.getdata() if p[3] > 32]
            _hue_cache[key] = tuple(sum(p[i] for p in px) // len(px) for i in range(3)) if px else None
        except OSError:
            _hue_cache[key] = None
    return _hue_cache[key]


def shifted(rgb: tuple, degrees: int) -> tuple:
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in rgb))
    return tuple(round(c * 255) for c in colorsys.hls_to_rgb((h + degrees / 360) % 1, l, s))


class TemplatePage(SlotForm):
    # ------------------------------------------------------------ state
    def tg_init(self):
        self.tg_stem = ""
        self.tg_drafts: dict[str, cs.Draft] = {}
        self.tg_scroll: dict[str, float] = {}
        self.tg_pick: dict | None = None
        self.tg_entries: dict[str, tuple[tk.Entry, callable]] = {}
        self.tg_filter: dict = {}               # (stem, field) -> filter text
        self.tg_reading = ""                    # stem whose layers GIMP is reading
        self.tg_failed: dict[str, str] = {}
        self.tg_rendering: cs.Draft | None = None
        self.tg_viewer: CardViewer | None = None
        self.tg_band = (-1e9, 1e9)
        self.tg_dry = False
        self._tg_check: tuple = (None, None)
        self._tg_desc: tuple = (None, "")
        self._tg_form_box = None
        self.sf_pick = None                     # the library picker of the slot columns (slotform)
        self.sf_classic: set = set()            # templates shown with their old form anyway

    # ------------------------------------------------------------ to override
    def tg_tabs(self) -> list[str]:
        try:
            return cs.templates()
        except Exception:
            return []

    def tg_prefilled(self, stem: str) -> cs.Draft | None:
        return None

    def tg_rendered(self, d: cs.Draft, res: dict):
        pass

    # ------------------------------------------------------------ drafts
    def tg_current(self) -> tuple[str, cs.Draft | None]:
        tabs = self.tg_tabs()
        if self.tg_stem not in tabs:
            self.tg_stem = tabs[0] if tabs else ""
        return self.tg_stem, (self.tg_draft(self.tg_stem) if self.tg_stem else None)

    def tg_draft(self, stem: str) -> cs.Draft | None:
        d = self.tg_prefilled(stem)
        if d is not None:
            return d
        d = self.tg_drafts.get(stem)
        if d is None and stem not in self.tg_failed and self.tg_reading != stem:
            try:
                d = self.tg_drafts[stem] = cs.load_draft(stem)
            except cs.NoLayers:
                self.tg_read_layers(stem)
            except Exception as e:
                self.tg_failed[stem] = f"{stem}: {e}"
        return d

    def tg_read_layers(self, stem: str):
        """Read the template's layers in GIMP (first use, or Re-read layers after editing the .xcf)."""
        if self.tg_reading:
            return
        self.tg_reading = stem
        self.tg_failed.pop(stem, None)

        def work():
            res = cs.read_layers(stem)
            self.calls.put(lambda: self.tg_layers_read(stem, res))
        threading.Thread(target=work, daemon=True).start()
        self.redraw_later()

    def tg_layers_read(self, stem: str, res: dict):
        self.tg_reading = ""
        if not res.get("ok"):
            self.tg_failed[stem] = _("Could not read the layers: {error}").format(
                error=tr_lines((res.get("error") or "?").strip()).splitlines()[-1])
        else:
            old = self.tg_drafts.pop(stem, None)
            if old is not None:
                try:
                    self.tg_drafts[stem] = cs.reload_draft(old)
                except Exception as e:
                    self.tg_failed[stem] = f"{stem}: {e}"
            self.tg_layers_done(stem)
            self.message = _("{title}: layers read.").format(title=cs.generator().profiles.profile_for(stem)['title'])
        self.redraw()

    def tg_layers_done(self, stem: str):
        """Hook: the layers of stem were read again (the host rebuilds its own pre-filled draft)."""

    def tg_changed(self, d: cs.Draft):
        self.message = ""
        self.redraw_later()

    def tg_set_tab(self, stem: str):
        tabs = self.tg_tabs()
        if stem in tabs and self.tg_stem in tabs and stem != self.tg_stem and hasattr(self, "slide"):
            self.slide(tabs.index(stem) - tabs.index(self.tg_stem))
        self.tg_commit()
        self.sf_pick = None
        self.tg_stem = stem
        self.tg_pick = None
        self.cv.focus_set()
        self.redraw()

    # ------------------------------------------------------------ check, notices
    def tg_check(self, d: cs.Draft) -> tuple[list, list, list]:
        key = (id(d), json.dumps(d.cfg, sort_keys=True, default=str))
        if self._tg_check[0] != key:
            try:
                res = cs.check(d)
            except Exception as e:
                res = ([_("Can't check: {error}").format(error=e)], [], [])
            res = (self.sf_missing(d) + list(res[0]), res[1], res[2])
            self._tg_check = (key, res)
        return self._tg_check[1]

    def tg_notice(self, d: cs.Draft | None) -> str:
        stem = self.tg_stem
        if self.tg_reading:
            return _("Reading the layers of {name} in GIMP… (once per template, about 20 s)").format(name=self.tg_reading)
        if stem in self.tg_failed:
            return "⚠ " + self.tg_failed[stem]
        if self.message:
            return self.message
        if d is None:
            return _("No template for this run.") if not stem else ""
        errs, _x, warns = self.tg_check(d)
        if errs or warns:
            return "⚠ " + "   ⚠ ".join(tr_lines(m) for m in (errs + warns)[:3])
        if d.filled:
            return _("Filled from the recordings:") + "  " + "   ·   ".join(
                f"{what}: {now}" for what, before, now in d.filled[:5])
        return _("✔ Everything is in place. Generate makes {name}.").format(name=cs.output_path(d).name)

    # ------------------------------------------------------------ generate, view
    def tg_overwrites(self, d) -> bool:
        """Would Generate replace a file already there (same name; numbered outputs never do)? Then Enter doesn't
        press it. Unknown (no draft, a name rule failing): treated as yes."""
        if d is None:
            return True
        try:
            return cs.output_path(d).exists()
        except Exception:
            return True

    def tg_generate(self):
        stem, d = self.tg_current()
        if d is None or self.tg_rendering is not None:
            return
        self.tg_commit()
        self.cv.focus_set()
        errs, _x, warns = self.tg_check(d)
        eng = cs.generator().eng
        if errs or any(eng.DUP_WARNING in w for w in warns):
            self.message = _("⚠ Fix the problems first:") + " " + "  ⚠ ".join(tr_lines(m) for m in (errs + warns)[:2])
            return self.redraw()
        self.tg_rendering = d
        self.message = _("Generating…") if cs.is_json(d.stem) else _("Generating in GIMP…")
        self.redraw()

        def progress(m):
            self.calls.put(lambda: (setattr(self, "message", tr_lines(m)), self.redraw_later()))

        def work():
            try:
                res = cs.render(d, progress)
            except Exception as e:
                res = {"ok": False, "error": str(e)}
            self.calls.put(lambda: self.tg_done(d, res))
        threading.Thread(target=work, daemon=True).start()

    def tg_done(self, d: cs.Draft, res: dict):
        self.tg_rendering = None
        if res.get("ok"):
            d.made = res.get("output", "")
            extra = [Path(x).name for x in (res.get("jpg"), res.get("txt")) if x]
            self.message = (_("Made {name}  +  {extra}.").format(name=Path(d.made).name, extra=", ".join(extra)) if extra
                            else _("Made {name}.").format(name=Path(d.made).name))
            if res.get("warning"):
                self.message = "⚠ " + tr_lines(res["warning"]).splitlines()[0]
            self.tg_rendered(d, res)
            self.tg_view(d.made)
        else:
            self.message = ("⚠ " if cs.is_json(d.stem) else "⚠ GIMP: ") + tr_lines((res.get("error") or _("unknown error")).strip()).splitlines()[-1][:300]
        self.redraw()

    def tg_view(self, path: str):
        if not path or not Path(path).exists():
            return
        if self.tg_viewer is not None:
            self.tg_viewer.close()
        self.tg_viewer = CardViewer(self, path)

    def tg_escape(self) -> bool:
        if self.tg_viewer is not None:
            self.tg_viewer.close()
            return True
        if self.tg_pick is not None:
            self.tg_close_pick()
            return True
        if self.sf_pick is not None:
            self.sf_close()
            return True
        return False

    def tg_wheel(self, e) -> bool:
        d = -e.delta / 120
        if self.sf_wheel(e):
            return True
        if self.tg_pick is not None:
            self.tg_pick["scroll"] = max(0, self.tg_pick["scroll"] + (1 if d > 0 else -1))
        elif self._tg_form_box and self._tg_form_box[1] <= e.y / self.k <= self._tg_form_box[3]:
            self.tg_scroll[self.tg_stem] = max(0.0, self.tg_scroll.get(self.tg_stem, 0.0) + d * 70)
        else:
            return False
        self.redraw_later()
        return True

    # ------------------------------------------------------------ entries
    def tg_entry(self, key, box, value, apply, live=False, justify="left"):
        if not self._vis(box[1], box[3]):
            return
        got = self.tg_entries.get(key)
        if got is None:
            box_ = tk.Frame(self.cv, bg="#231d4e", highlightthickness=1, highlightbackground="#4b4385",
                            highlightcolor=GOLD_HEX)
            e = tk.Entry(box_, bg="#231d4e", fg=WHITE, insertbackground=WHITE, relief="flat", bd=0,
                         font=(UI, 10), justify=justify, highlightthickness=0,
                         selectbackground="#5a4ea0", selectforeground=WHITE)
            e.pack(fill="both", expand=True, padx=round(6 * self.k) if justify == "left" else 1)
            e.frame = box_
            e.bind("<FocusIn>", lambda ev, b=box_: b.configure(highlightbackground=GOLD_HEX))
            e.bind("<FocusOut>", lambda ev, b=box_: b.configure(highlightbackground="#4b4385"), add="+")
            e.bind("<Return>", lambda ev, k=key: (self.tg_commit_one(k), self.cv.focus_set()))
            e.bind("<FocusOut>", lambda ev, k=key: self.tg_commit_one(k), add="+")
            e.bind("<Escape>", lambda ev: self.cv.focus_set())
            if live:
                e.bind("<KeyRelease>", lambda ev, k=key: self.tg_commit_one(k), add="+")
            e.insert(0, value)
            e._shown = value
            got = (e, apply)
        e = got[0]
        self.tg_entries[key] = (e, apply)
        try:
            focused = self.focus_get() is e
        except (tk.TclError, KeyError):
            focused = False
        if not focused and e._shown != value:
            e.delete(0, "end")
            e.insert(0, value)
            e._shown = value
        self.widgets.append((e.frame, box))

    def tg_commit_one(self, key):
        got = self.tg_entries.get(key)
        if not got:
            return
        e, apply = got
        try:
            text = e.get()
        except tk.TclError:
            return
        if text == e._shown:
            return
        e._shown = text
        try:
            apply(text)
        except (ValueError, TypeError, KeyError, IndexError):
            pass
        self.redraw_later()

    def tg_commit(self):
        try:
            f = self.focus_get()
        except (tk.TclError, KeyError):
            return
        for k, (e, _fn) in list(self.tg_entries.items()):
            if e is f:
                self.tg_commit_one(k)

    # ------------------------------------------------------------ painting helpers
    def _vis(self, y0, y1) -> bool:
        return not self.tg_dry and y0 >= self.tg_band[0] - 1 and y1 <= self.tg_band[1] + 1

    def _hit(self, box, fn, key):
        """A hot spot cut to the scrolled band: a box half under the band's edge (drawn clipped) stays
        clickable on its visible part."""
        if self.tg_dry:
            return
        x0, y0, x1, y1 = box
        y0, y1 = max(y0, self.tg_band[0]), min(y1, self.tg_band[1])
        if y1 - y0 >= 8:
            self.hits.append(((x0, y0, x1, y1), fn, key))

    def _t(self, p, x, y, s, size=10, weight="", fill=WHITE, anchor="nw", width=0, lines=0):
        hgt = size * 1.9
        y0 = y if "n" in anchor else y - hgt if "s" in anchor else y - hgt / 2
        if self._vis(y0, y0 + hgt):
            p.text(x, y, s, size, weight, fill, anchor, width, lines)

    def _rr(self, p, box, r, color, clip=True):
        if self.tg_dry:
            return
        x0, y0, x1, y1 = box
        if clip:
            y0, y1 = max(y0, self.tg_band[0]), min(y1, self.tg_band[1])
        bx0, by0, bx1, by1 = p.B((x0, y0, x1, y1))
        if bx1 - bx0 < 2 or by1 - by0 < 2:
            return
        m = rr_mask((bx1 - bx0, by1 - by0), min(p.K(r), (by1 - by0) // 2, (bx1 - bx0) // 2))
        layer = Image.new("RGBA", (bx1 - bx0, by1 - by0), color)
        layer.putalpha(Image.eval(m, lambda v: v * color[3] // 255))
        p.composite(layer, bx0, by0)

    def _choice(self, p, box, value, fn, key, enabled=True):
        if not self._vis(box[1], box[3]):
            return
        hot = self.hover_key == key and enabled
        self._rr(p, box, 8, (255, 255, 255, 46 if hot else 22))
        p.outline(box, 8, (255, 255, 255, 70 if hot else 34), 1)
        x0, y0, x1, y1 = box
        none = value in ("", cs.generator().eng.NONE)
        p.text(x0 + 10, (y0 + y1) / 2, self.fit(value or _("(none)"), 10, "", x1 - x0 - 34), 10,
               fill=FAINT if none or not enabled else WHITE, anchor="w")
        p.icon(x1 - 14, (y0 + y1) / 2, "down", 8, DIM if enabled else FAINT)
        if enabled:
            self.hits.append((box, fn, key))

    def _pills(self, p, x, y, w, options, current, fn, key, h=28, size=9, first=1.0):
        """Options [(value, label)] side by side (the first one `first` times as wide); returns the y under them."""
        if not options:
            return y
        gap = 5
        bw = (w - gap * (len(options) - 1)) / (len(options) - 1 + first)
        bx = x
        for i, (val, lab) in enumerate(options):
            ww = bw * (first if i == 0 else 1)
            b = (bx, y, bx + ww, y + h)
            bx += ww + gap
            if not self._vis(b[1], b[3]):
                continue
            on = str(val) == str(current)
            hot = self.hover_key == f"{key}:{val}"
            soft = on and lab == "—"                 # "hidden" chosen: not a highlight
            p.pill(b, (255, 255, 255, 92) if soft else (255, 255, 255, 235) if on
                   else (255, 255, 255, 58 if hot else 26), False)
            p.text((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, self.fit(lab, size, "semi", ww - 6), size, "semi",
                   fill="#1c1838" if on and not soft else WHITE, anchor="center")
            self.hits.append((b, lambda v=val: fn(v), f"{key}:{val}"))
        return y + h

    def _small_pill(self, p, box, label, fn, key, icon=None):
        if not self._vis(box[1], box[3]):
            return
        hot = self.hover_key == key
        p.pill(box, (255, 255, 255, 60 if hot else 28), False)
        cx = (box[0] + box[2]) / 2
        if icon:
            p.icon(box[0] + 16, (box[1] + box[3]) / 2, icon, 9)
            cx += 8
        p.text(cx, (box[1] + box[3]) / 2, label, 9, "semi", anchor="center")
        self.hits.append((box, fn, key))

    def _chip(self, p, box, label, fn, key):
        """A gold-rimmed suggestion next to a value ("new 4.8 · Use"): click = take it."""
        if not self._vis(box[1], box[3]):
            return
        hot = self.hover_key == key
        p.pill(box, (246, 215, 122, 70 if hot else 34), False)
        p.outline(box, (box[3] - box[1]) / 2, GOLD + (170,), 1)
        p.text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, label, 8, "semi", fill=GOLD_HEX, anchor="center")
        self.hits.append((box, fn, key))

    def _suggestions(self, game: str) -> dict:
        """The game's suggested values now (videomaker/gamedata.py), worked out at most once a minute."""
        import time
        got = getattr(self, "_sug", {}).get(game)
        if got is None or time.time() - got[0] > 60:
            try:
                got = (time.time(), gd.suggest(game))
            except Exception:
                got = (time.time(), {})
            self.__dict__.setdefault("_sug", {})[game] = got
        return got[1]

    def _check(self, p, box, label, on, fn, key, size=9):
        if not self._vis(box[1], box[3]):
            return
        x0, y0, x1, y1 = box
        cy = (y0 + y1) / 2
        hot = self.hover_key == key
        sq = (x0, cy - 8, x0 + 16, cy + 8)
        if on:
            self._rr(p, sq, 4, YELLOW + (255,))
            p.icon(x0 + 8, cy, "check", 8, YELLOW_INK)
        else:
            self._rr(p, sq, 4, (255, 255, 255, 40 if hot else 14))
            p.outline(sq, 4, (255, 255, 255, 120 if hot else 80), 1)
        p.text(x0 + 24, cy, self.fit(label, size, "", x1 - x0 - 26), size, fill=WHITE if on else DIM, anchor="w")
        self.hits.append((box, fn, key))

    def _hue(self, p, x, y, w, value, apply, key, thumb=None, color=None, enabled=True, h=ROW, bare=False):
        """A hue slider: drag along the colour bar (the colours the text or picture would take), the value
        and the preview follow live, the change is applied when the mouse is let go. Double-click: back to 0.
        w wide (168 or more), h high. bare: no value, only the bar and the picture (h - 4 high)."""
        if not self._vis(y, y + h):
            return
        cy = y + h / 2
        if not enabled:
            p.text(x, cy, _("no colour to shift"), 9, fill=FAINT, anchor="w")
            return
        tx0, tx1 = x + 2, x + w - 84                 # the bar, then the value, then the preview
        vx, px = x + w - 44, x + w - 36
        if bare and thumb:
            im = hue_picture(thumb, 0, p.K(h - 4))
            pw = im.width / self.k if im is not None else 0
            px = x + w - pw
            tx1 = px - 16
        base = color
        if base is None and thumb:
            im = hue_picture(thumb, 0, 16)
            if im is not None:
                px_ = [c for c in im.getdata() if c[3] > 32]
                base = tuple(sum(c[i] for c in px_) // len(px_) for i in range(3)) if px_ else None
        bw, bh = p.K(tx1 - tx0), p.K(8)
        tkey = ("track", bw, bh, base)
        if tkey not in _hue_cache:
            _hue_cache[tkey] = hue_track(bw, bh, base)
        p.composite(_hue_cache[tkey], p.K(tx0), p.K(cy - 4))
        k = self.k
        vtag, ptag = f"hueval:{key}", f"huepv:{key}"
        pics = self.__dict__.setdefault("_hue_photos", {})

        def show(v, cv):
            """The value and the preview, as canvas items (so a drag can change them without a repaint)."""
            cv.delete(vtag, ptag)
            if not bare:
                cv.create_text(vx * k, cy * k, text=f"{int(v):+d}" if v else "0", font=(UI, 9), fill=WHITE,
                               anchor="e", tags=("t", vtag))
            if thumb:
                im = hue_picture(thumb, int(v), p.K(h - 4))
                if im is not None:
                    pics[key] = ImageTk.PhotoImage(im)
                    cv.create_image(px * k, (y + 2) * k, image=pics[key], anchor="nw", tags=("t", ptag))
            elif color:
                c = "#%02x%02x%02x" % shifted(color, int(v))
                cv.create_rectangle(px * k, (y + 7) * k, (px + 34) * k, (y + ROW - 7) * k, fill=c,
                                    outline="#8f88b8", tags=("t", ptag))

        sl = Slider(key, (tx0, y, tx1, y + h), int(value), -180, 180,
                    apply=lambda v: apply(int(v)), live=lambda v: show(v, self.cv), reset=0)
        p.ops.append(lambda cv: show(sl.value, cv))
        sl.draw(self, p)
        self.drags.append(((tx0 - 6, y, tx1 + 6, y + h), sl))

    # ------------------------------------------------------------ picker (a long list, with search)
    def tg_open_pick(self, title, options, current, apply, free=False):
        self.tg_commit()
        self.tg_pick = {"title": title, "options": list(options), "current": current, "apply": apply,
                        "q": "", "scroll": 0, "free": free}
        got = self.tg_entries.get("tg-pick-q")
        if got:
            got[0].delete(0, "end")
            got[0]._shown = ""
        self.redraw()
        got = self.tg_entries.get("tg-pick-q")
        if got:
            got[0].focus_set()

    def tg_close_pick(self):
        self.tg_pick = None
        self.cv.focus_set()
        self.redraw_later()

    def tg_pick_items(self) -> list[str]:
        pk = self.tg_pick
        q = pk["q"].strip().lower()
        items = [o for o in pk["options"] if not q or q in o.lower()]
        if pk["free"] and q and pk["q"].strip() not in pk["options"]:
            items.insert(0, pk["q"].strip())
        return items

    def tg_choose(self, v):
        apply = self.tg_pick["apply"]
        self.tg_pick = None
        apply(v)
        self.cv.focus_set()

    def _picker(self, p, box):
        pk = self.tg_pick
        x0, y0, x1, y1 = box
        self.tg_band = (-1e9, 1e9)
        self.hits.append((box, lambda: None, None))
        p.glass(box, 16, tint=(22, 16, 58, 225))
        X, Y = x0 + 24, y0 + 18
        p.text(X, Y, pk["title"], 13, "semi")
        p.rect((X + 1, Y + 30, X + 19, Y + 33), YELLOW + (255,))
        cx = x1 - 34
        hot = self.hover_key == "tg-pick-close"
        p.circle(cx, Y + 14, 32, (255, 255, 255, 60 if hot else 30))
        p.icon(cx, Y + 14, "close", 9)
        self.hits.append(((cx - 16, Y - 2, cx + 16, Y + 30), self.tg_close_pick, "tg-pick-close"))

        def search(t):
            pk["q"] = t
            pk["scroll"] = 0
        sx = X + 240
        p.icon(sx - 14, Y + 15, "", 10, FAINT)
        self.tg_entry("tg-pick-q", (sx, Y + 2, cx - 30, Y + 28), pk["q"], search, live=True)
        e = self.tg_entries["tg-pick-q"][0]
        if not getattr(e, "_pick", False):
            e.bind("<Return>", lambda ev: self.tg_pick and self.tg_pick_items()
                   and self.tg_choose(self.tg_pick_items()[0]), add="+")
            e.bind("<Escape>", lambda ev: self.tg_close_pick(), add="+")
            e._pick = True
        items = self.tg_pick_items()
        tw, th, gap = 214, 34, 8
        gx0, gy0 = X, Y + 52
        cols = max(1, int((x1 - 24 - gx0 + gap) // (tw + gap)))
        tw = (x1 - 24 - gx0 - gap * (cols - 1)) / cols
        rows_vis = max(1, int((y1 - 30 - gy0 + gap) // (th + gap)))
        rows = (len(items) + cols - 1) // cols
        pk["scroll"] = max(0, min(pk["scroll"], rows - rows_vis))
        if not items:
            p.text((x0 + x1) / 2, (gy0 + y1) / 2, _("Nothing matches."), 11, fill=DIM, anchor="center")
        free_new = pk["free"] and pk["q"].strip() and pk["q"].strip() not in pk["options"]
        for idx in range(pk["scroll"] * cols, min(len(items), (pk["scroll"] + rows_vis) * cols)):
            v = items[idx]
            r, c = divmod(idx - pk["scroll"] * cols, cols)
            tx, ty = gx0 + c * (tw + gap), gy0 + r * (th + gap)
            hk = f"tg-pk:{idx}"
            hot = self.hover_key == hk
            cur = v == pk["current"]
            self._rr(p, (tx, ty, tx + tw, ty + th), 10, (255, 255, 255, 50 if hot else 18), clip=False)
            if cur or hot:
                p.outline((tx, ty, tx + tw, ty + th), 10, GOLD + ((255,) if cur else (160,)), 2 if cur else 1)
            label = _("Use “{value}”").format(value=v) if free_new and idx == 0 else v
            p.text(tx + 12, ty + th / 2, self.fit(label, 9, "semi" if cur else "", tw - 20), 9,
                   "semi" if cur else "", fill=GOLD_HEX if cur else WHITE, anchor="w")
            self.hits.append(((tx, ty, tx + tw, ty + th), lambda v=v: self.tg_choose(v), hk))
        if rows > rows_vis:
            p.text(x1 - 26, y1 - 16, _("rows {first}-{last} of {total}  ·  scroll for more").format(
                first=pk['scroll'] + 1, last=min(rows, pk['scroll'] + rows_vis), total=rows), 8, fill=FAINT, anchor="e")

    # ------------------------------------------------------------ the panel
    def tg_panel(self, p, box, tabs_label=None):
        """Tabs, then the open template's form (or the picker) in box (96-dpi units)."""
        x0, y0, x1, y1 = box
        self.tg_band = (-1e9, 1e9)
        stem, d = self.tg_current()
        tabs = self.tg_tabs()
        g = None
        try:
            g = cs.generator()
        except Exception as e:
            p.text((x0 + x1) / 2, (y0 + y1) / 2, _("Template Generator not found: {error}").format(error=e), 12, fill=DIM, anchor="center")
            return
        # tabs: wrap onto more rows when they don't fit (the first row leaves room for "View picture")
        last = cs.last_output(d) if d is not None else None
        tx, ty = x0 + 20, y0 + 16
        right = x1 - 20 - (148 + 10 if last else 0)
        for s in tabs:
            title = g.profiles.profile_for(s).get("title", s)
            tw = 34 + p.tw(title, 10, "semi")
            if tx > x0 + 20 and tx + tw > right:
                tx, ty = x0 + 20, ty + 38
                right = x1 - 20
            b = (tx, ty, tx + tw, ty + 32)
            on = s == stem
            hot = self.hover_key == f"tg-tab:{s}"
            p.pill(b, (255, 255, 255, 235) if on else (255, 255, 255, 58 if hot else 24), False)
            p.text((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, title, 10, "semi", fill="#1c1838" if on else WHITE,
                   anchor="center")
            self.hits.append((b, lambda s=s: self.tg_set_tab(s), f"tg-tab:{s}"))
            tx += tw + 8
        if tabs_label and p.tw(tabs_label, 9) + 16 <= right - tx:
            p.text(tx + 8, ty + 16, tabs_label, 9, fill=FAINT, anchor="w")
        if last:                                # view the picture of this template, right of the first row
            b = (x1 - 20 - 148, y0 + 16, x1 - 20, y0 + 48)
            self._small_pill(p, b, _("View picture"), lambda: self.tg_view(cs.last_output(d)), "tg-view", "watch")
        ex = ty - (y0 + 16)                     # height the extra tab rows take
        fb = (x0 + 18, y0 + 62 + ex, x1 - 14, y1 - 12)
        self._tg_form_box = fb
        if self.tg_pick is not None:
            return self._picker(p, (x0 + 10, y0 + 58 + ex, x1 - 10, y1 - 8))
        if d is None:
            msg = (_("Reading the layers of {name} in GIMP…").format(name=stem) if self.tg_reading == stem
                   else self.tg_failed.get(stem) or (_("No template here.") if not stem else "…"))
            p.text((x0 + x1) / 2, (y0 + y1) / 2, msg, 12, "semi", fill=DIM, anchor="center", width=x1 - x0 - 80)
            if stem in self.tg_failed and cs.gimp_found():      # without GIMP, reading again can't help
                b = ((x0 + x1) / 2 - 80, (y0 + y1) / 2 + 30, (x0 + x1) / 2 + 80, (y0 + y1) / 2 + 60)
                self._small_pill(p, b, _("Read the layers again"), lambda: self.tg_read_layers(stem), "tg-reread")
            return
        spec = self.sf_active(d)
        if spec and self.sf_pick is not None and self.sf_pick["stem"] == d.stem:
            return self.sf_picker(p, (x0 + 10, y0 + 58 + ex, x1 - 10, y1 - 8), d, spec)
        self._form(p, fb, d)

    def _form(self, p, box, d):
        x0, y0, x1, y1 = box
        secs = self._sections(d)
        spec = self.sf_active(d)                # slot columns from the library: at the top, scrolling with the rest
        gap = 14
        view = y1 - y0
        # "output_side" (mode.json): Output is a panel down the right, the whole height, never scrolled
        side = None
        if spec and spec.get("output_side") and x1 - x0 >= 1000:
            out = next((s for s in secs if s[0] == "Output"), None)
            sw = 470
            if out is not None and self._dry_h(p, sw, d, out) <= view:
                side = (out, x1 - sw, sw)
                secs = [s for s in secs if s is not out]
                x1 -= sw + gap
        top = self.sf_draw(p, x0, 0, x1 - 12, d, spec, dry=True) if spec else 0.0
        W = x1 - x0 - 12
        place = []                              # (x, y, width, height) of each section, from the form's top
        if side:
            # rows: sections side by side while they fit; one-line text sections ("one_field") may be narrow
            one = set(spec.get("one_field", []))
            fids = {sec["title"]: [f for f, _lab in sec["rows"]] for sec in (d.model.sections if d.model else [])}
            min_w = lambda s: 280 if fids.get(s[0]) and all(f in one for f in fids[s[0]]) else 470
            rows, row = [], []
            for s in secs:
                if row and sum(map(min_w, row + [s])) + gap * len(row) > W:
                    rows.append(row)
                    row = []
                row.append(s)
            if row:
                rows.append(row)
            ry = 0.0
            for row in rows:
                w = (W - gap * (len(row) - 1)) / len(row)
                rh = max(self._dry_h(p, w, d, s) for s in row)
                place += [(i * (w + gap), ry, w, rh) for i in range(len(row))]
                ry += rh + gap
            content = top + ry - gap
        else:
            ncol = max(1, min(3, int((W + gap) // (470 + gap))))
            cw = (W - gap * (ncol - 1)) / ncol
            cols = [0.0] * ncol
            for s in secs:
                hgt = self._dry_h(p, cw, d, s)
                c = cols.index(min(cols))
                place.append((c * (cw + gap), cols[c], cw, hgt))
                cols[c] += hgt + gap
            content = top + max(cols) - gap
        scroll = max(0.0, min(self.tg_scroll.get(d.stem, 0.0), content - view))
        self.tg_scroll[d.stem] = scroll
        self.tg_band = (y0, y1)
        if spec:
            self.sf_draw(p, x0, y0 - scroll, x1 - 12, d, spec)
        for s, (sx, yy, w, hgt) in zip(secs, place):
            self._section(p, x0 + sx, y0 + top + yy - scroll, w, d, s, hgt)
        if side:
            out, sx, sw = side
            self._section(p, sx, y0, sw, d, out, view)
        self.tg_band = (-1e9, 1e9)
        if content > view:
            frac = view / content
            sy = y0 + view * (scroll / content)
            self._rr(p, (x1 - 6, sy, x1 - 2, sy + view * frac), 2, (255, 255, 255, 80), clip=False)
            ScrollDrag((x1 - 6, y0, x1 - 2, y1), (sy, sy + view * frac), content - view,
                       lambda v, s=d.stem: self.tg_scroll.__setitem__(s, v)).add(self)

    def _dry_h(self, p, w, d, sec) -> float:
        """The height a section takes at width w (measured, nothing drawn)."""
        self.tg_dry = True
        try:
            return self._section(p, 0, 0, w, d, sec)
        finally:
            self.tg_dry = False

    def _section(self, p, x, y, w, d, sec, hgt=None):
        title, adv, fn = sec                  # every section is shown open (the page scrolls; no show/hide)
        pad = 16
        if hgt is not None:
            self._rr(p, (x, y, x + w, y + hgt), 14, (255, 255, 255, 13))
        hy = y + pad - 4
        self._t(p, x + pad, hy, _(title) if isinstance(title, _T) else title, 11, "semi")
        if self._vis(hy + 25, hy + 28):
            p.rect((x + pad + 1, hy + 25, x + pad + 19, hy + 28), YELLOW + (255,))
        end = fn(p, x + pad, hy + 38, w - 2 * pad)
        return end + pad - y

    # ------------------------------------------------------------ the form, section by section
    def _sections(self, d) -> list:
        if d.model is None:
            spec = self.sf_active(d)
            secs = [s for s in self._abyss_sections(d) if not spec or s[0] not in spec.get("replaces", [])]
        else:
            spec = self.sf_active(d)
            secs = [(sec["title"], sec.get("advanced", False),
                     lambda p, x, y, w, sec=sec: self._sec_profile(p, x, y, w, d, sec)) for sec in d.model.sections
                    if not spec or sec["title"] not in spec.get("replaces", [])]
        free = self._free_values(d)
        if free:
            # {version} / {week} / {king}… of the description: always open, at the top (easy to find each week)
            names = [k.capitalize() for k, _v in free]
            title = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " & " + names[-1]
            secs.insert(0, (title, False, lambda p, x, y, w: self._sec_values(p, x, y, w, d)))
        if d.profile.get("description"):
            secs.append((_T(N_("YouTube description")), True, lambda p, x, y, w: self._sec_description(p, x, y, w, d)))
        secs.append((_T(N_("Output")), False, lambda p, x, y, w: self._sec_output(p, x, y, w, d)))
        return secs

    def _label(self, p, x, y, text, w=LW):
        self._t(p, x, y + ROW / 2, self.fit(text, 10, "", w - 8), 10, fill=DIM, anchor="w")

    def _sec_profile(self, p, x, y, w, d, sec):
        m = d.model
        slots = sec.get("slots", [""])
        labels = sec.get("slot_labels", {})
        if len(slots) > 1:
            gap = 8
            lw = 92
            cw = (w - lw - gap * (len(slots) - 1)) / len(slots)
            for i, s in enumerate(slots):
                self._t(p, x + lw + i * (cw + gap) + cw / 2, y, self.fit(labels.get(s, s), 9, "semi", cw), 9, "semi",
                        fill=GOLD_HEX, anchor="n")
            y += 26
            for fid, label in sec["rows"]:
                self._label(p, x, y, label, lw)
                ends = [self._field(p, x + lw + i * (cw + gap), y, cw, d, fid, s, True) for i, s in enumerate(slots)]
                y = max(ends) + 8
            return y
        for fid, label in sec["rows"]:
            kind = m.fields[fid]["kind"]
            if kind in ("toggles", "texts", "place", "hue_layers"):
                if label:
                    self._t(p, x, y, label, 10, fill=DIM)
                    y += 24
                y = self._field(p, x, y, w, d, fid, "", False) + 8
            else:
                self._label(p, x, y, label or sec["title"])
                y = self._field(p, x + LW, y, w - LW, d, fid, "", False) + 8
        return y

    def _field(self, p, x, y, w, d, fid, slot, narrow) -> float:
        eng = cs.generator().eng
        NONE = eng.NONE
        m, cfg = d.model, d.cfg
        f = m.fields[fid]
        kind = f["kind"]
        key = f"{d.stem}|{fid}|{slot}"
        title = (f.get("group") or fid).replace("_", " ").strip().title()

        def changed():
            self.tg_changed(d)

        if kind in ("pick", "variant", "one_of"):
            if kind == "pick":
                opts = [NONE] + sorted(f["options"], key=str.lower)
                cur = cfg.setdefault(fid, {}).get(slot, NONE)
            elif kind == "variant":
                opts = [NONE] + m.variant_options(fid, slot)
                cur = cfg.setdefault(fid, {}).get(slot, NONE)
            else:
                opts = [NONE] + f["options"]
                cur = cfg.get(fid, NONE)

            def apply(v):
                if kind == "one_of":
                    cfg[fid] = v or NONE
                else:
                    cfg.setdefault(fid, {})[slot] = v or NONE
                changed()
            short = all(len(o) <= 10 for o in opts)
            if not narrow and len(opts) <= 7 and short and w >= 64 * len(opts):
                return self._pills(p, x, y + 1, w, [(o, "—" if o == NONE else o) for o in opts], cur, apply, key)
            self._choice(p, (x, y, x + w, y + ROW), cur, lambda: self.tg_open_pick(title, opts, cur, apply), key)
            return y + ROW
        if kind == "text":
            layers = f["layers"].get(slot)
            if not layers:
                self._t(p, x + w / 2, y + ROW / 2, "—", 10, fill=FAINT, anchor="center")
                return y + ROW
            v = cfg.setdefault(fid, {}).setdefault(slot, {"show": True, "text": ""})

            def apply(t):
                v["text"] = t.replace(" / ", "\n")
                v["show"] = True
                changed()
            hue = self._hue_info(d, f, layers[0])
            hw = HUE_W if w >= 2 * HUE_W else 168
            ew = w - hw - 8 if hue and not narrow else w
            self.tg_entry(key, (x, y, x + ew, y + ROW), v.get("text", "").replace("\n", " / "), apply)
            if not hue:
                return y + ROW
            hx, hy = (x + w - hw, y) if not narrow else (x, y + ROW + 6)
            self._hue(p, hx, hy, hw if not narrow else w, v.get("hue", 0) or 0, lambda n: (v.__setitem__("hue", n), changed()),
                      key + "|hue", color=hue[1], enabled=hue[0])
            return hy + ROW
        if kind == "fit_text":
            if slot not in f["layers"]:
                self._t(p, x + w / 2, y + ROW / 2, "—", 10, fill=FAINT, anchor="center")
                return y + ROW
            v = cfg.setdefault(fid, {}).setdefault(slot, {"text": "", "size": "Auto"})
            self.tg_entry(key, (x, y, x + w, y + ROW), v.get("text", ""),
                          lambda t: (v.__setitem__("text", t), changed()))
            sizes = [("Auto", _("Auto") if narrow else _("Auto size"))] + [(str(s), str(s)) for s in f["sizes"]]
            return self._pills(p, x, y + ROW + 6, w, sizes, str(v.get("size", "Auto")),
                               lambda s: (v.__setitem__("size", s), changed()), key + "|size", h=22, size=8, first=1.8 if narrow else 1.0)
        if kind == "toggles":
            cur = cfg.setdefault(fid, [])
            return self._toggles(p, x, y, w, d, fid, f["options"], cur)
        if kind == "place":
            return self._place(p, x, y, w, d, fid, f)
        if kind == "hue_layers":
            return self._hue_layers(p, x, y, w, d, cfg.setdefault(fid, {}), f["groups"])
        if kind == "texts":
            vals = cfg.setdefault(fid, {})
            spec = self.sf_active(d)
            if spec and fid in spec.get("one_field", []) and f["options"]:
                # one line, no tick box or layer name: the text of the layer in use (the first one shown,
                # else the first); the others keep what they have
                n = next((o for o in f["options"] if vals.get(o, {}).get("show")), f["options"][0])
                v = vals.setdefault(n, {"show": False, "text": d.cat.text(n)})
                k = f"{d.stem}|{fid}|{n}"
                hue = self._hue_info(d, f, n)
                hw = HUE_W if w >= 2 * HUE_W else 168
                below = hue and w - hw - 8 < 200            # narrow: the colour slider goes under the text
                ew = w if below or not hue else w - hw - 8
                self.tg_entry(k, (x, y, x + ew, y + ROW), v.get("text", "").replace("\n", " / "),
                              lambda t, v=v: (v.update(text=t.replace(" / ", "\n"), show=True), changed()))
                if hue:
                    hx, hy, hw = (x, y + ROW + 6, w) if below else (x + w - hw, y, hw)
                    self._hue(p, hx, hy, hw, v.get("hue", 0) or 0,
                              lambda nv, v=v: (v.__setitem__("hue", nv), changed()), k + "|hue", color=hue[1],
                              enabled=hue[0])
                    return hy + ROW
                return y + ROW
            if spec and fid in spec.get("shown_only", []):
                # "shown_only" (mode.json): only the texts shown on the card, as plain fields (no tick box, no name)
                for n in [o for o in f["options"] if vals.get(o, {}).get("show")]:
                    v = vals[n]
                    k = f"{d.stem}|{fid}|{n}"
                    hue = self._hue_info(d, f, n)
                    hw = HUE_W if w >= 2 * HUE_W else 168
                    self.tg_entry(k, (x, y, x + w - (hw + 8 if hue else 0), y + ROW),
                                  v.get("text", "").replace("\n", " / "),
                                  lambda t, v=v: (v.__setitem__("text", t.replace(" / ", "\n")), changed()))
                    if hue:
                        self._hue(p, x + w - hw, y, hw, v.get("hue", 0) or 0,
                                  lambda nv, v=v: (v.__setitem__("hue", nv), changed()), k + "|hue", color=hue[1],
                                  enabled=hue[0])
                    y += ROW + 6
                return y
            for n in f["options"]:
                v = vals.setdefault(n, {"show": False, "text": d.cat.text(n)})
                k = f"{d.stem}|{fid}|{n}"
                self._check(p, (x, y, x + 150, y + ROW), n, v.get("show"),
                            lambda v=v: (v.__setitem__("show", not v.get("show")), changed()), k + "|show")
                hue = self._hue_info(d, f, n)
                hw = HUE_W if w - 156 >= 2 * HUE_W else 168
                ew = x + w - (hw + 8 if hue else 0)
                self.tg_entry(k, (x + 156, y, ew, y + ROW), v.get("text", "").replace("\n", " / "),
                              lambda t, v=v: (v.__setitem__("text", t.replace(" / ", "\n")), changed()))
                if hue:
                    self._hue(p, x + w - hw, y, hw, v.get("hue", 0) or 0,
                              lambda nv, v=v: (v.__setitem__("hue", nv), changed()), k + "|hue", color=hue[1],
                              enabled=hue[0])
                y += ROW + 6
            return y
        self._t(p, x, y + ROW / 2, f"({kind})", 9, fill=FAINT, anchor="w")
        return y + ROW

    def _hue_info(self, d, f, layer):
        """None (no Hue control), else (enabled, colour of the letters)."""
        if not f.get("hue"):
            return None
        eng = cs.generator().eng
        name = d.cat.data.get("samples", {}).get(layer)
        sample = os.path.join(eng.samples_dir(eng.template_path(d.stem)), name) if name else None
        color = swatch_color(sample) if sample and os.path.isfile(sample) else None
        return (d.model.hue_target(layer) is not None, color)

    def _filter_bar(self, p, x, y, w, d, fid, button, fn):
        fk = (d.stem, fid)
        if self._vis(y, y + 28):
            p.icon(x + 12, y + 14, "", 9, FAINT)
        self.tg_entry(f"{d.stem}|{fid}|filter", (x + 28, y, x + w - 118, y + 28), self.tg_filter.get(fk, ""),
                      lambda t: self.tg_filter.__setitem__(fk, t), live=True)
        self._small_pill(p, (x + w - 108, y, x + w, y + 28), button, fn, f"{d.stem}|{fid}|all")
        return y + 36

    def _toggles(self, p, x, y, w, d, fid, names, cur):
        def changed():
            self.tg_changed(d)
        if len(names) > 12:
            y = self._filter_bar(p, x, y, w, d, fid, _("Untick all"), lambda: (cur.clear(), changed()))
        q = self.tg_filter.get((d.stem, fid), "").strip().lower()
        shown = [n for n in names if not q or q in n.lower() or n in cur]
        cols = 3 if w > 400 else 2
        cw = w / cols

        def toggle(n):
            if n in cur:
                cur.remove(n)
            else:
                cur[:] = [x for x in names if x in cur or x == n]
            changed()
        for i, n in enumerate(shown):
            r, c = divmod(i, cols)
            b = (x + c * cw, y + r * 28, x + (c + 1) * cw - 8, y + r * 28 + 24)
            self._check(p, b, n, n in cur, lambda n=n: toggle(n), f"{d.stem}|{fid}|t|{n}")
        rows = (len(shown) + cols - 1) // cols
        if not shown:
            self._t(p, x, y + 4, _("Nothing matches."), 9, fill=FAINT)
            rows = 1
        return y + rows * 28

    def _place(self, p, x, y, w, d, fid, f):
        eng = cs.generator().eng
        NONE = eng.NONE
        cur = d.cfg.setdefault(fid, {})
        names = f["options"]

        def changed():
            self.tg_changed(d)
        if len(names) > 8:
            y = self._filter_bar(p, x, y, w, d, fid, _("Hide all"),
                                 lambda: (cur.update({n: NONE for n in names}), changed()))
        q = self.tg_filter.get((d.stem, fid), "").strip().lower()
        shown = [n for n in names if not q or q in n.lower() or cur.get(n, NONE) != NONE]
        sides = list(f["seeds"])
        opts = [(NONE, "—")] + [(s, s) for s in sides]
        cols = 2 if w > 620 else 1
        gap = 18
        cw = (w - gap * (cols - 1)) / cols
        pw = 34 * len(opts) + 5 * (len(opts) - 1)

        def setter(n):
            return lambda s: (cur.__setitem__(n, s), changed())
        for i, n in enumerate(shown):
            r, c = divmod(i, cols)
            cx, cy = x + c * (cw + gap), y + r * 30
            on = cur.get(n, NONE) != NONE
            self._t(p, cx, cy + 12, self.fit(n, 9, "semi" if on else "", cw - pw - 8), 9, "semi" if on else "",
                    fill=WHITE if on else DIM, anchor="w")
            self._pills(p, cx + cw - pw, cy, pw, opts, cur.get(n, NONE), setter(n), f"{d.stem}|{fid}|p|{n}", h=24,
                        size=8)
        rows = (len(shown) + cols - 1) // cols
        if not shown:
            self._t(p, x, y + 4, _("Nothing matches."), 9, fill=FAINT)
            rows = 1
        return y + rows * 30

    def _hue_layers(self, p, x, y, w, d, cur, groups):
        eng = cs.generator().eng
        spec = self.sf_active(d)
        simple = bool(spec and spec.get("hue_simple"))
        thumbs = d.cat.data.get("thumbs", {})
        sdir = eng.samples_dir(eng.template_path(d.stem))
        for key, ns in groups:
            if not ns:
                self._t(p, x, y + 4, _("‘{name}’ is not in the template: save the .xcf with it, then Re-read layers.").format(name=key),
                        9, fill=FAINT, width=w)
                y += 28
                continue
            val = next((cur[n] for n in ns if n in cur), 0) or 0
            thumb = os.path.join(sdir, thumbs[key]) if key in thumbs else None
            thumb = thumb if thumb and os.path.isfile(thumb) else None

            def apply(v, ns=ns):
                for n in ns:
                    cur[n] = v
                self.tg_changed(d)
            if simple and thumb:                  # "hue_simple" (mode.json): the slider and a bigger picture
                self._hue(p, x, y, w, val, apply, f"{d.stem}|hue|{key}", thumb=thumb, h=52, bare=True)
                y += 52 + 8
                continue
            hw = max(168, min(w - 110, 340))
            self._t(p, x, y + ROW / 2, self.fit(", ".join(ns), 10, "", w - hw - 10), 10, fill=DIM, anchor="w")
            self._hue(p, x + w - hw, y, hw, val, apply, f"{d.stem}|hue|{key}", thumb=thumb)
            y += ROW + 8
        return y

    # ------------------------------------------------------------ Superstring's own form
    def _abyss_sections(self, d) -> list:
        eng = cs.generator().eng
        cat, cfg = d.cat, d.cfg
        NONE = eng.NONE
        secs = []

        def changed():
            self.tg_changed(d)
        f = d.profile.get("fields", {}).get("hue")
        if f:
            groups = [(eng.thumb_key(e), [n for n in e if n in cat.by_name]) for e in eng.hue_entries(f)]
            secs.append((_T(N_("Colours (Hue)")), False,
                         lambda p, x, y, w: self._hue_layers(p, x, y, w, d, cfg.setdefault("hue", {}), groups)))

        def choice(p, x, y, w, title, opts, cur, apply, key, free=False):
            self._choice(p, (x, y, x + w, y + ROW), cur,
                         lambda: self.tg_open_pick(title, opts, cur, lambda v: (apply(v), changed()), free), key)
            return y + ROW

        def boss(p, x, y, w):
            b = cfg["boss"]
            self._label(p, x, y, _("Image"))
            y = choice(p, x + LW, y, w - LW, _("Boss"), cat.names("boss"), b["image"],
                       lambda v: b.__setitem__("image", v), "ab|boss") + 8
            self._label(p, x, y, _("Name"))
            self.tg_entry(f"{d.stem}|boss.name", (x + LW, y, x + w, y + ROW), b.get("name", ""),
                          lambda t: (b.__setitem__("name", t), changed()))
            sizes = [("Auto", _("Auto size"))] + [(str(s), str(s)) for s in eng.LAYOUT["boss_name_fit"]["sizes"]]
            y = self._pills(p, x + LW, y + ROW + 6, w - LW, sizes, str(b.get("name_size", "Auto")),
                            lambda s: (b.__setitem__("name_size", s), changed()), "ab|size", h=22, size=8) + 8
            self._label(p, x, y, _("Type"))
            y = self._pills(p, x + LW, y + 1, w - LW, [(t, t) for t in cat.types()], b.get("type", ""),
                            lambda t: (b.__setitem__("type", t), changed()), "ab|btype") + 8
            lines = (b.get("info", "") + "\n").split("\n")
            for i, lab in enumerate((_("Info line 1"), _("Info line 2"))):
                self._label(p, x, y, lab)

                def set_line(t, i=i):
                    ls = (b.get("info", "") + "\n").split("\n")
                    first, rest = ls[0], "\n".join(ls[1:]).strip("\n")
                    first, rest = (t, rest) if i == 0 else (first, t)
                    b["info"] = first + ("\n" + rest if rest else "")
                    changed()
                self.tg_entry(f"{d.stem}|boss.info{i}", (x + LW, y, x + w, y + ROW),
                              lines[0] if i == 0 else "\n".join(lines[1:]).strip("\n"), set_line)
                y += ROW + 8
            self._label(p, x, y, _("States"))
            sw = (w - LW) / 3
            states = b.setdefault("states", [])
            for i, s in enumerate(eng.STATES):
                r, c = divmod(i, 3)
                bx = (x + LW + c * sw, y + r * 26 + 3, x + LW + (c + 1) * sw - 6, y + r * 26 + 25)

                def tog(s=s):
                    if s in states:
                        states.remove(s)
                    else:
                        states.append(s)
                    changed()
                self._check(p, bx, s, s in states, tog, f"ab|state|{s}")
            return y + ((len(eng.STATES) + 2) // 3) * 26 + 4

        def astral(p, x, y, w):
            a = cfg["astral"]
            self._label(p, x, y, _("Astral Op"))
            y = choice(p, x + LW, y, w - LW, _("Astral Op"), cat.names("astral"), a["image"],
                       lambda v: a.__setitem__("image", v), "ab|astral") + 8
            self._label(p, x, y, _("Name text"))
            self.tg_entry(f"{d.stem}|astral.name", (x + LW, y, x + w, y + ROW), a.get("name", ""),
                          lambda t: (a.__setitem__("name", t), changed()))
            y += ROW + 8
            self._label(p, x, y, _("Rank"))
            ranks = cat.names("astral_rank")
            if len(ranks) <= 6:
                y = self._pills(p, x + LW, y + 1, w - LW, [(r, r) for r in ranks], a.get("rank", ""),
                                lambda r: (a.__setitem__("rank", r), changed()), "ab|arank") + 8
            else:
                y = choice(p, x + LW, y, w - LW, _("Astral Op rank"), ranks, a.get("rank", ""),
                           lambda v: a.__setitem__("rank", v), "ab|arank") + 8
            self._label(p, x, y, _("Score"))
            self.tg_entry(f"{d.stem}|score", (x + LW, y, x + w, y + ROW), cfg.get("score", ""),
                          lambda t: (cfg.__setitem__("score", t), changed()))
            y += ROW + 8
            self._label(p, x, y, _("Weapon tiles"))
            return self._pills(p, x + LW, y + 1, w - LW, [(t, t) for t in eng.WEAPON_TILES],
                               cfg.get("weapon_tiles", "6*"),
                               lambda t: (cfg.__setitem__("weapon_tiles", t), changed()), "ab|tiles")

        def team(p, x, y, w):
            gap, lw = 8, 92
            cw = (w - lw - gap * 2) / 3
            for i, s in enumerate(eng.SLOTS):
                self._t(p, x + lw + i * (cw + gap) + cw / 2, y, f"{_(eng.SLOT_LABELS[s])} ({s})", 9, "semi",
                        fill=GOLD_HEX, anchor="n")
            y += 26
            rows = [("valk", N_("Valkyrie")), ("weapon", N_("Weapon")), ("stigmata", N_("Stigmata")), ("type", N_("Type")),
                    ("rank", N_("Rank")), ("atk", "ATK"), ("sync", N_("Weapon sync"))]
            for key, label in rows:
                label = _(label)
                self._label(p, x, y, label, lw)
                for i, s in enumerate(eng.SLOTS):
                    sl = cfg["slots"][s]
                    cx = x + lw + i * (cw + gap)
                    k = f"ab|{s}|{key}"
                    if key in ("valk", "weapon", "stigmata"):
                        opts = [NONE] + sorted(cat.names(key), key=str.lower)

                        def apply(v, s=s, key=key, sl=sl):
                            sl[key] = v
                            if key == "valk" and v in cat.by_name:     # its weapon and stigmata come with it
                                code = eng.base_code(v)
                                for kk in ("weapon", "stigmata"):
                                    sl[kk] = eng.match_code(cat, kk, code)
                        choice(p, cx, y, cw, label, opts, sl.get(key, NONE), apply, k)
                    elif key == "type":
                        choice(p, cx, y, cw, _("Type"), cat.types(), sl.get("type", ""),
                               lambda v, sl=sl: sl.__setitem__("type", v), k)
                    elif key == "rank":
                        choice(p, cx, y, cw, _("Rank"), RANKS, sl.get("rank", ""),
                               lambda v, sl=sl: sl.__setitem__("rank", v), k, free=True)
                    elif key == "atk":
                        self.tg_entry(f"{d.stem}|{s}|atk", (cx, y, cx + cw, y + ROW), sl.get("atk", ""),
                                      lambda t, sl=sl: (sl.__setitem__("atk", t), changed()))
                    else:
                        self._pills(p, cx, y + 1, cw, [(v, v) for v in eng.SYNC_LEVELS], sl.get("sync", "I"),
                                    lambda v, sl=sl: (sl.__setitem__("sync", v), changed()), k)
                y += ROW + 8
            self._t(p, x, y, _("Choosing a valkyrie selects its matching weapon and stigmata."), 8, fill=FAINT)
            return y + 20

        secs += [(_T(N_("Boss")), False, boss), (_T(N_("Astral Op / Score")), False, astral),
                 (_T(N_("Team  (one column per position)")), False, team)]
        return secs

    # ------------------------------------------------------------ YouTube description, output
    def _desc_text(self, d) -> str:
        yd = cs.generator().yd
        try:
            mt = os.path.getmtime(yd.JSON_FILE)
        except (OSError, AttributeError):
            mt = 0
        key = (id(d), json.dumps(d.cfg, sort_keys=True, default=str), mt, d.out)
        if self._tg_desc[0] != key:
            try:
                text = yd.build(d.stem, d.profile, d.cfg, str(cs.output_path(d)))
            except Exception as e:
                text = _("Could not build the description: {error}").format(error=e)
            self._tg_desc = (key, text or "")
        return self._tg_desc[1]

    @staticmethod
    def _free_values(d) -> list:
        """[(key, value)] of the description's {version} / {week} / {king}… the form doesn't give."""
        if not d.profile.get("description"):
            return []
        try:
            return cs.generator().yd.free_values(d.stem, d.profile, d.cfg)
        except Exception:
            return []

    def _sec_values(self, p, x, y, w, d):
        """{version} / {round} / {week} / {king}… kept per game (descriptions.json "Values"). A change also
        rewrites the .txt of the card already generated, so the video's description gets it."""
        yd = cs.generator().yd
        game = d.profile["description"]["game"]
        sug = self._suggestions(game)
        fx = x
        for k, v in self._free_values(d):
            v = d.values.get(k, v)
            ew = {"king": 170, "cycle": 90}.get(k, 64)
            lw = 14 + p.tw(k.capitalize(), 10)
            say = gd.offer(v, sug.get(k))                   # "new" / "suggested" / "" (gamedata.json patch dates)
            chip = _("{say} {value}  ·  Use").format(say=_(say), value=sug.get(k)) if say else ""
            cw = p.tw(chip, 8, "semi") + 20 if chip else 0
            if fx + lw + ew + (cw + 6 if cw else 0) > x + w:
                fx, y = x, y + ROW + 8
            self._t(p, fx, y + ROW / 2, k.capitalize(), 10, fill=DIM, anchor="w")

            def setv(t, k=k):
                t = t.strip()
                if t == (d.values.get(k) or yd.load().get("Values", {}).get(game, {}).get(k, "")):
                    return
                d.values[k] = t
                yd.set_value(game, k, t)
                self.tg_changed(d)
                self.tg_rewrite_txt(d, f"{k.capitalize()} {t}")
            self.tg_entry(f"{d.stem}|val|{k}", (fx + lw, y, fx + lw + ew, y + ROW), v, setv)
            if chip:      # never changed by itself: one click takes the suggestion
                cx = fx + lw + ew + 6
                self._chip(p, (cx, y + 3, cx + cw, y + ROW - 3), chip,
                           lambda k=k, t=sug[k], f=setv: (f(t), self.redraw_later()), f"{d.stem}|sug|{k}")
                fx += cw + 6
            fx += lw + ew + 16
        # "value_checks" (mode.json): a form field's layer as a tick box here (Anomaly: Logo)
        for c in (self.sf_active(d) or {}).get("value_checks", []):
            cw = 34 + p.tw(c["label"], 10)
            if fx + cw > x + w:
                fx, y = x, y + ROW + 8
            cur = d.cfg.get(c["field"])
            on = c["layer"] in cur if isinstance(cur, list) else cur == c["layer"]

            def flip(c=c, on=on):
                d.cfg[c["field"]] = [] if on else [c["layer"]]
                self.tg_changed(d)
            self._check(p, (fx, y, fx + cw, y + ROW), c["label"], on, flip, f"{d.stem}|vchk|{c['field']}", size=10)
            fx += cw + 16
        y += ROW
        card = self.tg_card_file(d)
        if card is not None:
            try:
                old = card.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()
            except OSError:
                old = ""
            if old and old != self._desc_text(d).strip():
                y += 10
                self._small_pill(p, (x, y, x + 210, y + 28), _("Update the card's text"),
                                 lambda: self.tg_rewrite_txt(d, _("Card text")), "tg-vals-txt")
                self._t(p, x + 222, y + 14, self.fit(_("{name}: older than these values").format(name=card.name), 9, "", w - 222), 9,
                        fill=FAINT, anchor="w")
                y += 28
        return y

    def tg_card_file(self, d) -> Path | None:
        """The card already generated with its .txt: just made, else the name Generate would give, else the
        video project's card (Card step, the run's main card). None if there is none yet."""
        try:
            maybe = [getattr(d, "made", "") or "", str(cs.output_path(d))]
        except Exception:
            maybe = [getattr(d, "made", "") or ""]
        proj = getattr(self, "cproj", None)
        if proj is not None and proj.card and d.stem in cs.card_templates(proj.preset):
            maybe.append(proj.card[0])
        return next((Path(m) for m in maybe if m and Path(m).exists() and Path(m).with_suffix(".txt").exists()), None)

    def tg_rewrite_txt(self, d, what: str):
        """The card is already generated: write its description .txt again (no GIMP render needed)."""
        try:
            out = self.tg_card_file(d) or cs.output_path(d)
            txt = out.with_suffix(".txt")
            if not (out.exists() and txt.exists()):
                self.message = _("{what} saved: it goes in the card's description when you generate it.").format(what=what)
                return self.redraw()
            cs.generator().yd.write(d.stem, d.profile, cs.described_cfg(d), str(out))
            self.message = _("{what} saved, {name} updated. Rewrite the video's description on the Done page (or Render › Write description).").format(what=what, name=txt.name)
        except Exception as e:
            self.message = _("⚠ {what} saved, but the card's .txt was not updated: {error}").format(what=what, error=e)
        self.redraw()

    def _sec_description(self, p, x, y, w, d):
        yd = cs.generator().yd
        # label and #tags of what is chosen (descriptions.json)
        try:
            items, _x = yd.chosen(d.profile, d.cfg)
            data = yd.load()
        except Exception:
            items, data = [], {}
        game = d.profile["description"].get("game", "")
        names = bool(d.profile["description"].get("fights"))
        if items:
            heads = [(_("Name"), 0.26), (_("Label"), 0.24)] + ([(_("Character name"), 0.2)] if names else []) + [(_("Tags"), 0)]
            col_w = [w * f for _h, f in heads]
            col_w[-1] = w - sum(col_w[:-1])
            cx = x
            for (hd, _f), cwid in zip(heads, col_w):
                self._t(p, cx, y, hd, 9, "semi", fill=GOLD_HEX)
                cx += cwid
            y += 22
            for group, key in items:
                e = data.get(game, {}).get(group, {}).get(yd.find(data, game, group, key) or key, {})
                cx = x
                self._t(p, cx, y + ROW / 2, self.fit(key, 9, "", col_w[0] - 8), 9, fill=DIM, anchor="w")
                cx += col_w[0]
                vals = {"label": e.get("label", ""), "name": e.get("name", ""), "tags": e.get("tags", "")}

                def save(field, t, group=group, key=key, vals=vals):
                    vals[field] = t
                    yd.set_entry(game, group, key, vals["label"], vals["tags"],
                                 vals["name"] if names and group == "Characters" else None)
                    self.tg_changed(d)
                cols = ["label"] + (["name"] if names else []) + ["tags"]
                for field, cwid in zip(cols, col_w[1:]):
                    if field == "name" and group != "Characters":
                        cx += cwid
                        continue
                    self.tg_entry(f"{d.stem}|yd|{group}|{key}|{field}", (cx, y, cx + cwid - 6, y + ROW), vals[field],
                                  lambda t, field=field, save=save: save(field, t))
                    cx += cwid
                y += ROW + 6
            self._t(p, x, y, _("Blank tags: #label. Saved in descriptions.json, used by every description."), 8,
                    fill=FAINT)
            y += 22
        text = self._desc_text(d)
        lines = text.splitlines() or [""]
        shown = lines[:40]
        for ln in shown:
            self._t(p, x, y, self.fit(ln, 9, "", w) if ln else " ", 9, fill=DIM)
            y += 17
        if len(lines) > len(shown):
            self._t(p, x, y, ngettext("… {n} more line", "… {n} more lines", len(lines) - len(shown)).format(n=len(lines) - len(shown)), 8, fill=FAINT)
            y += 18
        y += 8
        bw = (w - 10) / 2

        def copy():
            self.clipboard_clear()
            self.clipboard_append(self._desc_text(d))
            self.message = _("YouTube description copied.")
            self.redraw_later()
        self._small_pill(p, (x, y, x + bw, y + 30), _("Copy description"), copy, f"{d.stem}|yd-copy", "")
        self._small_pill(p, (x + bw + 10, y, x + w, y + 30), _("Open descriptions.json"),
                         lambda: os.path.isfile(yd.JSON_FILE) and os.startfile(yd.JSON_FILE), f"{d.stem}|yd-open",
                         "edit")
        return y + 30

    def _sec_output(self, p, x, y, w, d):
        g = cs.generator()
        eng = g.eng
        s = g.settings()
        self._label(p, x, y, _("Size"))
        size = s.get("size") if s.get("size") in eng.OUTPUT_SIZES else "Template size"

        def set_setting(k, v):
            st = g.settings()
            st[k] = v
            g.save_settings(st)
            self.redraw_later()
        y = self._pills(p, x + LW, y + 1, w - LW, [(k, _(SIZE_LABELS.get(k, k))) for k in eng.OUTPUT_SIZES], size,
                        lambda v: set_setting("size", v), "tg-size") + 8
        self._label(p, x, y, _("Upscaler"))
        ai = eng.ai_available()
        ups = [("gimp", _("Standard")), ("ai", _("AI anime") if ai else _("AI (not installed)"))]
        y = self._pills(p, x + LW, y + 1, w - LW, ups, s.get("upscaler") or "gimp",
                        lambda v: set_setting("upscaler", v) if (v != "ai" or ai) else None, "tg-ups") + 4
        hint = _("The upscaler is only used when the size differs from the template's.")
        self._t(p, x + LW, y + 2, hint, 8, fill=FAINT, width=w - LW, lines=2)
        y += p.text_h(hint, 8, "", w - LW, 2) + 8
        # renderer: Pillow from the template's kit (fast, no GIMP), or GIMP itself
        rend = s.get("renderer", "auto")
        if cs.is_json(d.stem):                      # a template.json template: always Pillow
            self._label(p, x, y, _("Renderer"))
            self._t(p, x + LW, y + 6, _("Fast (no GIMP): made without GIMP, from its template.json."), 8, fill=FAINT,
                    width=w - LW, lines=2)
            y += ROW + 8
            rend = "json"
        elif not cs.gimp_found():                   # an .xcf template, no GIMP: only its kit can draw it
            self._label(p, x, y, _("Renderer"))
            ready = cs.pillow_ready(d.stem)
            hint = (_(eng.GIMP_MISSING) + ". " + (_("This template is prepared: cards render in a few seconds.") if ready
                    else _("This template isn't prepared for it: install GIMP 3 once (or pick its folder in Settings › Folders) to prepare it, or use a template.json template.")))
            self._t(p, x + LW, y + 6, hint, 8, fill=GOLD_HEX if not ready else FAINT, width=w - LW, lines=3)
            y += max(ROW, p.text_h(hint, 8, "", w - LW, 3) + 6) + 8
            rend = "json"                           # nothing more to choose or prepare here
        else:
            self._label(p, x, y, _("Renderer"))
            y = self._pills(p, x + LW, y + 1, w - LW, [("auto", _("Fast (no GIMP)")), ("gimp", "GIMP")], rend,
                            lambda v: set_setting("renderer", v), "tg-rend") + 4
        if rend not in ("gimp", "json"):
            busy, ready = cs.kit_busy(d.stem), cs.pillow_ready(d.stem)
            hint = (_("Preparing this template for fast renders (GIMP exports its layers, a few minutes)…") if busy
                    else _("Ready: cards render in a few seconds, without GIMP.") if ready
                    else _("Not prepared yet: the next card renders in GIMP and prepares it, or prepare it now."))
            hw = w - LW - (0 if busy or ready else 130)
            self._t(p, x + LW, y + 2, hint, 8, fill=FAINT, width=hw, lines=2)
            if not busy and not ready:
                def prep(stem=d.stem):
                    def done(res):
                        m = (_("Ready for fast renders.") if res.get("ok")
                             else _("⚠ Could not prepare it: {error}").format(error=tr_lines(res.get("error") or "")[-200:]))
                        self.calls.put(lambda: (setattr(self, "message", m), self.redraw_later()))
                    cs.prepare_kit(stem, done)
                    self.redraw_later()
                self._small_pill(p, (x + w - 120, y, x + w, y + 28), _("Prepare now"), prep, f"{d.stem}|kit-prep", "")
            y += max(p.text_h(hint, 8, "", hw, 2), 28 if not busy and not ready else 0) + 8
        self._label(p, x, y, _("Output file"))

        def set_out(t):
            d.out = t.strip()
            self.tg_changed(d)
        self.tg_entry(f"{d.stem}|out", (x + LW, y, x + w, y + ROW), d.out, set_out)
        y += ROW + 4
        auto = d.out.strip() == ""
        o = cs.output_path(d)
        short = f"{o.parent.name}\\{o.name}"                  # the whole path would wrap over the buttons
        hint = _("Empty: automatic name, {name}").format(name=short) if auto else f"→ {short}"
        self._t(p, x + LW, y + 2, hint, 8, fill=FAINT, width=w - LW, lines=2)
        y += p.text_h(hint, 8, "", w - LW, 2) + 10
        pills = [(_("Open output folder"), lambda: (g.output.mkdir(parents=True, exist_ok=True),
                                                 os.startfile(g.output)), "folder"),
                 (_("Change output folder…"), lambda: self.tg_pick_output(d), "folder"),
                 (_("Reset to template"), lambda: self.tg_reset(d), "refresh"),
                 (_("Load preset…"), lambda: self.tg_load_preset(d), None),
                 (_("Save preset…"), lambda: self.tg_save_preset(d), None)]
        if not cs.is_json(d.stem) and cs.gimp_found():
            pills.append((_("Re-read layers"), lambda: self.tg_read_layers(d.stem), None))
        cols = 2 if w < 560 else 3
        bw = (w - 8 * (cols - 1)) / cols
        for i, (lab, fn, ic) in enumerate(pills):
            r, c = divmod(i, cols)
            b = (x + c * (bw + 8), y + r * 38, x + c * (bw + 8) + bw, y + r * 38 + 30)
            self._small_pill(p, b, lab, fn, f"tg-act:{i}", ic)
        return y + ((len(pills) + cols - 1) // cols) * 38 - 8

    def tg_pick_output(self, d=None):
        """Where Generate saves cards and thumbnails (the same setting as Settings › Folders)."""
        from .musicpicker import UserConfig
        cfg = UserConfig()
        f = filedialog.askdirectory(parent=self, initialdir=cfg.card_folder if Path(cfg.card_folder).is_dir()
                                    else None, title=_("Folder for cards and thumbnails"))
        if f:
            cfg.card_folder = f
            self.message = _("Cards and thumbnails are now saved in {folder}").format(folder=Path(f))
            self.redraw_later()

    # ------------------------------------------------------------ presets, reset
    def tg_reset(self, d):
        d.cfg.clear()
        d.cfg.update(cs.fresh_cfg(d))
        self.message = _("Back to the template as saved in the .xcf.")
        self.tg_changed(d)
        self.message = _("Back to the template as saved in the .xcf.")

    def _presets_dir(self, d) -> Path:
        folder = cs.generator().dir / "presets" / d.stem
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def tg_save_preset(self, d):
        self.tg_commit()
        path = filedialog.asksaveasfilename(parent=self, initialdir=str(self._presets_dir(d)), defaultextension=".json",
                                            initialfile="preset.json", title=_("Save preset ({title})").format(title=d.title),
                                            filetypes=[(_("Preset"), "*.json")])
        if path:
            Path(path).write_text(json.dumps(d.cfg, indent=2, ensure_ascii=False), encoding="utf-8")
            self.message = _("Preset saved: {path}").format(path=path)
            self.redraw()

    def tg_load_preset(self, d):
        path = filedialog.askopenfilename(parent=self, initialdir=str(self._presets_dir(d)),
                                          title=_("Load preset ({title})").format(title=d.title), filetypes=[(_("Preset"), "*.json")])
        if not path:
            return
        try:
            n = cs.load_draft(d.stem, None, json.loads(Path(path).read_text(encoding="utf-8")), d.preset)
        except Exception as e:
            self.message = _("⚠ Could not load the preset: {error}").format(error=e)
            return self.redraw()
        d.cfg.clear()
        d.cfg.update(n.cfg)
        self.tg_changed(d)
        self.message = _("Preset loaded: {name}").format(name=Path(path).name)


# ================================================================ the picture made, over the app
class CardViewer:
    """The picture in a window centred over the app: always on top, can't be moved, the rest of the app
    dimmed. The round yellow button under it (or Escape, or a click on the dimmed app) closes it."""
    KEY = "#010203"          # transparent colour around the picture and the button

    def __init__(self, host, path: str):
        self.host, self.path = host, path
        self.root = host.winfo_toplevel()
        self.k = host.k
        self.hot = False
        self.geom = None
        self.dim = tk.Toplevel(self.root)
        self.dim.overrideredirect(True)
        self.dim.configure(bg="#05040f", cursor="hand2")
        self.dim.attributes("-alpha", 0.62)
        self.dim.attributes("-topmost", True)
        self.dim.bind("<Button-1>", lambda e: self.close())
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.configure(bg=self.KEY)
        try:
            self.win.attributes("-transparentcolor", self.KEY)
        except tk.TclError:
            pass
        self.win.attributes("-topmost", True)
        self.cv = tk.Canvas(self.win, bg=self.KEY, highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        for w in (self.win, self.dim):
            w.bind("<Escape>", lambda e: self.close())
        self.build()
        self.place()
        self.own_by_dim()
        self.win.after(30, self.win.focus_force)
        self.follow()

    def own_by_dim(self):
        """Keep the picture above the dim layer. Two topmost windows can swap order (a lift() before they
        are mapped is ignored, and Tk's transient() sets no owner for borderless windows), so make the
        dim window the picture window's owner: Windows always keeps an owned window above its owner."""
        self.dim.update_idletasks()
        self.win.update_idletasks()
        try:
            import ctypes
            u = ctypes.windll.user32
            u.SetWindowLongPtrW.restype = ctypes.c_void_p
            u.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
            u.SetWindowLongPtrW(int(self.win.wm_frame(), 16), -8, int(self.dim.wm_frame(), 16))  # GWLP_HWNDPARENT
        except (AttributeError, OSError, ValueError, tk.TclError):
            pass
        self.win.lift()

    def build(self):
        """The window's picture: the card (rounded, gold rim), then the button; two versions (button hot or not)."""
        k = self.k
        rw, rh = max(self.root.winfo_width(), 600), max(self.root.winfo_height(), 400)
        im = Image.open(self.path)
        self.size_px = im.size
        im = im.convert("RGBA")
        btn = round(74 * k)
        gap = round(14 * k)
        cap = round(26 * k)
        maxw, maxh = rw * 0.86, rh * 0.90 - (gap * 2 + cap + btn)
        s = min(maxw / im.width, maxh / im.height, 1.0)
        pw, ph = max(1, round(im.width * s)), max(1, round(im.height * s))
        im = im.resize((pw, ph), Image.LANCZOS)
        W, H = pw, ph + gap + cap + gap + btn
        r = round(14 * k)
        base = Image.new("RGBA", (W, H), (1, 2, 3, 255))
        flat = Image.new("RGBA", (pw, ph), (12, 10, 30, 255))         # transparent parts of the card: night
        flat.alpha_composite(im)
        base.paste(flat, (0, 0), rr_mask((pw, ph), r))
        base.alpha_composite(rr_outline((pw, ph), r, GOLD + (255,), max(1, round(2 * k))), (0, 0))
        self.W, self.H, self.btn = W, H, btn
        self.bc = (W / 2, ph + gap + cap + gap + btn / 2)
        self.pics = []
        for color in (YELLOW, YELLOW_HI):
            img = base.copy()
            big = Image.new("RGBA", (btn * SS, btn * SS), (0, 0, 0, 0))
            ImageDraw.Draw(big).ellipse((0, 0, btn * SS - 1, btn * SS - 1), fill=color + (255,))
            c = big.resize((btn, btn), Image.LANCZOS)
            img.alpha_composite(c, (round(self.bc[0] - btn / 2), round(self.bc[1] - btn / 2)))
            from PIL import ImageTk
            self.pics.append(ImageTk.PhotoImage(img.convert("RGB")))
        self.cv.delete("all")
        self.cv.configure(width=W, height=H)
        self.img_id = self.cv.create_image(0, 0, image=self.pics[0], anchor="nw")
        name = Path(self.path).name
        self.cv.create_text(W / 2, ph + gap + cap / 2, text=f"{name}   ·   {self.size_px[0]}×{self.size_px[1]}",
                            font=(UI_SEMI, 10), fill=WHITE, anchor="center")
        self.cv.create_text(*self.bc, text=IC["close"], font=(ICONS, 18), fill=YELLOW_INK, anchor="center")
        self.built_for = (rw, rh)

    def place(self):
        r = self.root
        rx, ry, rw, rh = r.winfo_rootx(), r.winfo_rooty(), r.winfo_width(), r.winfo_height()
        if (rw, rh) != self.built_for:
            self.build()
        g = (rx, ry, rw, rh)
        if g == self.geom:
            return
        self.geom = g
        self.dim.geometry(f"{rw}x{rh}+{rx}+{ry}")
        self.win.geometry(f"{self.W}x{self.H}+{rx + (rw - self.W) // 2}+{ry + (rh - self.H) // 2}")

    def follow(self):
        """Stay centred on the app (it may be resized or moved), hide while it is minimised."""
        try:
            if self.root.state() == "iconic":
                self.win.withdraw()
                self.dim.withdraw()
            else:
                if self.win.state() == "withdrawn":
                    self.dim.deiconify()
                    self.win.deiconify()
                    self.geom = None
                self.place()
            self.win.after(250, self.follow)
        except tk.TclError:
            pass

    def over_button(self, e) -> bool:
        return (e.x - self.bc[0]) ** 2 + (e.y - self.bc[1]) ** 2 <= (self.btn / 2) ** 2

    def on_motion(self, e):
        hot = self.over_button(e)
        if hot != self.hot:
            self.hot = hot
            self.cv.itemconfigure(self.img_id, image=self.pics[1 if hot else 0])
            self.cv.configure(cursor="hand2" if hot else "")

    def on_click(self, e):
        if self.over_button(e):
            self.close()

    def close(self):
        for w in (self.win, self.dim):
            try:
                w.destroy()
            except tk.TclError:
                pass
        if self.host.tg_viewer is self:
            self.host.tg_viewer = None
        try:
            self.root.focus_force()
        except tk.TclError:
            pass
