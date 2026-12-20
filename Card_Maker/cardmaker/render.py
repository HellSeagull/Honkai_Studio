"""Draws the character card with Pillow (was HTML + CSS + html-to-image in the web app).

Coordinates are the card's own CSS pixels (Showcase 1500 x 616, Default 1200 x 600); `scale` multiplies them,
so the same code draws the small preview and the 2560 / 3840 px export. Video Maker's charsheet.py reads the
Showcase layout from these same positions: keep them if you change the look.
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from . import data as D

SIZES = {"showcase": (1500, 616), "default": (1200, 600)}
FONT_DIR = Path(r"C:\Windows\Fonts")
FONTS = {"": "segoeui.ttf", "semi": "seguisb.ttf", "bold": "segoeuib.ttf", "serif": "timesbd.ttf",
         "sym": "seguisym.ttf"}
GOLD_STAR = (245, 201, 106)
# Texts drawn on the card follow the card's data language (db.lang, like data.TRAILBLAZER), not the interface
# language: the card is a picture for the video, with names and stats in that language. Missing = English.
CARD_TEXTS = {"fr": {"No light cone": "Aucun cône de lumière",
                     "Character {id} is not in the local data. Run update-data.bat.":
                         "Personnage {id} absent des données locales. Lancez update-data.bat."}}


def card_text(db: D.DB, text: str) -> str:
    return CARD_TEXTS.get(getattr(db, "lang", "en"), {}).get(text, text)
SS = 2                                         # supersampling of round shapes


@lru_cache(maxsize=256)
def font(size: float, weight: str = "") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / FONTS.get(weight, FONTS[""])), max(1, round(size)))


@lru_cache(maxsize=4096)
def has_glyph(weight: str, ch: str) -> bool:
    """False when the font of that weight draws ch as its empty box (e.g. the ★ of "Aeon ★ Aha")."""
    if ch.isspace() or ord(ch) < 0x2000:
        return True
    f = font(48, weight)
    blank = f.getmask("\uffff")                     # a code point no font has: the "missing" box
    m = f.getmask(ch)
    return not (m.size == blank.size and bytes(m) == bytes(blank))


def runs(s: str, weight: str) -> list[tuple[str, str]]:
    """s cut into (text, weight) pieces: characters the font lacks are drawn with Segoe UI Symbol."""
    out: list[tuple[str, str]] = []
    for ch in s:
        w = weight if weight == "sym" or has_glyph(weight, ch) else "sym"
        if out and out[-1][1] == w:
            out[-1] = (out[-1][0] + ch, w)
        else:
            out.append((ch, w))
    return out


@lru_cache(maxsize=64)
def _load(path: str) -> Image.Image | None:
    try:
        return Image.open(path).convert("RGBA")
    except (OSError, ValueError):
        return None


def picture(rel: str | None) -> Image.Image | None:
    p = D.res_path(rel)
    return _load(str(p)) if p else None


_sized: dict = {}


def sized(rel, w: int, h: int, cover=True) -> Image.Image | None:
    """The picture scaled to w x h (cover: cropped to fill; else stretched to fit inside, centred)."""
    key = (rel, w, h, cover)
    if key in _sized:
        return _sized[key]
    im = picture(rel)
    if im is None or w < 1 or h < 1:
        return None
    if cover:
        s = max(w / im.width, h / im.height)
        r = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
        x0, y0 = (r.width - w) // 2, (r.height - h) // 2
        out = r.crop((x0, y0, x0 + w, y0 + h))
    else:
        out = im.resize((w, h), Image.LANCZOS)
    if len(_sized) > 600:
        _sized.clear()
    _sized[key] = out
    return out


def hexrgb(h: str) -> tuple:
    h = (h or "#888888").lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t):
    """t of colour a, 1 - t of colour b (CSS color-mix)."""
    return tuple(round(a[i] * t + b[i] * (1 - t)) for i in range(3))


class Cv:
    """Drawing in CSS pixels on an RGBA picture of the card's size times `s`."""

    def __init__(self, w, h, s):
        self.s = s
        self.img = Image.new("RGBA", (max(1, round(w * s)), max(1, round(h * s))), (0, 0, 0, 0))

    def K(self, v) -> int:
        return round(v * self.s)

    # ---- shapes
    def layer(self, im: Image.Image, x, y, opacity=1.0):
        if im is None:
            return
        if opacity < 1:
            im = im.copy()
            im.putalpha(im.getchannel("A").point(lambda v: round(v * opacity)))
        self.img.alpha_composite(im, (self.K(x), self.K(y))) if self.K(x) >= 0 and self.K(y) >= 0 else \
            self.paste_clipped(im, self.K(x), self.K(y))

    def paste_clipped(self, im, px, py):
        x0, y0 = max(0, -px), max(0, -py)
        if x0 >= im.width or y0 >= im.height:
            return
        self.img.alpha_composite(im.crop((x0, y0, im.width, im.height)), (max(0, px), max(0, py)))

    def shape(self, w, h, draw_fn) -> Image.Image:
        """A supersampled mask (L) of size w x h CSS px, drawn by draw_fn(ImageDraw, k)."""
        W, H = max(1, self.K(w)), max(1, self.K(h))
        m = Image.new("L", (W * SS, H * SS), 0)
        draw_fn(ImageDraw.Draw(m), self.s * SS)
        return m.resize((W, H), Image.LANCZOS)

    def rrect(self, box, r, fill, outline=None, width=1.0):
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        if w <= 0 or h <= 0:
            return
        if fill is not None:
            m = self.shape(w, h, lambda d, k: d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), r * k, fill=255))
            self.fill_mask(m, x0, y0, fill)
        if outline is not None:
            m = self.shape(w, h, lambda d, k: d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), r * k, outline=255,
                                                                  width=max(1, round(width * k))))
            self.fill_mask(m, x0, y0, outline)

    def circle(self, cx, cy, d, fill=None, outline=None, width=1.0):
        self.rrect((cx - d / 2, cy - d / 2, cx + d / 2, cy + d / 2), d / 2, fill, outline, width)

    def fill_mask(self, m: Image.Image, x, y, color):
        c = color if len(color) == 4 else tuple(color) + (255,)
        lay = Image.new("RGBA", m.size, c[:3] + (0,))
        lay.putalpha(m.point(lambda v: v * c[3] // 255))
        self.layer(lay, x, y)

    def round_pic(self, rel, cx, cy, d, opacity=1.0, inset=0.0):
        im = sized(rel, max(1, self.K(d - 2 * inset)), max(1, self.K(d - 2 * inset)), cover=False)
        if im is None:
            return
        dd = d - 2 * inset
        m = self.shape(dd, dd, lambda dr, k: dr.ellipse((0, 0, dd * k - 1, dd * k - 1), fill=255))
        im = im.copy()
        im.putalpha(Image.fromarray((np.asarray(im.getchannel("A"), dtype=np.uint16) *
                                     np.asarray(m, dtype=np.uint16) * opacity / 255).astype(np.uint8)))
        self.layer(im, cx - dd / 2, cy - dd / 2)

    def pic(self, rel, box, cover=True, radius=0.0, opacity=1.0):
        x0, y0, x1, y1 = box
        w, h = x1 - x0, y1 - y0
        im = sized(rel, max(1, self.K(w)), max(1, self.K(h)), cover)
        if im is None:
            return
        if radius or opacity < 1:
            im = im.copy()
            a = np.asarray(im.getchannel("A"), dtype=np.float32) * opacity
            if radius:
                m = self.shape(w, h, lambda d, k: d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius * k, fill=255))
                a = a * (np.asarray(m, dtype=np.float32) / 255)
            im.putalpha(Image.fromarray(a.astype(np.uint8)))
        self.layer(im, x0, y0)

    def glow(self, cx, cy, d, color, blur):
        pad = blur * 2
        size = d + 2 * pad
        m = self.shape(size, size, lambda dr, k: dr.ellipse((pad * k, pad * k, (pad + d) * k, (pad + d) * k), fill=255))
        m = m.filter(ImageFilter.GaussianBlur(self.K(blur) / 2))
        self.fill_mask(m, cx - size / 2, cy - size / 2, color)

    # ---- text
    def tw(self, s, size, weight="") -> float:
        return sum(font(size * self.s, w).getlength(t) for t, w in runs(s, weight)) / self.s

    def text(self, x, y, s, size, weight="", fill=(242, 242, 246), anchor="la", opacity=1.0, shadow=None, stroke=0.0):
        if not s:
            return
        parts = runs(s, weight)
        if len(parts) > 1:                 # a character the font lacks: each piece in its own font, side by side
            total = self.tw(s, size, weight)
            x0 = x - total * {"l": 0, "m": 0.5, "r": 1}.get(anchor[0], 0)
            for t, w in parts:
                self.text(x0, y, t, size, w, fill, "l" + anchor[1], opacity, shadow, stroke)
                x0 += self.tw(t, size, w)
            return
        weight = parts[0][1]
        f = font(size * self.s, weight)
        if stroke:                     # a thin dark rim (keeps small gold stars apart from bright art)
            ImageDraw.Draw(self.img).text((self.K(x), self.K(y)), s, font=f, fill=(0, 0, 0, 150), anchor=anchor,
                                          stroke_width=max(1, self.K(stroke)), stroke_fill=(0, 0, 0, 150))
        col = tuple(fill[:3]) + (round(255 * opacity * (fill[3] / 255 if len(fill) == 4 else 1)),)
        if shadow:
            sh = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
            ImageDraw.Draw(sh).text((self.K(x), self.K(y + shadow[0])), s, font=f, fill=(0, 0, 0, shadow[1]), anchor=anchor)
            self.img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(self.K(shadow[2]))))
        if col[3] < 255:
            lay = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
            ImageDraw.Draw(lay).text((self.K(x), self.K(y)), s, font=f, fill=col, anchor=anchor)
            self.img.alpha_composite(lay)
        else:
            ImageDraw.Draw(self.img).text((self.K(x), self.K(y)), s, font=f, fill=col, anchor=anchor)

    def wrap(self, s, size, weight, width) -> list[str]:
        words, lines, cur = s.split(), [], ""
        for w in words:
            t = (cur + " " + w).strip()
            if cur and self.tw(t, size, weight) > width:
                lines.append(cur)
                cur = w
            else:
                cur = t
        return lines + ([cur] if cur else [])

    # ---- gradients (numpy, at pixel size)
    def grid(self, box):
        x0, y0, x1, y1 = (self.K(v) for v in box)
        ys, xs = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        return (xs + 0.5) / self.s, (ys + 0.5) / self.s, (x0, y0)

    def put(self, rgb, alpha, at):
        a = np.clip(alpha, 0, 1)
        arr = np.dstack([np.broadcast_to(np.array(rgb[i], np.float32), a.shape) if np.ndim(rgb[i]) == 0 else rgb[i]
                         for i in range(3)] + [a * 255]).astype(np.uint8)
        self.img.alpha_composite(Image.fromarray(arr, "RGBA"), at)


