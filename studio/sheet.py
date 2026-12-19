"""A settings sheet over a page: edit part of a JSON settings file in the app instead of in a text editor.

What it shows is described, not drawn by hand, so any page can open one:

  Field(key, label, kind, width, options=(), hint="", when=None)    kind: text | num | time | bool | choice, or picked
                                               without typing: date ("2026-12-14", a month grid), clock ("04:00",
                                               ‹ › steppers) and weektimes ("Wed 18:00, Sun 18:00": weekdays + times;
                                               options=("empty",) lets the last time be removed too)
  Form(title, data, fields)                    one record (dotted keys reach inside: "duck.ratio")
  Rows(title, rows, fields, new, sub=None)     a list of records: ▲ ▼ to reorder, ✕ to remove, + Add
  Sub(key, fields, new, label)                 a list inside each row (e.g. the uses of a music track)

  Sheet(title, subtitle, groups, save)         save() writes the file; raise ValueError to refuse (the message
                                               is shown in the sheet); save_label= names the main button

Titles, labels, hints and notes are shown as given: the host page passes them translated (_("…")). Weekday names
are stored in English ("Wed 18:00") and only shown translated.

The host page (a CanvasPage) calls sheet.draw(page, p, w, h) last in its layout, sends the mouse wheel to
sheet.wheel(d, x, y) and Escape to page.close_sheet() (which closes an open picker first: sheet.popup).
"""
from __future__ import annotations

import copy
import datetime as dt
import tkinter as tk
from dataclasses import dataclass, field

from PIL import Image

from studio import datepick as DP
from studio.i18n import _, weekday_short, month_name

WHITE, DIM, FAINT, GOLD_HEX = "#ffffff", "#cfc8f2", "#8f88b8", "#f6d77a"
RED = "#ff9f9f"
YELLOW = (255, 225, 74)
ROW_H = 34
FIELD_BG, FIELD_EDGE, FIELD_FOCUS = "#231d4e", "#4b4385", "#f6d77a"


@dataclass
class Field:
    key: str
    label: str
    kind: str = "text"             # text | num | time | bool | choice
    width: float = 90
    options: tuple = ()
    hint: str = ""
    when: object = None            # Rows only: when(row) False = the cell doesn't apply to this row (a faint dash)


@dataclass
class Form:
    title: str
    data: dict
    fields: list
    note: str = ""


@dataclass
class Sub:
    key: str
    fields: list
    new: dict
    label: str = "use"


@dataclass
class Rows:
    title: str
    rows: list
    fields: list
    new: dict
    sub: Sub | None = None
    note: str = ""


def get(d: dict, key: str):
    for part in key.split(".")[:-1]:
        d = d.get(part) or {}
    return d.get(key.split(".")[-1])


def put(d: dict, key: str, value):
    parts = key.split(".")
    for part in parts[:-1]:
        d = d.setdefault(part, {})
    if value is None:
        d.pop(parts[-1], None)
    else:
        d[parts[-1]] = value


def shown(value, kind) -> str:
    if value is None:
        return ""
    if kind == "num" and isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def parse(text: str, kind: str):
    """What was typed -> the JSON value (None = leave the key out). Raises ValueError."""
    t = text.strip()
    if t == "":
        return None
    if kind == "num":
        v = float(t.replace(",", "."))
        return int(v) if v.is_integer() else v
    if kind == "time":                      # 12, 12.5, 1:05, -0:02
        if ":" in t:
            from videomaker.rules import parse_time
            parse_time(t)
            return t
        v = float(t.replace(",", "."))
        return int(v) if v.is_integer() else v
    return t


