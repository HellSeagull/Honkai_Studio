"""The new-round reminder of Honkai Studio, in the launcher's look: a borderless, rounded, frosted panel centred over the
app (your backdrop blurred behind it), one line per round, a yellow "Got it" pill and a "Remind me later" pill.

RoundReminder(shell, items, every_minutes, answer): answer(True) = got it, answer(False) = later (also Escape / ✕).
"""
from __future__ import annotations

import tkinter as tk

from PIL import Image, ImageDraw, ImageFilter, ImageTk

from studio import appearance as ap
from studio.i18n import _
from studio.rounds import day_text
from studio.look import DIM, FAINT, GOLD_HEX, UI, UI_SEMI, ICONS, WHITE, YELLOW_HEX, fit_text, font_of
from studio.switcher import KEY, _rounded, _tint

W, ROW = 520, 58


class RoundReminder(tk.Toplevel):
    def __init__(self, shell, items: list[dict], every_minutes: float, answer):
        super().__init__(shell)
        self.shell, self.items, self.answer, self.k = shell, items, answer, shell.k
        self.every = round(every_minutes)
        self.done = False
        self.overrideredirect(True)
        self.configure(bg=KEY)
        self.attributes("-topmost", True)
        try:
            self.attributes("-transparentcolor", KEY)
        except tk.TclError:
            pass
        shown = items[:4]
        self.h_units = 112 + len(shown) * ROW + (22 if len(items) > 4 else 0) + 86
        self.w, self.h = self.K(W), self.K(self.h_units)
        if shell.winfo_viewable():
            sx, sy, sw, sh = shell.winfo_rootx(), shell.winfo_rooty(), shell.winfo_width(), shell.winfo_height()
        else:                                     # the background watcher (studio/watcher.py): centre on the screen
            sx, sy, sw, sh = 0, 0, shell.winfo_screenwidth(), shell.winfo_screenheight()
        x = sx + (sw - self.w) // 2
        y = sy + (sh - self.h) // 2
        self.geometry(f"{self.w}x{self.h}+{x}+{y}")
        self.hover = None
        self.hits: list = []
        self.bg = self.backdrop()
        self.cv = tk.Canvas(self, width=self.w, height=self.h, highlightthickness=0, bd=0, bg=KEY)
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<Leave>", lambda e: self.set_hover(None))
        self.cv.bind("<Button-1>", self.on_click)
        self.bind("<Escape>", lambda e: self.close(False))
        self.bind("<Return>", lambda e: self.close(True))
        self.draw()
        self.after(10, self.focus_force)
        self.bell()

    def K(self, v) -> int:
        return round(v * self.k)

    def backdrop(self) -> Image.Image:
        """The app's backdrop picture, blurred and darkened (frosted glass); the violet night without one."""
        size = (self.w, self.h)
        pic = None
        p = ap.wallpaper_path()
        if p:
            try:
                pic = Image.open(p).convert("RGB")
            except OSError:
                pic = None
        if pic is None:
            base = Image.new("RGBA", size, (34, 26, 84, 255))
        else:
            r = max(size[0] / pic.width, size[1] / pic.height) * 1.4      # a close-up of the picture's middle
            pic = pic.resize((max(1, int(pic.width * r)), max(1, int(pic.height * r))), Image.BILINEAR)
            x0, y0 = (pic.width - size[0]) // 2, (pic.height - size[1]) // 2
            base = pic.crop((x0, y0, x0 + size[0], y0 + size[1])).convert("RGBA")
            base = base.resize((max(1, size[0] // 4), max(1, size[1] // 4)), Image.BILINEAR)
            base = base.filter(ImageFilter.GaussianBlur(6)).resize(size, Image.BILINEAR)
        return Image.alpha_composite(base, Image.new("RGBA", size, (16, 12, 44, 190)))

    # ------------------------------------------------------------ drawing
    def draw(self):
        K = self.K
        img = self.bg.copy()
        rim = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(rim).rounded_rectangle((0, 0, self.w - 1, self.h - 1), K(22), outline=(255, 255, 255, 70),
                                              width=max(1, K(1)))
        img.alpha_composite(rim)
        texts = []
        self.hits = []
        pad = 28
        # header: bell + title + close
        texts.append((K(pad), K(34), "", (ICONS, 18), YELLOW_HEX, "w"))
        texts.append((K(pad + 34), K(34), fit_text(_("New round"), 18, "semi", K(W - 2 * pad - 90)), (UI_SEMI, 18), WHITE, "w"))
        texts.append((K(pad), K(66), fit_text(_("Time to record! Each round stays open until the date shown."), 10, "",
                                              K(W - 2 * pad)), (UI, 10), DIM, "w"))
        cb = (W - 50, 16, W - 18, 48)
        if self.hover == "x":
            _tint(img, tuple(K(v) for v in cb), (255, 255, 255, 40), K(16))
        texts.append((K((cb[0] + cb[2]) / 2), K((cb[1] + cb[3]) / 2), "", (ICONS, 10), WHITE, "center"))
        self.hits.append((cb, lambda: self.close(False), "x"))
        # one line per round
        y = 96
        for it in self.items[:4]:
            box = (pad - 8, y, W - pad + 8, y + ROW - 8)
            _tint(img, tuple(K(v) for v in box), (255, 255, 255, 20), K(12))
            bar = Image.new("RGBA", (K(3), K(ROW - 26)), (255, 225, 74, 255))
            img.alpha_composite(bar, (K(pad - 8), K(y + 9)))
            tw = K(W - 2 * pad - 16)
            texts.append((K(pad + 6), K(y + 16), fit_text(it["label"], 12, "semi", tw), (UI_SEMI, 12), WHITE, "w"))
            end = _("until {when}").format(when=f"{day_text(it['end'])}, {it['end']:%H:%M}") if it.get("end") \
                else _("open now")
            texts.append((K(pad + 6), K(y + 36), fit_text(f"{it['game']}  ·  {end}", 9, "", tw), (UI, 9), DIM, "w"))
            y += ROW
        if len(self.items) > 4:
            texts.append((K(pad), K(y + 4), _("and {n} more").format(n=len(self.items) - 4), (UI, 9), FAINT, "w"))
            y += 22
        # buttons: Got it (yellow pill) and Later
        y += 14
        later = _("Remind me in {n} min").format(n=self.every)
        lw = 40 + font_of(10, "semi").measure(later) / self.k
        gw = 150
        gx1 = W - pad
        gb = (gx1 - gw, y, gx1, y + 46)
        lb = (gb[0] - 12 - lw, y + 4, gb[0] - 12, y + 42)
        _tint(img, tuple(K(v) for v in lb), (255, 255, 255, 60 if self.hover == "later" else 30), K(19))
        texts.append((K((lb[0] + lb[2]) / 2), K((lb[1] + lb[3]) / 2), later, (UI_SEMI, 10), WHITE, "center"))
        self.hits.append((lb, lambda: self.close(False), "later"))
        _tint(img, tuple(K(v) for v in gb), (255, 225, 74, 255) if self.hover != "ok" else (255, 236, 120, 255), K(23))
        texts.append((K(gb[0] + 30), K((gb[1] + gb[3]) / 2), "", (ICONS, 12), "#1c1838", "center"))
        texts.append((K(gb[0] + 52), K((gb[1] + gb[3]) / 2), fit_text(_("Got it"), 12, "semi", K(gw - 70)), (UI_SEMI, 12), "#1c1838", "w"))
        self.hits.append((gb, lambda: self.close(True), "ok"))
        texts.append((K(pad), K(y + 23), fit_text(_("Enter = got it · Esc = later"), 8, "", K(lb[0] - pad - 8)),
                      (UI, 8), FAINT, "w"))
        # rounded corners: outside = the transparent key colour
        out = Image.new("RGBA", img.size, KEY)
        out.paste(img, (0, 0), _rounded(img.size, self.K(22)))
        self._photo = ImageTk.PhotoImage(out.convert("RGB"))
        self.cv.delete("all")
        self.cv.create_image(0, 0, image=self._photo, anchor="nw")
        for x, y_, s, font, fill, anchor in texts:
            self.cv.create_text(x, y_, text=s, font=font, fill=fill, anchor=anchor)

    # ------------------------------------------------------------ events
    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in self.hits:
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key
        return None, None

    def set_hover(self, key):
        if key != self.hover:
            self.hover = key
            self.cv.configure(cursor="hand2" if key else "")
            self.draw()

    def on_motion(self, e):
        self.set_hover(self.hit(e)[1])

    def on_click(self, e):
        fn, _key = self.hit(e)
        if fn:
            fn()

    def close(self, ok: bool):
        if self.done:
            return
        self.done = True
        try:
            self.answer(ok)
        finally:
            self.destroy()