def stops(t, colors):
    """Linear gradient: t (array) through [(pos, (r, g, b, a))] -> r, g, b, a arrays (a 0-1)."""
    out = []
    pos = [p for p, _ in colors]
    for ch in range(4):
        vals = [c[ch] if ch < 3 else c[3] for _, c in colors]
        out.append(np.interp(t, pos, vals))
    return out


def linear(cv: Cv, box, angle, colors):
    xs, ys, at = cv.grid(box)
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    a = math.radians(angle)
    dx, dy = math.sin(a), -math.cos(a)
    L = abs(w * dx) + abs(h * dy)                        # CSS gradient line length
    t = ((xs - x0 - w / 2) * dx + (ys - y0 - h / 2) * dy) / L + 0.5
    r, g, b, al = stops(t, colors)
    cv.put((r, g, b), al, at)


def radial(cv: Cv, box, cx, cy, rx, ry, colors):
    xs, ys, at = cv.grid(box)
    t = np.sqrt(((xs - cx) / rx) ** 2 + ((ys - cy) / ry) ** 2)
    r, g, b, al = stops(t, colors)
    cv.put((r, g, b), al, at)


def stars(n: int) -> str:
    return "★" * int(n or 0)


ROMAN = ["I", "II", "III", "IV", "V"]