class Sheet:
    def __init__(self, title: str, subtitle: str, groups: list, save, save_label: str = "",
                 saved_msg: str = ""):
        self.title, self.subtitle, self.groups, self.save_fn = title, subtitle, groups, save
        self.save_label, self.saved_msg = save_label, saved_msg      # the main button ("" = Save); the host's notice
        self.original = copy.deepcopy([self._data(g) for g in groups])
        self.scroll = 0.0
        self.error = ""
        self.entries: dict = {}
        self.max_scroll = 0.0
        self.popup: dict | None = None        # an open picker: {kind, data, key, box, ym}

    @staticmethod
    def _data(g):
        return g.data if isinstance(g, Form) else g.rows

    def changed(self) -> bool:
        return [self._data(g) for g in self.groups] != self.original

    # ------------------------------------------------------------ drawing
    def draw(self, page, p, w, h):
        p.composite(Image.new("RGBA", p.img.size, (6, 4, 20, 160)))
        p.texts.clear()                       # the page's own text sits under the sheet
        p.icons.clear()
        p.ops.clear()
        page.widgets.clear()
        page.drags.clear()
        page.hits.append(((0, 0, w, h), lambda: None, None))           # the page underneath is not clickable
        self.wheels = []                      # (box, fn(±1)): the wheel over a stepper / month steps it
        x0, y0, x1, y1 = 150, 60, w - 60, h - 40
        p.glass((x0, y0, x1, y1), 22, tint=(24, 18, 60, 215))
        p.text(x0 + 28, y0 + 20, page.fit(self.title, 18, "semi", x1 - x0 - 300), 18, "semi")
        p.text(x0 + 28, y0 + 54, self.subtitle, 10, fill=DIM, width=x1 - x0 - 300, lines=2)
        # Save / Cancel, top right
        bx = x1 - 28
        bmax = (x1 - x0) * 0.25                       # each button at most a quarter of the sheet: its label fits
        for label, fn, key, main in ((self.save_label or _("Save"), self.do_save, "sh-save", True),
                                     (_("Cancel"), page.close_sheet, "sh-cancel", False)):
            label = page.fit(label, 10, "semi", bmax - 36)
            bw = 36 + p.tw(label, 10, "semi")
            box = (bx - bw, y0 + 22, bx, y0 + 54)
            if main:
                p.pill(box, YELLOW + (255,) if self.changed() or self.save_label else (120, 112, 150, 255))
                p.text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, label, 10, "semi", fill="#1c1a12",
                       anchor="center")
            else:
                p.glass(box, 16, tint=(255, 255, 255, 30))
                p.text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, label, 10, "semi", anchor="center")
            page.hits.append((box, fn, key))
            bx = box[0] - 10
        if self.error:
            p.text(x0 + 28, y0 + 92, "⚠ " + self.error, 10, fill=RED, width=x1 - x0 - 56, lines=2)
        # content, scrolled
        top, bottom = y0 + (122 if self.error else 96), y1 - 20
        self.band = (top, bottom)
        self.page, self.p = page, p
        y = top - self.scroll
        cx0, cx1 = x0 + 28, x1 - 28
        for gi, g in enumerate(self.groups):
            y = self._group(gi, g, cx0, cx1, y)
            y += 18
        self.max_scroll = max(0.0, (y + self.scroll) - bottom)
        self.scroll = min(self.scroll, self.max_scroll)
        if self.max_scroll > 0:                       # a thin scroll bar
            frac = (bottom - top) / (bottom - top + self.max_scroll)
            th = max(30, (bottom - top) * frac)
            ty = top + (bottom - top - th) * (self.scroll / self.max_scroll)
            p.rect((x1 - 12, ty, x1 - 8, ty + th), (255, 255, 255, 70))
            from studio.canvaspage import ScrollDrag
            ScrollDrag((x1 - 12, top, x1 - 8, bottom), (ty, ty + th), self.max_scroll,
                       lambda v: setattr(self, "scroll", v)).add(page)
        if self.popup:
            self._popup(w, h)

    def vis(self, y0, y1) -> bool:
        return y0 >= self.band[0] - 1 and y1 <= self.band[1] + 1

    def _group(self, gi, g, x0, x1, y):
        p = self.p
        if self.vis(y, y + 24):
            p.text(x0, y, g.title.upper(), 9, "semi", fill=GOLD_HEX)
        y += 24
        if g.note:
            if self.vis(y, y + 18):
                p.text(x0, y, g.note, 9, fill=FAINT, width=x1 - x0, lines=1)
            y += 20
        if isinstance(g, Form):
            for f in g.fields:
                if self.vis(y, y + ROW_H):
                    p.text(x0 + 4, y + ROW_H / 2, self.page.fit(f.label, 10, "", 212), 10, fill=DIM, anchor="w")
                    self._cell(f"{gi}|{f.key}", g.data, f, x0 + 220, y)
                    if f.hint:
                        hx0 = x0 + 220 + f.width + 10
                        p.text(hx0, y + ROW_H / 2, self.page.fit(f.hint, 8, "", x1 - hx0), 8, fill=FAINT, anchor="w")
                y += ROW_H + 4
            return y
        # Rows: a header, then one line per record (+ its sub-list)
        hx = x0 + 56
        if self.vis(y, y + 18):
            for f in g.fields:
                p.text(hx + 2, y, self.page.fit(f.label, 8, "semi", f.width), 8, "semi", fill=FAINT)
                hx += f.width + 8
        y += 20
        for ri, row in enumerate(g.rows):
            y = self._row(gi, g, ri, row, x0, x1, y)
        if self.vis(y, y + 30):
            add = "+  " + _("Add")
            self._button((x0, y + 2, x0 + p.tw(add, 10, "semi") + 40, y + 30), add,
                         lambda g=g: self._add(g), f"sh-add|{gi}")
        return y + 36

    def _row(self, gi, g, ri, row, x0, x1, y):
        p = self.p
        if self.vis(y, y + ROW_H):
            p.glass((x0, y - 2, x1, y + ROW_H + 2), 10, tint=(255, 255, 255, 14))
            for d, ic, bx in ((-1, "up", x0 + 14), (1, "down", x0 + 36)):
                ok = 0 <= ri + d < len(g.rows)
                p.icon(bx, y + ROW_H / 2, ic, 8, WHITE if ok else "#4d4775")
                if ok:
                    self.page.hits.append(((bx - 10, y, bx + 10, y + ROW_H),
                                           lambda d=d: self._move(g.rows, ri, d), f"sh-mv|{gi}|{ri}|{d}"))
            x = x0 + 56
            for f in g.fields:
                if f.when is None or f.when(row):
                    self._cell(f"{gi}|{ri}|{f.key}", row, f, x, y)
                else:
                    p.text(x + f.width / 2, y + ROW_H / 2, "–", 10, fill="#4d4775", anchor="center")
                x += f.width + 8
            self._x(x1 - 18, y + ROW_H / 2, lambda: self._remove(g.rows, ri), f"sh-del|{gi}|{ri}")
        y += ROW_H + 6
        if g.sub:
            items = row.setdefault(g.sub.key, [])
            for si, item in enumerate(items):
                if self.vis(y, y + ROW_H):
                    p.text(x0 + 70, y + ROW_H / 2, "↳", 10, fill=FAINT, anchor="w")
                    x = x0 + 92
                    for f in g.sub.fields:
                        p.text(x, y + ROW_H / 2, f.label, 8, fill=FAINT, anchor="w")
                        lw = p.tw(f.label, 8) + 8
                        self._cell(f"{gi}|{ri}|{g.sub.key}|{si}|{f.key}", item, f, x + lw, y)
                        x += lw + f.width + 16
                    if len(items) > 1:
                        self._x(x + 6, y + ROW_H / 2, lambda items=items, si=si: self._remove(items, si),
                                f"sh-sdel|{gi}|{ri}|{si}")
                y += ROW_H + 4
            if self.vis(y, y + 26):
                label = "+  " + _("Add a {item}").format(item=g.sub.label)
                self._button((x0 + 92, y, x0 + 92 + p.tw(label, 9, "semi") + 28, y + 26), label,
                             lambda items=items, new=g.sub.new: self._append(items, new), f"sh-sadd|{gi}|{ri}",
                             size=9)
            y += 34
        return y

    def _x(self, cx, cy, fn, key):
        self.p.icon(cx, cy, "close", 8, DIM)
        self.page.hits.append(((cx - 12, cy - 12, cx + 12, cy + 12), fn, key))

    def _button(self, box, label, fn, key, size=10):
        self.p.glass(box, (box[3] - box[1]) / 2, tint=(255, 255, 255, 26))
        self.p.text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, label, size, "semi", anchor="center")
        self.page.hits.append((box, fn, key))

    def _cell(self, key, data, f: Field, x, y):
        p, page = self.p, self.page
        box = (x, y + 3, x + f.width, y + ROW_H - 3)
        value = get(data, f.key)
        cy = y + ROW_H / 2
        if f.kind == "bool":
            on = bool(value)
            pb = (x, cy - 11, x + 44, cy + 11)
            p.pill(pb, (YELLOW if on else (90, 84, 130)) + (255,))
            p.circle(pb[2] - 11 if on else pb[0] + 11, cy, 16, (28, 26, 18, 255) if on else (220, 215, 240, 255))
            page.hits.append((pb, lambda: self._set(data, f.key, not on), f"sh|{key}"))
            return
        if f.kind == "choice":
            cur = shown(value, "text") or (f.options[0] if f.options else "")
            p.glass(box, 12, tint=(255, 255, 255, 30))
            p.text((box[0] + box[2]) / 2, cy, page.fit(cur, 9, "semi", f.width - 36), 9, "semi", anchor="center")
            opts = list(f.options)
            for d, ic, bx in ((-1, "left", box[0] + 11), (1, "right", box[2] - 11)):
                p.icon(bx, cy, ic, 7, DIM)

                def cycle(d=d, cur=cur):
                    i = opts.index(cur) if cur in opts else 0
                    self._set(data, f.key, opts[(i + d) % len(opts)])
                page.hits.append(((bx - 11, box[1], bx + 11, box[3]), cycle, f"sh|{key}|{d}"))
            return
        if f.kind == "clock":
            self._clock(key, data, f.key, box)
            return
        if f.kind in ("date", "weektimes"):
            text = shown(value, "text")
            if f.kind == "date" and text:
                try:
                    text = DP.nice_date(dt.date.fromisoformat(text))
                except ValueError:
                    pass
            on = self.popup and self.popup["data"] is data and self.popup["key"] == f.key
            p.glass(box, 8, tint=(255, 255, 255, 40 if on else 22))
            p.outline(box, 8, (246, 215, 122, 255) if on else (75, 67, 133, 255), 1)
            if f.kind == "weektimes" and text:
                text = ", ".join(self._week_label(e) for e in text.split(","))
            p.text(box[0] + 8, cy, page.fit(text or _("pick…"), 10, "", f.width - 26), 10, fill=WHITE if text else FAINT,
                   anchor="w")
            p.icon(box[2] - 11, cy, "down", 7, DIM)
            page.hits.append((box, lambda: self._open(f.kind, data, f.key, box, f), f"sh|{key}"))
            return
        self._entry(key, box, shown(value, f.kind), lambda t: put(data, f.key, parse(t, f.kind)))

    # ------------------------------------------------------------ pickers (no typing)
    def _stepper(self, box, text, fn, key, size=10):
        """‹ text ›: fn(-1) / fn(+1); the wheel over it steps too."""
        p, page = self.p, self.page
        cy = (box[1] + box[3]) / 2
        p.glass(box, 8, tint=(255, 255, 255, 22))
        p.text((box[0] + box[2]) / 2, cy, text, size, "semi", anchor="center")
        for d, ic, bx in ((-1, "left", box[0] + 9), (1, "right", box[2] - 9)):
            p.icon(bx, cy, ic, 6, DIM)
            page.hits.append(((bx - 9, box[1], bx + 9, box[3]), lambda d=d: fn(d), f"{key}|{d}"))
        self.wheels.append((box, fn))

    def _clock(self, key, data, fkey, box):
        """HH:MM as two steppers (hours ±1, minutes to the next 5). Empty: "--" until one is clicked."""
        v = shown(get(data, fkey), "text")
        try:
            h, m = (int(x) for x in v.split(":")) if v else (None, None)
        except ValueError:
            h, m = None, None
        mid = (box[0] + box[2]) / 2

        def step(dh, dm):
            hh, mm = (h, m) if h is not None else (0, 0)
            if h is not None:
                hh, mm = (hh + dh) % 24, DP.step_minute(mm, dm) if dm else mm
            self._set(data, fkey, f"{hh:02d}:{mm:02d}")
        self._stepper((box[0], box[1], mid - 5, box[3]), "--" if h is None else f"{h:02d}",
                      lambda d: step(d, 0), f"sh|{key}|h")
        self.p.text(mid, (box[1] + box[3]) / 2, ":", 10, "semi", anchor="center")
        self._stepper((mid + 5, box[1], box[2], box[3]), "--" if m is None else f"{m:02d}",
                      lambda d: step(0, d), f"sh|{key}|m")

    def _open(self, kind, data, key, box, field=None):
        if self.popup and self.popup["data"] is data and self.popup["key"] == key:
            return self._close()
        ym = (dt.date.today().year, dt.date.today().month)
        if kind == "date":
            try:
                d = dt.date.fromisoformat(str(get(data, key) or "").strip())
                ym = (d.year, d.month)
            except ValueError:
                pass
        self.page.cv.focus_set()
        self.popup = {"kind": kind, "data": data, "key": key, "box": box, "ym": ym, "field": field}
        self.page.redraw_later()

    def close_popup(self):
        self._close()

    def _close(self):
        self.popup = None
        self.page.redraw_later()

    def _popup(self, w, h):
        """The open picker, drawn over the sheet next to its field; a click outside closes it."""
        p, page, pp = self.p, self.page, self.popup
        page.hits.append(((0, 0, w, h), self._close, None))
        bx0, by0, bx1, by1 = pp["box"]
        if pp["kind"] == "date":
            pw, ph = 7 * 36 + 24, 52 + 26 + 6 * 34 + 14
        else:
            n = len(self._ends(pp))
            pw, ph = 7 * 40 + 12 + 2 * 66 + 30 + 40, 20 + (n + 1) * 40 + 52
        x0 = max(160, min(bx0, w - 70 - pw))
        y0 = by1 + 6 if by1 + 6 + ph < h - 20 else max(20, by0 - 6 - ph)
        panel = (x0, y0, x0 + pw, y0 + ph)
        # Tk fields under the picker would cover it: they are hidden while it is open
        page.widgets[:] = [(wd, b) for wd, b in page.widgets
                           if b[2] < panel[0] or b[0] > panel[2] or b[3] < panel[1] or b[1] > panel[3]]
        # so are the texts and icons drawn under it (Tk draws them over the picture, so over the panel too)
        K = p.K
        px0, py0, px1, py1 = K(panel[0]) - 4, K(panel[1]) - 4, K(panel[2]) + 4, K(panel[3]) + 4
        def covered(t) -> bool:
            x, y, s, font, _fill, anchor, width = t[:7]
            size = font[1]
            tw = K(width) if width else K(p.tw(str(s).split("\n")[0], size, "semi"))
            th = K(size * 1.8) * max(1, str(s).count("\n") + 1)
            a = str(anchor)
            tx0 = x - tw if a in ("e", "ne", "se") else x - tw / 2 if a in ("center", "n", "s") else x
            ty0 = y - th / 2 if a in ("w", "e", "center") else y - th if a in ("s", "sw", "se") else y
            return tx0 < px1 and px0 < tx0 + tw and ty0 < py1 and py0 < ty0 + th
        p.texts[:] = [t for t in p.texts if not covered(t)]
        p.icons[:] = [t for t in p.icons if not (px0 <= t[0] <= px1 and py0 <= t[1] <= py1)]
        p.glass(panel, 14, tint=(20, 15, 50, 245))
        p.outline(panel, 14, (255, 255, 255, 60), 1)
        page.hits.append((panel, lambda: None, None))
        (self._month if pp["kind"] == "date" else self._weektimes)(pp, panel)

    def _month(self, pp, panel):
        p, page = self.p, self.page
        x0, y0, x1, _ = panel
        y, m = pp["ym"]

        def nav(d):
            pp["ym"] = DP.add_months(*pp["ym"], d)
            page.redraw_later()
        p.text((x0 + x1) / 2, y0 + 24, f"{month_name(m)} {y}", 11, "semi", anchor="center")
        for d, ic, bx in ((-1, "left", x0 + 22), (1, "right", x1 - 22)):
            p.icon(bx, y0 + 24, ic, 8, WHITE)
            page.hits.append(((bx - 16, y0 + 8, bx + 16, y0 + 40), lambda d=d: nav(d), f"sh-pop-nav|{d}"))
        self.wheels.append((panel, lambda d: nav(-d)))
        gx, gy = x0 + 12, y0 + 52
        for i in range(7):
            p.text(gx + i * 36 + 18, gy + 8, page.fit(weekday_short(i), 8, "semi", 34), 8, "semi",
                   fill=GOLD_HEX if i >= 5 else FAINT, anchor="center")
        gy += 26
        try:
            chosen = dt.date.fromisoformat(str(get(pp["data"], pp["key"]) or "").strip())
        except ValueError:
            chosen = None
        today = dt.date.today()
        for r, week in enumerate(DP.month_rows(y, m)):
            for i, day in enumerate(week):
                if not day:
                    continue
                d = dt.date(y, m, day)
                cx, cy = gx + i * 36 + 18, gy + r * 34 + 15
                if d == chosen:
                    p.circle(cx, cy, 30, YELLOW + (255,))
                elif d == today:
                    p.outline((cx - 15, cy - 15, cx + 15, cy + 15), 15, YELLOW + (200,), 1)
                p.text(cx, cy, str(day), 10, "semi" if d == chosen else "", fill="#1c1a12" if d == chosen else WHITE,
                       anchor="center")

                def pick(d=d):
                    self._set(pp["data"], pp["key"], d.isoformat())
                    self._close()
                page.hits.append(((cx - 17, cy - 16, cx + 17, cy + 16), pick, f"sh-pop-day|{d}"))

    @staticmethod
    def _week_label(e: str) -> str:
        """One stored "Wed 18:00" as shown: the weekday translated."""
        day, _sp, hm = e.strip().partition(" ")
        names = [n.lower() for n in DP.WEEKDAY_NAMES]
        return f"{weekday_short(names.index(day[:3].lower()))} {hm}".strip() if day[:3].lower() in names else e.strip()

    @staticmethod
    def _ends(pp) -> list[list[int]]:
        """The field's "Wed 18:00, Sun 18:00" as [[weekday, hour, minute]] (what can't be read is dropped)."""
        out = []
        for e in str(get(pp["data"], pp["key"]) or "").split(","):
            day, _, hm = e.strip().partition(" ")
            try:
                wd = [n.lower() for n in DP.WEEKDAY_NAMES].index(day[:3].lower())
                hh, _, mm = (hm or "0:00").partition(":")
                out.append([wd, int(hh) % 24, int(mm or 0) % 60])
            except ValueError:
                continue
        return out

    def _weektimes(self, pp, panel):
        """One line per time it ends: the 7 weekdays (one lit), hour ‹ › : minute ‹ ›, ✕; then + Add, Done."""
        p, page = self.p, self.page
        x0, y0, x1, y1 = panel
        ends = self._ends(pp)
        f = pp.get("field")
        empty_ok = bool(f and "empty" in f.options)            # the last time can go too (empty = the default)

        def store():
            put(pp["data"], pp["key"], ", ".join(f"{DP.WEEKDAY_NAMES[d]} {h:02d}:{m:02d}" for d, h, m in ends))
            page.redraw_later()
        title = f.label.upper() if f else _("THE ROUND ENDS ON")
        p.text(x0 + 14, y0 + 12, page.fit(title, 8, "semi", x1 - x0 - 28), 8, "semi", fill=GOLD_HEX)
        y = y0 + 32
        for i, e in enumerate(ends):
            x = x0 + 12
            for wd, name in enumerate(DP.WEEKDAY_NAMES):
                b = (x, y, x + 36, y + 30)
                if wd == e[0]:
                    p.pill(b, YELLOW + (255,))
                else:
                    p.glass(b, 15, tint=(255, 255, 255, 18))
                p.text((b[0] + b[2]) / 2, y + 15, page.fit(weekday_short(wd), 9, "semi", 34), 9, "semi",
                       fill="#1c1a12" if wd == e[0] else DIM, anchor="center")
                page.hits.append((b, lambda e=e, wd=wd: (e.__setitem__(0, wd), store()), f"sh-pop-wd|{i}|{wd}"))
                x += 40
            x += 8

            def sh(d, e=e):
                e[1] = (e[1] + d) % 24
                store()

            def sm(d, e=e):
                e[2] = DP.step_minute(e[2], d)
                store()
            self._stepper((x, y, x + 62, y + 30), f"{e[1]:02d}", sh, f"sh-pop-h|{i}")
            p.text(x + 66, y + 15, ":", 10, "semi", anchor="center")
            self._stepper((x + 70, y, x + 132, y + 30), f"{e[2]:02d}", sm, f"sh-pop-m|{i}")
            if len(ends) > 1 or empty_ok:
                self._x(x + 152, y + 15, lambda i=i: (ends.pop(i), store()), f"sh-pop-del|{i}")
            y += 40
        add = page.fit("+  " + _("Add a time"), 9, "semi", x1 - x0 - 24 - 28)
        self._button((x0 + 12, y, x0 + 12 + p.tw(add, 9, "semi") + 28, y + 28), add,
                     lambda: (ends.append(list(ends[-1]) if ends else [6, 22, 0]), store()), "sh-pop-add", size=9)
        done = page.fit(_("Done"), 10, "semi", 140)
        dw = 36 + p.tw(done, 10, "semi")
        db = (x1 - 12 - dw, y1 - 42, x1 - 12, y1 - 12)
        p.pill(db, YELLOW + (255,))
        p.text((db[0] + db[2]) / 2, (db[1] + db[3]) / 2, done, 10, "semi", fill="#1c1a12", anchor="center")
        page.hits.append((db, self._close, "sh-pop-done"))
        if not ends and not empty_ok:
            ends.append([6, 22, 0])
            store()

    def _entry(self, key, box, value, apply):
        page = self.page
        got = self.entries.get(key)
        if got is None:
            frame = tk.Frame(page.cv, bg=FIELD_BG, highlightthickness=1, highlightbackground=FIELD_EDGE,
                             highlightcolor=FIELD_FOCUS)
            e = tk.Entry(frame, bg=FIELD_BG, fg=WHITE, insertbackground=WHITE, relief="flat", bd=0,
                         font=("Segoe UI", 10), highlightthickness=0, selectbackground="#5a4ea0",
                         selectforeground=WHITE)
            e.pack(fill="both", expand=True, padx=round(6 * page.k))
            e.frame = frame
            e._shown = None
            e.bind("<KeyRelease>", lambda ev, k=key: self._commit(k), add="+")
            e.bind("<FocusOut>", lambda ev, k=key: self._commit(k, final=True), add="+")
            e.bind("<Return>", lambda ev: page.cv.focus_set())
            got = [e, apply]
            self.entries[key] = got
        e = got[0]
        got[1] = apply
        try:
            focused = page.focus_get() is e
        except (tk.TclError, KeyError):
            focused = False
        if not focused and e._shown != value:
            e.delete(0, "end")
            e.insert(0, value)
            e._shown = value
        page.widgets.append((e.frame, box))

    def _commit(self, key, final=False):
        e, apply = self.entries[key]
        text = e.get()
        try:
            apply(text)
            e._shown = text
            e.frame.configure(highlightbackground=FIELD_EDGE)
            if final:
                self.page.redraw_later()
        except ValueError:
            e.frame.configure(highlightbackground="#ff6b81")      # not a number / time: red rim, not saved

    # ------------------------------------------------------------ edits
    def _set(self, data, key, value):
        put(data, key, value)
        self.page.redraw_later()

    def _move(self, rows, i, d):
        rows[i], rows[i + d] = rows[i + d], rows[i]
        self.page.redraw_later()

    def _remove(self, rows, i):
        del rows[i]
        self.page.redraw_later()

    def _append(self, rows, new):
        rows.append(copy.deepcopy(new))
        self.page.redraw_later()

    def _add(self, g: Rows):
        g.rows.append(copy.deepcopy(g.new))
        self.scroll = self.max_scroll + 200
        self.page.redraw_later()

    def wheel(self, d, x=None, y=None):
        """The wheel: steps the picker / stepper under (x, y) (page units) if there is one, else scrolls
        (and closes an open picker, which would be left behind its field)."""
        if x is not None:
            for (x0, y0, x1, y1), fn in reversed(getattr(self, "wheels", [])):
                if x0 <= x <= x1 and y0 <= y <= y1:
                    return fn(1 if d > 0 else -1)
        if self.popup:
            self.popup = None
        self.scroll = max(0.0, min(self.max_scroll, self.scroll - d / 120 * 60))
        self.page.redraw_later()

    def do_save(self):
        self.page.cv.focus_set()              # the field being typed in commits first
        self.page.update_idletasks()
        try:
            self.save_fn()
        except (ValueError, OSError) as e:
            self.error = str(e)
            self.page.redraw_later()
            return
        except Exception as e:                 # never a silent Save (pythonw has no console)
            import traceback
            traceback.print_exc()
            self.error = _("Not saved: {error}").format(error=f"{type(e).__name__}: {e}")
            self.page.redraw_later()
            return
        self.page.close_sheet(saved=True)