# ================================================================ the card

def render(db: D.DB, b: dict, meta: dict, o: dict, scale: float = 1.0) -> Image.Image:
    style = o.get("style") if o.get("style") in SIZES else "showcase"
    W, H = SIZES[style]
    cv = Cv(W, H, scale)
    ch = db.characters.get(b["charId"])
    if not ch:
        cv.rrect((0, 0, W, H), 18, (20, 24, 40, 255))
        cv.text(W / 2, H / 2, card_text(db, "Character {id} is not in the local data. Run update-data.bat.").format(
            id=b['charId']), 20,
                fill=(200, 200, 210), anchor="mm")
        return cv.img
    st = D.compute_stats(db, b)
    el = db.elements.get(ch["element"], {})
    elc = hexrgb(el.get("color"))
    (showcase if style == "showcase" else default)(cv, db, b, meta, o, ch, st, el, elc)
    # rounded card corners
    r = 18 if style == "showcase" else 16
    m = cv.shape(W, H, lambda d, k: d.rounded_rectangle((0, 0, W * k - 1, H * k - 1), r * k, fill=255))
    a = np.minimum(np.asarray(cv.img.getchannel("A")), np.asarray(m))
    cv.img.putalpha(Image.fromarray(a))
    return cv.img


def blurred_backdrop(cv: Cv, rel, W, H, opacity):
    """The character art, blurred and faint, behind everything (cached per size)."""
    key = ("bg", rel, cv.K(W), cv.K(H))
    im = _sized.get(key)
    if im is None:
        src = picture(rel)
        if src is None:
            return
        small_w, small_h = max(1, round((W + 80) / 4)), max(1, round((H + 80) / 4))
        s = max(small_w / src.width, small_h / src.height)
        sm = src.resize((max(1, round(src.width * s)), max(1, round(src.height * s))), Image.LANCZOS)
        sm = sm.crop(((sm.width - small_w) // 2, (sm.height - small_h) // 2,
                      (sm.width - small_w) // 2 + small_w, (sm.height - small_h) // 2 + small_h))
        sm = ImageEnhance.Color(sm).enhance(1.2).filter(ImageFilter.GaussianBlur(10))
        im = sm.resize((cv.K(W + 80), cv.K(H + 80)), Image.BILINEAR)
        _sized[key] = im
    cv.layer(im, -40, -40, opacity)


def portrait(cv: Cv, rel, clip, cx, top, height, zoom):
    """The art at `height` (times zoom, around its top centre), clipped to the column."""
    src = picture(rel)
    if src is None:
        return
    h = height * zoom
    w = h * src.width / src.height
    x0, y0, x1, y1 = clip
    left = cx - w / 2
    # crop the part inside the clip first, then scale only that (fast at 4K)
    sx = src.width / w
    cl, ct = max(x0, left), max(y0, top)
    cr, cb = min(x1, left + w), min(y1, top + h)
    if cr <= cl or cb <= ct:
        return
    part = src.crop((round((cl - left) * sx), round((ct - top) * sx), round((cr - left) * sx), round((cb - top) * sx)))
    part = part.resize((max(1, cv.K(cr) - cv.K(cl)), max(1, cv.K(cb) - cv.K(ct))), Image.LANCZOS)
    cv.layer(part, cl, ct)


def eidolon_circle(cv, db, rid, cx, cy, d, on, elc, style):
    r = db.character_ranks.get(rid, {})
    if style == "showcase":
        if on:
            cv.glow(cx, cy, d, mix(elc, (255, 255, 255), 0.8) + (200,), 10)
        cv.circle(cx, cy, d, (10, 14, 28, round(178 * (1 if on else 0.4))))
        cv.round_pic(r.get("icon"), cx, cy, d, opacity=1 if on else 0.4)
        cv.circle(cx, cy, d, None, (255, 255, 255, 255) if on else (255, 255, 255, round(89 * 0.4)), 1.5)
    else:
        if on:
            cv.glow(cx, cy, d, elc + (210,), 8)
        cv.circle(cx, cy, d, (0, 0, 0, round(140 * (1 if on else 0.35))))
        cv.round_pic(r.get("icon"), cx, cy, d, opacity=1 if on else 0.35)
        cv.circle(cx, cy, d, None, elc + (255,) if on else (255, 255, 255, round(64 * 0.35)), 1)


def showcase(cv: Cv, db, b, meta, o, ch, st, el, elc):
    W, H = 1500, 616
    WHITE = (242, 242, 246)
    # background: 160deg #1b2440 -> #141a2e 45% -> #0f1322, element glow at the top left
    linear(cv, (0, 0, W, H), 160, [(0, (27, 36, 64, 1)), (0.45, (20, 26, 46, 1)), (1, (15, 19, 34, 1))])
    radial(cv, (0, 0, W, H), 450, 0, 1485, 871, [(0, elc + (0.30,)), (0.6, elc + (0,)), (10, elc + (0,))])
    blurred_backdrop(cv, ch.get("portrait"), W, H, 0.22)

    # art column 0-300
    zoom, offx, offy = float(o.get("zoom", 1)), float(o.get("offX", 0)), float(o.get("offY", 0))
    portrait(cv, ch.get("portrait"), (0, 0, 300, H), 150 + offx, offy, H, zoom)
    linear(cv, (0, 0, 300, H), 90, [(0, (20, 26, 46, 0)), (0.62, (20, 26, 46, 0)), (1, (20, 26, 46, 1))])
    linear(cv, (0, 0, 300, H), 0, [(0, (10, 12, 22, 0.75)), (0.30, (10, 12, 22, 0)), (1, (10, 12, 22, 0))])
    if o.get("showPlayer", True) and (meta.get("nickname") or meta.get("uid")):
        y = H - 12
        if meta.get("uid"):
            cv.text(14, y, str(meta["uid"]), 13, fill=WHITE, anchor="ld", opacity=0.75, shadow=(1, 255, 2))
            y -= 17
        if meta.get("nickname"):
            cv.text(14, y, meta["nickname"], 15, fill=WHITE, anchor="ld", shadow=(1, 255, 2))

    # eidolons 300-358
    ranks = ch["ranks"]
    total = len(ranks) * 46 + (len(ranks) - 1) * 12
    y = (H - total) / 2 + 23
    for i, rid in enumerate(ranks):
        eidolon_circle(cv, db, rid, 329, y, 46, i < b.get("eidolon", 0), elc, "showcase")
        y += 58

    # middle 358-730
    x, y = 376, 22
    cv.text(x, y + 22, ch["name"], 40 if cv.tw(ch["name"], 40, "semi") <= 344 else 40 * 344 / cv.tw(ch["name"], 40, "semi"),
            "semi", fill=WHITE, anchor="lm")
    y += 44 + 4
    lv = f"Lv. {b['level']}"
    cv.text(x, y + 14, lv, 20, fill=WHITE, anchor="lm")
    xx = x + cv.tw(lv, 20)
    cap = f"/{D.max_level(b['promotion'])}"
    cv.text(xx, y + 15, cap, 16.7, fill=WHITE, anchor="lm", opacity=0.55)
    xx += cv.tw(cap, 16.7) + 4 + 8
    cv.pic(el.get("icon"), (xx, y, xx + 28, y + 28), cover=False)
    path = db.paths.get(ch["path"], {})
    cv.pic(path.get("icon"), (xx + 36, y, xx + 64, y + 28), cover=False)
    y += 28 + 2
    if o.get("subtitle"):
        cv.text(x, y + 10, o["subtitle"], 14, fill=WHITE, anchor="lm", opacity=0.8)
        y += 19
    y += 8
    rows, extra = D.trace_rows(db, b)
    allrows = [("row", r) for r in rows] + ([("extra", extra)] if extra else [])
    tree_h = 330
    gap = (tree_h - len(allrows) * 48) / (len(allrows) + 1) if allrows else 0
    ty = y + gap
    traces = b.get("traces") or {}
    for kind, row in allrows:
        cy = ty + 24
        if kind == "row":
            skill, chain = row
            sx = skill_badge(cv, db, skill, x + 24, cy)
            nx = x + 48
            for t in chain:
                cv.rrect((nx, cy - 1, nx + 12, cy + 1), 0, (255, 255, 255, 89))
                nx += 12
                on = bool(traces.get(t["id"]))
                stat = D.is_stat_node(t)
                d = 30 if stat else 40
                icon = db.prop(t["levels"][0]["properties"][0]["type"]).get("icon") if stat else t.get("icon")
                op = 1 if on else 0.35
                cv.circle(nx + d / 2, cy, d, (10, 14, 28, round(191 * op)))
                cv.round_pic(icon, nx + d / 2, cy, d, opacity=op, inset=5.5 if stat else 1.5)
                cv.circle(nx + d / 2, cy, d, None, (255, 255, 255, round((191 if on else 77) * op)), 1.5)
                nx += d
        else:
            sx = x
            for s in row:
                skill_badge(cv, db, s, sx + 24, cy)
                sx += 58
        ty += 48 + gap
    y += tree_h + 12

    lcb = b.get("lightCone")
    lc = lcb and db.light_cones.get(lcb["id"])
    if lc:
        # art 96 x 134, its info centred beside it
        cv.rrect((x + 2, y + 6, x + 98, y + 140), 6, (0, 0, 0, 70))
        cv.pic(lc.get("portrait") or lc.get("icon"), (x, y, x + 96, y + 134), cover=True, radius=6)
        for k in range(int(lc.get("rarity") or 0)):    # one ★ every 10 px (11 px font + 1 px spacing, as before)
            cv.text(x + 4 + 10 * k, y + 2, "★", 11, "sym", fill=GOLD_STAR, shadow=(1, 255, 1.5), stroke=0.7)
        ix, iw = x + 96 + 14, 344 - 96 - 14
        name_lines = cv.wrap(lc["name"], 20, "", iw)
        info_h = len(name_lines) * 24 + 6 + 22 + 6 + 2 * 26
        iy = y + (134 - info_h) / 2
        for ln in name_lines:
            cv.text(ix, iy + 12, ln, 20, fill=WHITE, anchor="lm")
            iy += 24
        iy += 6
        rom = ROMAN[lcb["rank"] - 1] if 0 < lcb["rank"] <= 5 else str(lcb["rank"])
        bw = cv.tw(rom, 13, "serif") + 10
        cv.rrect((ix, iy + 2, ix + bw, iy + 20), 4, (201, 168, 106, 255))
        cv.text(ix + bw / 2, iy + 11, rom, 13, "serif", fill=(26, 26, 26), anchor="mm")
        t1 = f"Lv. {lcb['level']}"
        cv.text(ix + bw + 8, iy + 11, t1, 16, fill=WHITE, anchor="lm")
        cv.text(ix + bw + 8 + cv.tw(t1, 16), iy + 12, f"/{D.max_level(lcb['promotion'])}", 13.3, fill=WHITE,
                anchor="lm", opacity=0.55)
        iy += 22 + 6
        lps = db.light_cone_promotions.get(lc["id"], {}).get("values", [])
        lp = lps[lcb["promotion"]] if 0 <= lcb["promotion"] < len(lps) else None
        chips = [(t, math.floor(D.lvl_value(lp[k], lcb["level"])) if lp else 0)
                 for t, k in (("MaxHP", "hp"), ("Attack", "atk"), ("Defence", "def"))]
        cxp, cyp = ix, iy
        for t, v in chips:
            w = 4 + 18 + 4 + cv.tw(str(v), 14) + 9
            if cxp + w > ix + iw:
                cxp, cyp = ix, cyp + 26
            cv.rrect((cxp, cyp, cxp + w, cyp + 22), 11, (0, 0, 0, 77))
            cv.pic(db.prop(t).get("icon"), (cxp + 4, cyp + 2, cxp + 22, cyp + 20), cover=False)
            cv.text(cxp + 26, cyp + 11, str(v), 14, fill=WHITE, anchor="lm")
            cxp += w + 8
    else:
        cv.text(x, y + 65, card_text(db, "No light cone"), 16, fill=WHITE, anchor="lm", opacity=0.6)

    # stats 730-1060
    sx0, sx1 = 736, 1042
    srows = []
    for r in st["rows"]:
        small = ""
        split = st["official"] and (b.get("officialSplit") or {}).get(r["field"])
        if split and split[1] > 0:
            small = f"{fmt_num(split[0])} + {fmt_num(split[1])}"
        elif r["base"] is not None and r["bonus"] >= 0.5:
            small = f"{math.floor(r['base'])} + {math.floor(r['bonus'])}"
        elif r["field"] in st["critBase"] and r["value"] - st["critBase"][r["field"]] > 1e-6:
            small = "+" + D.fmt_stat(r["value"] - st["critBase"][r["field"]], True)
        val = D.fmt_row_value(r, st)
        vw = max(cv.tw(val, 19, "semi"), cv.tw(small, 11) if small else 0)
        name_lines = cv.wrap(r["name"], 17, "", sx1 - sx0 - 8 - 26 - 20 - vw)
        h = max(42, 6 + max(len(name_lines) * 19.5, 25 + (15 if small else 0))) + 1
        srows.append((r, val, small, name_lines, h))
    total = sum(h for *_, h in srows) - 1
    y = 22 + (H - 40 - total) / 2
    for i, (r, val, small, name_lines, h) in enumerate(srows):
        cy = y + (h - 1) / 2
        cv.pic(r["icon"], (sx0 + 4, cy - 13, sx0 + 30, cy + 13), cover=False)
        ny = cy - len(name_lines) * 19.5 / 2
        for ln in name_lines:
            cv.text(sx0 + 40, ny + 10, ln, 17, fill=WHITE, anchor="lm")
            ny += 19.5
        if small:
            cv.text(sx1 - 4, cy - 7, val, 19, "semi", fill=WHITE, anchor="rm")
            cv.text(sx1 - 4, cy + 13, small, 11, fill=WHITE, anchor="rm", opacity=0.6)
        else:
            cv.text(sx1 - 4, cy, val, 19, "semi", fill=WHITE, anchor="rm")
        if i < len(srows) - 1:
            cv.rrect((sx0, y + h - 1, sx1, y + h), 0, (255, 255, 255, 18))
        y += h

    # relics 1060-1500
    rx0, rx1 = 1066, 1484
    y = 14
    relics = b.get("relics") or [None] * 6
    for i in range(4):
        relic_row(cv, db, relics[i] if i < len(relics) else None, i, rx0, rx1, y, o)
        y += 85
    lines = [s for s in st["sets"] if int(s["id"]) < 300] + [s for s in st["sets"] if int(s["id"]) >= 300]
    y += 3
    for s in lines:
        cy = y + 9.5
        n = str(s["pieces"])
        cv.rrect((rx0 + 2, cy - 8, rx0 + 22, cy + 8), 4, (255, 255, 255, 31))
        cv.text(rx0 + 12, cy, n, 12, fill=(255, 255, 255), anchor="mm")
        cv.text(rx0 + 30, cy, s["name"], 14, fill=(240, 220, 168), anchor="lm")
        y += 21
    y += 3 + 5
    for i in range(4, 6):
        relic_row(cv, db, relics[i] if i < len(relics) else None, i, rx0, rx1, y, o)
        y += 85


def fmt_num(v) -> str:
    return str(int(v)) if float(v) == int(v) else str(v)


def skill_badge(cv, db, s, cx, cy):
    cv.circle(cx, cy, 48, (10, 14, 28, 191))
    cv.round_pic(s["icon"], cx, cy, 48, inset=1.5)
    cv.circle(cx, cy, 48, None, (255, 255, 255, 115), 1.5)
    t = str(s["level"] + s["extra"])
    w = max(22, cv.tw(t, 13, "bold") + 10)
    x0, y1 = cx - 24 - 6, cy + 24 + 5
    cv.rrect((x0, y1 - 19, x0 + w, y1), 10, (42, 51, 84, 255), (255, 255, 255, 89), 1)
    cv.text(x0 + w / 2, y1 - 9.5, t, 13, "bold", fill=(127, 214, 255) if s["extra"] else (255, 255, 255), anchor="mm")
    return cx + 24


def relic_row(cv, db, r, i, x0, x1, y, o):
    WHITE = (242, 242, 246)
    if not r:
        cv.rrect((x0, y, x1, y + 80), 10, (255, 255, 255, 12))
        cv.text((x0 + x1) / 2, y + 40, D.SLOT_NAMES[D.SLOTS[i]], 14, fill=(140, 147, 173), anchor="mm")
        return
    # row background: white 7% -> 2%, left to right
    m = cv.shape(x1 - x0, 80, lambda d, k: d.rounded_rectangle((0, 0, (x1 - x0) * k - 1, 80 * k - 1), 10 * k, fill=255))
    w, h = m.size
    alpha = np.linspace(0.07, 0.02, w, dtype=np.float32)[None, :] * (np.asarray(m, np.float32) / 255)
    cv.put((255, 255, 255), alpha, (cv.K(x0), cv.K(y)))
    # icon box 80 x 80 with a warm radial glow
    xs, ys, at = cv.grid((x0, y, x0 + 80, y + 80))
    t = np.sqrt(((xs - x0 - 40) / 40) ** 2 + ((ys - y - 32) / 40) ** 2) / 1.6
    rr, gg, bb, aa = stops(t, [(0, (240, 200, 120, 0.25)), (1, (0, 0, 0, 0.25)), (5, (0, 0, 0, 0.25))])
    m2 = np.asarray(cv.shape(80, 80, lambda d, k: d.rounded_rectangle((0, 0, 80 * k - 1, 80 * k - 1), 10 * k, fill=255)),
                    np.float32) / 255
    cv.put((rr, gg, bb), aa * m2[:aa.shape[0], :aa.shape[1]], at)
    info = db.relics.get(r["id"], {})
    cv.pic(info.get("icon"), (x0 + 6, y, x0 + 74, y + 68), cover=False)
    lvl = f"+{r['level']}"
    lw = cv.tw(lvl, 11, "bold") + 8
    cv.rrect((x0 + 4, y + 3, x0 + 4 + lw, y + 18), 6, (0, 0, 0, 140))
    cv.text(x0 + 4 + lw / 2, y + 10.5, lvl, 11, "bold", fill=WHITE, anchor="mm")
    mv = D.main_affix_value(db, r)
    if mv:
        cv.pic(db.prop(mv["type"]).get("icon"), (x0 + 56, y + 3, x0 + 76, y + 23), cover=False)
        xs, ys, at = cv.grid((x0, y + 52, x0 + 80, y + 80))
        rr, gg, bb, aa = stops((y + 80 - ys) / 28, [(0, (0, 0, 0, 0.8)), (1, (0, 0, 0, 0)), (5, (0, 0, 0, 0))])
        cv.put((rr, gg, bb), aa * m2[-aa.shape[0]:, :aa.shape[1]], at)
        cv.text(x0 + 40, y + 70, D.fmt_prop(db, mv["type"], mv["value"]), 17, "bold", fill=WHITE, anchor="mm")
    # substats: 2 x 2
    gx0 = x0 + 90
    colw = (x1 - 8 - gx0 - 10) / 2
    for k, s in enumerate(r.get("subs", [])[:4]):
        a = D.sub_affix_info(db, r, s)
        if not a:
            continue
        cx = gx0 + (k % 2) * (colw + 10)
        cy = y + 40 + (-13.5 if k < 2 else 13.5)
        cv.pic(db.prop(a["property"]).get("icon"), (cx, cy - 10, cx + 20, cy + 10), cover=False)
        t = "+" + D.fmt_prop(db, a["property"], s["value"])
        cv.text(cx + 25, cy, t, 16, fill=WHITE, anchor="lm")
        if o.get("rollCounts", True) and s.get("cnt", 1) > 1:
            cv.text(cx + 26 + cv.tw(t, 16), cy, "•" * (s["cnt"] - 1), 12, fill=(243, 201, 104), anchor="lm")


# ---------------------------------------------------------------- "Default" style, 1200 x 600

def default(cv: Cv, db, b, meta, o, ch, st, el, elc):
    W, H = 1200, 600
    WHITE = (242, 242, 246)
    dark = (21, 22, 31)
    linear(cv, (0, 0, W, H), 135, [(0, dark + (1,)), (0.55, mix(elc, dark, 0.22) + (1,)), (1, (16, 17, 24, 1))])
    radial(cv, (0, 0, W, H), 216, 180, 1385, 950, [(0, elc + (0.45,)), (0.6, elc + (0,)), (10, elc + (0,))])
    # left 0-400: art, eidolons, name
    zoom, offx, offy = float(o.get("zoom", 1)), float(o.get("offX", 0)), float(o.get("offY", 0))
    src = picture(ch.get("portrait"))
    if src is not None:
        w0 = 620
        h0 = w0 * src.height / src.width
        cx, cy = -110 + w0 / 2 + offx, -20 + h0 / 2 + offy
        portrait(cv, ch.get("portrait"), (0, 0, 400, H), cx, cy - h0 * zoom / 2, h0, zoom)
    linear(cv, (0, 0, 400, H), 90, [(0, (16, 17, 24, 0)), (0.7, (16, 17, 24, 0)), (1, (16, 17, 24, 0.85))])
    linear(cv, (0, 0, 400, H), 0, [(0, (10, 10, 16, 0.9)), (0.38, (10, 10, 16, 0)), (1, (10, 10, 16, 0))])
    for i, rid in enumerate(ch["ranks"]):
        eidolon_circle(cv, db, rid, 34, 36 + i * 48, 40, i < b.get("eidolon", 0), elc, "default")
    y = H - 34
    if o.get("subtitle"):
        cv.text(20, y, o["subtitle"], 14, fill=WHITE, anchor="ld", opacity=0.85)
        y -= 22
    lv = f"Lv. {b['level']}"
    cv.pic(el.get("icon"), (20, y - 28, 46, y - 2), cover=False)
    cv.pic(db.paths.get(ch["path"], {}).get("icon"), (52, y - 28, 78, y - 2), cover=False)
    cv.text(84, y - 15, lv, 18, fill=WHITE, anchor="lm")
    xx = 84 + cv.tw(lv, 18)
    cap = f"/{D.max_level(b['promotion'])}"
    cv.text(xx, y - 14, cap, 15, fill=WHITE, anchor="lm", opacity=0.6)
    cv.text(xx + cv.tw(cap, 15) + 8, y - 15, stars(ch.get("rarity")), 13, "sym", fill=GOLD_STAR, anchor="lm")
    cv.text(20, y - 34, ch["name"], 32, "bold", fill=WHITE, anchor="ld", shadow=(2, 255, 3))
    if o.get("showPlayer", True) and (meta.get("nickname") or meta.get("uid")):
        t = meta.get("nickname", "") + (f" · UID {meta['uid']}" if meta.get("uid") else "")
        cv.text(20, H - 10, t.strip(" ·"), 12, fill=WHITE, anchor="ld", opacity=0.65)

    # middle 400-780
    x, y = 410, 18
    for s in D.skill_levels(db, b):
        cv.circle(x + 22, y + 22, 44, (0, 0, 0, 115), (255, 255, 255, 64), 1)
        cv.round_pic(s["icon"], x + 22, y + 22, 44, inset=1)
        t = str(s["level"] + s["extra"])
        w = cv.tw(t, 12, "semi") + 10
        cv.rrect((x + 50 - w, y + 32, x + 50, y + 48), 8, (32, 34, 45, 255))
        cv.text(x + 50 - w / 2, y + 40, t, 12, "semi", fill=(111, 208, 255) if s["extra"] else WHITE, anchor="mm")
        x += 52
    y += 44 + 10
    x = 410
    traces = b.get("traces") or {}
    for t in D.trace_nodes(db, b):
        if D.is_stat_node(t) or not t.get("icon") or "technique" in t.get("icon", ""):
            continue
        op = 1 if traces.get(t["id"]) else 0.3
        cv.circle(x + 15, y + 15, 30, (0, 0, 0, round(115 * op)))
        cv.round_pic(t["icon"], x + 15, y + 15, 30, opacity=op)
        x += 38
    y += 30 + 10
    x = 410
    lcb = b.get("lightCone")
    lc = lcb and db.light_cones.get(lcb["id"])
    cv.rrect((x, y, 764, y + 102), 10, (0, 0, 0, 71))
    if lc:
        cv.pic(lc.get("portrait") or lc.get("icon"), (x + 8, y + 8, x + 70, y + 94), cover=True, radius=4)
        ix = x + 82
        cv.text(ix, y + 28, lc["name"], 15, "semi", fill=WHITE, anchor="lm")
        cv.text(ix, y + 50, stars(lc.get("rarity")), 13, "sym", fill=GOLD_STAR, anchor="lm")
        sup = f"S{lcb['rank']}"
        bw = cv.tw(sup, 13, "bold") + 10
        cv.rrect((ix, y + 64, ix + bw, y + 82), 4, (201, 168, 106, 255))
        cv.text(ix + bw / 2, y + 73, sup, 13, "bold", fill=(26, 26, 26), anchor="mm")
        cv.text(ix + bw + 6, y + 73, f"Lv. {lcb['level']}", 13, fill=WHITE, anchor="lm", opacity=0.85)
    else:
        cv.text(587, y + 51, card_text(db, "No light cone"), 14, fill=(170, 170, 170), anchor="mm")
    y += 102 + 10
    for i, r in enumerate(st["rows"]):
        h = 27
        if i % 2 == 0:
            cv.rrect((x, y, 764, y + h), 5, (255, 255, 255, 10))
        cv.pic(r["icon"], (x + 6, y + 3.5, x + 26, y + 23.5), cover=False)
        cv.text(x + 33, y + h / 2, r["name"], 14, fill=WHITE, anchor="lm")
        val = D.fmt_row_value(r, st)
        if r["base"] is not None and r["bonus"] >= 0.5:
            cv.text(758, y + 9, val, 14, "semi", fill=WHITE, anchor="rm")
            bonus = f"+{math.floor(r['bonus'])}"
            cv.text(758, y + 21, bonus, 10, fill=(143, 209, 143), anchor="rm")
            cv.text(758 - cv.tw(bonus, 10) - 3, y + 21, str(math.floor(r["base"])), 10, fill=WHITE, anchor="rm",
                    opacity=0.6)
        else:
            cv.text(758, y + h / 2, val, 14, "semi", fill=WHITE, anchor="rm")
        y += h + 1
        if y > H - 24:
            break

    # right 780-1200: relics 2 x 3, then sets
    relics = b.get("relics") or [None] * 6
    for i in range(6):
        rx = 784 + (i % 2) * 203
        ry = 18 + (i // 2) * 158
        r = relics[i] if i < len(relics) else None
        cv.rrect((rx, ry, rx + 195, ry + 150), 10, (0, 0, 0, 77))
        if not r:
            cv.text(rx + 97, ry + 75, D.SLOT_NAMES[D.SLOTS[i]], 13, fill=(136, 136, 136), anchor="mm")
            continue
        info = db.relics.get(r["id"], {})
        cv.pic(info.get("icon"), (rx + 8, ry + 7, rx + 52, ry + 51), cover=False)
        mv = D.main_affix_value(db, r)
        if mv:
            cv.pic(db.prop(mv["type"]).get("icon"), (rx + 60, ry + 19, rx + 80, ry + 39), cover=False)
            cv.text(rx + 84, ry + 29, D.fmt_prop(db, mv["type"], mv["value"]), 17, fill=WHITE, anchor="lm")
        lvl = f"+{r['level']}"
        lw = cv.tw(lvl, 12) + 10
        cv.rrect((rx + 187 - lw, ry + 21, rx + 187, ry + 37), 4, (255, 255, 255, 31))
        cv.text(rx + 187 - lw / 2, ry + 29, lvl, 12, fill=WHITE, anchor="mm")
        for k, s in enumerate(r.get("subs", [])[:4]):
            a = D.sub_affix_info(db, r, s)
            if not a:
                continue
            sx = rx + 8 + (k % 2) * 92
            sy = ry + 75 + (k // 2) * 26
            cv.pic(db.prop(a["property"]).get("icon"), (sx, sy - 8.5, sx + 17, sy + 8.5), cover=False)
            t = D.fmt_prop(db, a["property"], s["value"])
            cv.text(sx + 20, sy, t, 13, fill=WHITE, anchor="lm")
            if s.get("cnt", 1) > 1 and o.get("rollCounts", True):
                cv.text(sx + 21 + cv.tw(t, 13), sy, "•" * (s["cnt"] - 1), 12, fill=(201, 168, 106), anchor="lm")
    y = 18 + 3 * 158 + 2
    for s in st["sets"]:
        cv.rrect((784, y, 1182, y + 28), 6, (0, 0, 0, 64))
        cv.pic(s["icon"], (792, y + 3, 814, y + 25), cover=False)
        cv.text(820, y + 14, s["name"], 13, fill=WHITE, anchor="lm")
        n = str(s["pieces"])
        cv.rrect((1166 - cv.tw(n, 13, "bold") - 12, y + 5, 1174, y + 23), 4, (47, 143, 78, 255))
        cv.text(1170 - (cv.tw(n, 13, "bold") + 4) / 2, y + 14, n, 13, "bold", fill=WHITE, anchor="mm")
        y += 32
