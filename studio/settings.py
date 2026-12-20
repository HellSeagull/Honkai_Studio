"""Settings mode of Honkai Studio.
  Look     the backdrop picture (any picture, enlarged to cover the screen) and how bright it shows
           (studio.appearance, shared by every mode)
  Language the interface language (studio.i18n, lang/*.json; user_settings.json "language", absent = automatic)
  Folders  where cards and thumbnails are saved (user_settings.json card_folder, also read by the
           Template Generator), where the Recorder saves clips (Recorder\\config.json output_dir), and the game
           folders the picture extraction reads (studio.folders, animestudio.gamelib)
  Presets  each preset's titles, tags and description lines, and the server tag of titles (studio.presetspage)
  Recorder its hotkeys, the games it follows, the screen size and encoder it detected (studio.setuppage)
  Setup    the first-run steps (studio.setuppage, studio.firstrun): shown instead of the last mode on a first run
  Update   the version, how to update, Import from a previous version (studio.updatepage, studio.migrate)"""
from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog

from PIL import Image, ImageGrab, ImageTk

from studio import appearance as ap
from studio import i18n
from studio.i18n import N_, _, ngettext
from studio.canvaspage import CanvasPage
from studio.switcher import draw_switch
from studio.folders import FOLDERS, same
from studio.presetspage import PresetsPage
from studio.setuppage import SetupPage
from studio.updatepage import UpdatePage
from studio.look import (SIDE_W, SIDEBAR, DIM, FAINT, GOLD, GOLD_HEX, WHITE, YELLOW, Paint, backdrop, ribbon_band,
                          rounded_picture)
from videomaker.launcher import Recordings
from videomaker.tgpage import PANEL_TINT

PAGES = [("look", "\ue771", N_("Look")), ("language", "\ue774", N_("Language")), ("folders", "folder", N_("Folders")),
         ("presets", "\ue8a5", N_("Presets")), ("recorder", "\ue714", N_("Recorder")), ("setup", "\ue8fb", N_("Setup")),
         ("update", "\ue777", N_("Update"))]


def pictures_filter() -> list[tuple[str, str]]:
    return [(_("Pictures"), "*.png *.jpg *.jpeg *.webp *.bmp"), (_("All files"), "*.*")]


def _open(path) -> Image.Image | None:
    try:
        return Image.open(path).convert("RGB")
    except (OSError, ValueError):
        return None


class Settings(PresetsPage, SetupPage, UpdatePage, CanvasPage, tk.Frame):
    BUSY_KEYS = ("update:cancel",)        # buttons that still work while something runs (Cancel the import)
    notices = Recordings.notices
    round_button = Recordings.round_button
    big_button = Recordings.big_button
    fit = Recordings.fit

    def __init__(self, master):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.hits: list = []
        self.hover_key = None
        self.message = ""
        self.busy = ""
        self.calls: queue.Queue = queue.Queue()
        self._fonts: dict = {}
        self._photo = None
        self._base = None
        self._job = None
        self._thumbs: dict = {}
        self._preview = None
        self.page = "look"
        self.keys = [("<Control-v>", lambda e: self.paste())]
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.init_canvas_page()
        self.init_setup()
        self.after(100, self.poll)

    # ------------------------------------------------------------ actions
    def screen(self) -> tuple[int, int]:
        return self.winfo_screenwidth(), self.winfo_screenheight()

    def apply(self, pic: Image.Image | None, source: str):
        if pic is None:
            self.message = _("⚠ {source}: not a picture.").format(source=source)
            return self.redraw()
        if self.busy:
            return
        self.busy = _("Preparing…")
        self.message = ""
        self.redraw()

        def progress(m):
            self.calls.put(lambda: setattr(self, "busy", m))

        def work():
            try:
                msg = ap.set_background(pic, self.screen(), progress)
            except Exception as e:
                msg = _("⚠ Could not set the background: {error}").format(error=e)
            self.calls.put(lambda: self.applied(msg))
        threading.Thread(target=work, daemon=True).start()

    def applied(self, msg: str):
        self.busy = ""
        self.message = msg
        self.refresh_all()

    def refresh_all(self):
        """Every mode draws its backdrop again (they notice the change by themselves; this repaints them)."""
        for v in self.shell.views.values():
            fn = getattr(v, "redraw_later", None)
            if fn:
                fn()

    def choose(self):
        f = filedialog.askopenfilename(parent=self, title=_("Background picture"), filetypes=pictures_filter(),
                                       initialdir=str(Path.home() / "Pictures"))
        if f:
            self.apply(_open(f), Path(f).name)

    def paste(self):
        if self.capturing or self.page != "look":
            return
        try:
            got = ImageGrab.grabclipboard()
        except Exception:
            got = None
        if isinstance(got, list):
            got = next((_open(f) for f in got if _open(f) is not None), None)
        if got is None:
            self.message = _("⚠ No picture in the clipboard: copy one (right-click → Copy image), then Paste.")
            return self.redraw()
        self.apply(got, _("Clipboard"))

    def use(self, f: Path):
        ap.use_from_history(f)
        self.message = _("Background: {file} again.").format(file=f.name)
        self.refresh_all()

    def default(self):
        ap.use_default()
        self.message = _("No picture: the violet night sky (Video Maker shows the best fight of the recordings).")
        self.refresh_all()

    def set_strength(self, v):
        ap.set_strength(v)
        self.refresh_all()

    # ------------------------------------------------------------ folders
    def show_page(self, page: str):
        self.commit_entries()
        self.capturing = ""
        self.page = page
        self.message = ""
        self.redraw_later()

    def open_folder(self, folder: str, create: bool = True):
        if not create and not Path(folder).is_dir():
            self.message = _("⚠ {folder} doesn't exist: Change… to pick the right folder.").format(folder=folder)
            return self.redraw()
        try:
            if create:
                Path(folder).mkdir(parents=True, exist_ok=True)
            os.startfile(folder)
        except OSError as e:
            self.message = _("⚠ Can't open {folder}: {error}").format(folder=folder, error=e)
            self.redraw()

    def set_folder(self, f, folder: str):
        """folder "" = back to the default."""
        if same(folder or f.default(), f.get(self.shell)):
            return
        try:
            self.message = f.set(self.shell, folder)
        except Exception as e:
            self.message = _("⚠ {folder}: the folder couldn't be changed ({error})").format(folder=f.title, error=e)
        self.refresh_all()
        self.redraw_later()

    def pick_folder(self, f):
        cur = f.get(self.shell)
        title = _("{folder}: read from…") if f.reads else _("{folder}: save in…")
        d = filedialog.askdirectory(parent=self, title=title.format(folder=f.title),
                                    initialdir=cur if Path(cur).is_dir() else None)
        if d:
            self.set_folder(f, str(Path(d)))

    # ------------------------------------------------------------ events
    def poll(self):
        changed = False
        while True:
            try:
                self.calls.get_nowait()()
                changed = True
            except queue.Empty:
                break
        if changed:
            self.redraw_later()
        self.after(100, self.poll)

    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key
        return None, None

    def on_click(self, e):
        self.cv.focus_set()                    # a text field being typed in is saved (setuppage.entry)
        fn, key = self.hit(e)
        if fn and self.kb_allowed(key):
            fn()

    def kb_allowed(self, key) -> bool:
        """While something runs only BUSY_KEYS work, for the mouse (on_click) and the keyboard (CanvasPage)."""
        return not self.busy or key in self.BUSY_KEYS

    def on_motion(self, e):
        fn, key = self.hit(e)
        cursor = "hand2" if fn and key else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, self.box_of(key))   # an overlay: the page is not repainted

    # ------------------------------------------------------------ drawing
    def redraw_later(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(12, self.redraw)

    def wall(self) -> Image.Image | None:
        p = ap.wallpaper_path()
        return _open(p) if p else None

    def base(self, W, H) -> Image.Image:
        key = (W, H, ap.wallpaper_key())
        if not self._base or self._base[0] != key:
            img = backdrop((W, H), self.wall(), wallpaper=True)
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

    def pill_button(self, p, box, label, fn, key, icon=None, size=10):
        hot = self.hover_key == key and (not self.busy or key in self.BUSY_KEYS)
        p.pill(box, (255, 255, 255, 62 if hot else 30), False)
        cx = (box[0] + box[2]) / 2
        if icon:
            p.icon(box[0] + 22, (box[1] + box[3]) / 2, icon, 11)
            cx += 10
        room = box[2] - box[0] - 24 - (20 if icon else 0)
        p.text(cx, (box[1] + box[3]) / 2, self.fit(label, size, "semi", room), size, "semi", anchor="center")
        self.hits.append((box, fn, key))

    def thumb(self, f: Path, size) -> Image.Image | None:
        try:
            key = (str(f), f.stat().st_mtime, size)
        except OSError:
            return None
        if key not in self._thumbs:
            im = _open(f)
            if im is None:
                return None
            self._thumbs[key] = rounded_picture(im, size, round(8 * self.k))
        return self._thumbs[key]

    def layout(self, p: Paint, w: float, h: float):
        draw_switch(self, p, "settings")
        step = max(56, min(80, (h - 132 - 56) / max(1, len(PAGES) - 1)))   # the last page's name above the bottom
        for i, (key, icon, name) in enumerate(PAGES):
            cy = 132 + i * step
            active = key == self.page
            self.hits.append(((0, cy - 34, SIDE_W, cy + step - 34), lambda k=key: self.show_page(k), f"page:{key}"))
            if not active and self.hover_key == f"page:{key}":
                p.circle(SIDE_W / 2, cy, 50, (255, 255, 255, 28))
            if active:
                p.outline((SIDE_W / 2 - 25, cy - 25, SIDE_W / 2 + 25, cy + 25), 25, GOLD + (255,), 2)
                p.rect((0, cy - 16, 3, cy + 16), GOLD + (255,))
            p.icon(SIDE_W / 2, cy, icon, 16, WHITE if active else FAINT)
            p.text(SIDE_W / 2, cy + 31, self.fit(_(name), 8, "", SIDE_W - 8), 8, fill=DIM if active else FAINT,
                   anchor="n")
        if self.page == "language":
            return self.layout_language(p, w, h)
        if self.page == "folders":
            return self.layout_folders(p, w, h)
        if self.page == "recorder":
            return self.layout_recorder(p, w, h)
        if self.page == "presets":
            return self.layout_presets(p, w, h)
        if self.page == "setup":
            return self.layout_setup(p, w, h)
        if self.page == "update":
            return self.layout_update(p, w, h)

        cur = ap.wallpaper_path()
        self.header(p, [_("Background"), cur.name if cur else _("violet sky"),
                        _("brightness {pct} %").format(pct=round(ap.strength() * 100))])

        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, Y = px0 + 28, py0 + 22
        self.label(p, X, Y, _("BACKGROUND"), px1 - px0 - 56)
        # preview: the backdrop as the app draws it
        pw = min((px1 - px0) * 0.52, (py1 - py0 - 200) * 16 / 9)
        ph = pw * 9 / 16
        bx0, by0 = X, Y + 30
        PW, PH = p.K(pw), p.K(ph)
        key = (PW, PH, ap.wallpaper_key())
        if not self._preview or self._preview[0] != key:
            prev = backdrop((PW, PH), self.wall(), wallpaper=True)
            self._preview = (key, rounded_picture(prev.convert("RGB"), (PW, PH), p.K(12)))
        p.composite(self._preview[1], p.K(bx0), p.K(by0))
        p.outline((bx0, by0, bx0 + pw, by0 + ph), 12, (255, 255, 255, 90), 1)
        p.text(bx0 + 14, by0 + ph - 14, self.fit(_("Preview (as every mode draws it)"), 8, "", pw - 28), 8, fill=DIM,
               anchor="sw")
        if self.busy:
            p.rect((bx0, by0 + ph / 2 - 22, bx0 + pw, by0 + ph / 2 + 22), (10, 8, 30, 170))
            p.text(bx0 + pw / 2, by0 + ph / 2, self.fit(self.busy, 11, "semi", pw - 24), 11, "semi", anchor="center")

        # right: the picture, the brightness
        rx0, rx1 = bx0 + pw + 36, px1 - 28
        y = by0
        bw = rx1 - rx0
        # a short window (150 % on a 1080p screen): the gaps shrink so the last line stays in the panel
        f = max(0.75, min(1.0, (py1 - 4 - 34 - by0) / 286))
        bh = min(40, 50 * f - 8)
        self.pill_button(p, (rx0, y, rx1, y + bh), _("Choose picture…"), self.choose, "choose", "folder")
        y += 50 * f
        self.pill_button(p, (rx0, y, rx1, y + bh), _("Paste from clipboard  (Ctrl+V)"), self.paste, "paste", "")
        y += 50 * f
        self.pill_button(p, (rx0, y, rx1, y + bh), _("No picture (violet sky)"), self.default, "default", "")
        y += 56 * f
        sw, sh = self.screen()
        if ap.REALESRGAN.exists():
            how = _("A picture smaller than your screen ({w}×{h}) is upscaled with the AI upscaler (Real-ESRGAN, "
                    "anime), then fitted to cover it. Every picture used is kept below.")
        else:
            how = _("A picture smaller than your screen ({w}×{h}) is enlarged (AI upscaler not found), then fitted "
                    "to cover it. Every picture used is kept below.")
        p.text(rx0, y, how.format(w=sw, h=sh), 9, fill=DIM, width=bw, lines=3)
        y += max(62 * f, min(3, len(p.wrap(how.format(w=sw, h=sh), 9, "", bw))) * p.line_h(9) + 4)
        p.text(rx0, y, self.fit(_("Brightness of the picture"), 10, "semi", bw), 10, "semi")
        y += 28 * f
        cur_s = ap.strength()
        n = len(ap.STRENGTHS)
        gw = (bw - 6 * (n - 1)) / n
        for i, v in enumerate(ap.STRENGTHS):
            b = (rx0 + i * (gw + 6), y, rx0 + i * (gw + 6) + gw, y + min(32, 40 * f - 6))
            on = abs(v - cur_s) < 0.005
            hot = self.hover_key == f"st:{v}"
            p.pill(b, (255, 255, 255, 235) if on else (255, 255, 255, 60 if hot else 26), False)
            p.text((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, f"{round(v * 100)} %", 10, "semi",
                   fill="#1c1838" if on else WHITE, anchor="center")
            self.hits.append((b, lambda v=v: self.set_strength(v), f"st:{v}"))
        y += 40 * f
        p.text(rx0, y, _("Lower = darker, easier to read. 72 % was the old look."), 9, fill=DIM, width=bw, lines=2)

        # history
        hy = by0 + ph + 26
        self.label(p, X, hy, _("USED BEFORE"), px1 - px0 - 56)
        hy += 28
        tw, th, gap = 160, 90, 12
        room = int((px1 - 28 - X + gap) // (tw + gap))
        hist = ap.history()
        cur_bytes = cur.stat().st_size if cur else -1
        if not hist:
            p.text(X, hy + 4, _("Nothing yet."), 9, fill=FAINT)
        for i, f in enumerate(hist[:max(0, room)]):
            tx = X + i * (tw + gap)
            if hy + th > py1 - 10:
                break
            im = self.thumb(f, (p.K(tw), p.K(th)))
            if im is not None:
                p.composite(im, p.K(tx), p.K(hy))
            hot = self.hover_key == f"h:{f.name}"
            used = cur is not None and f.stat().st_size == cur_bytes
            if used or hot:
                p.outline((tx, hy, tx + tw, hy + th), 8, GOLD + ((255,) if used else (170,)), 2 if used else 1)
            self.hits.append(((tx, hy, tx + tw, hy + th), lambda f=f: self.use(f), f"h:{f.name}"))

        self.notices(p, w, h, self.message or _("Choose a picture or paste one: it becomes the backdrop of every mode."))

    # ------------------------------------------------------------ Language page
    def set_language(self, code: str):
        """code "" = automatic. Saved in user_settings.json "language"; every mode shows it at once (no restart)."""
        if code == i18n.setting():
            return
        i18n.set_language(code)
        name = dict(i18n.languages()).get(i18n.current(), i18n.current())
        self.message = (_("Language: automatic ({name}).") if not code else _("Language: {name}.")).format(name=name)
        self.shell.relanguage()                # this page repaints with the others

    def language_cards(self, p, X, X1, y, h=84) -> float:
        """One card per choice (Automatic, English, each lang/*.json), the chosen one outlined. Returns the bottom."""
        langs = i18n.languages()
        names = dict(langs)
        chosen = i18n.setting()
        sysl = i18n.system_language()
        if sysl in names:
            auto = _("Windows language: {name}.").format(name=names[sysl])
        else:
            auto = _("Windows language ({code}) has no translation yet: English.").format(code=sysl or "?")
        rows = [("", _("Automatic"), auto)]
        for code, name in langs:
            if code == "en":
                rows.append((code, name, _("Built in.")))
            else:
                done, total = i18n.completeness(code)
                pct = round(100 * done / total) if total else 0
                rows.append((code, name, _("{pct} % translated · lang/{code}.json").format(pct=pct, code=code)))
        gap = 16
        cols = max(1, min(len(rows), int((X1 - X + gap) // (250 + gap))))
        cw = min(320, (X1 - X - gap * (cols - 1)) / cols)
        for i, (code, name, line) in enumerate(rows):
            col, row = i % cols, i // cols
            b = (X + col * (cw + gap), y + row * (h + gap), X + col * (cw + gap) + cw, y + row * (h + gap) + h)
            on = code == chosen
            p.glass(b, 14, tint=(40, 34, 90, 150) if on else (10, 8, 30, 90))
            if on:
                p.outline(b, 14, GOLD + (255,), 2)
            cx, cy = b[0] + 30, b[1] + h / 2
            p.circle(cx, cy, 26, GOLD + (255,) if on else (255, 255, 255, 40))
            if on:
                p.icon(cx, cy, "check", 10, "#1c1838")
            tw = cw - 66
            p.text(b[0] + 54, b[1] + 14, self.fit(name, 12, "semi", tw), 12, "semi")
            p.text(b[0] + 54, b[1] + 40, line, 8, fill=DIM if on else FAINT, width=tw, lines=2)
            if not on:
                self.hits.append((b, lambda c=code: self.set_language(c), f"lang:{code}"))
        return y + ((len(rows) + cols - 1) // cols) * (h + gap) - gap

    def layout_language(self, p, w, h):
        names = dict(i18n.languages())
        cur = i18n.current()
        self.header(p, [_("Language"), names.get(cur, cur), _("automatic") if not i18n.setting() else _("chosen")])
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, X1, y = px0 + 28, px1 - 28, py0 + 22
        self.label(p, X, y, _("INTERFACE LANGUAGE"), X1 - X)
        y = self.language_cards(p, X, X1, y + 32) + 26
        for text, fill in ((_("Only the app's own texts change: your titles, descriptions, tags and preset texts stay "
                              "as you wrote them, and game and preset names stay as they are."), DIM),
                           (_("A text not translated yet shows in English. To add a language, copy a lang/*.json "
                              "file and translate it: CONTRIBUTING.md › Translations explains how."), FAINT)):
            lines = p.wrap(text, 9, "", X1 - X, 3)
            if y + len(lines) * p.line_h(9) > py1 - 12:
                break
            p.text(X, y, "\n".join(lines), 9, fill=fill)
            y += len(lines) * p.line_h(9) + 10
        self.notices(p, w, h, self.message or _("The language of Honkai Studio's pages, buttons and messages. A "
                                                "change shows at once, in every mode."))

    # ------------------------------------------------------------ Folders page
    def short(self, path: str, size: int, weight: str, width: float) -> str:
        """The path as it fits: the drive, then … and as many of the last folders as there is room for."""
        if self.fit(path, size, weight, width) == path:
            return path
        parts = Path(path).parts
        for i in range(2, len(parts)):
            s = parts[0].rstrip("\\") + "\\…\\" + "\\".join(parts[i:])
            if self.fit(s, size, weight, width) == s:
                return s
        return self.fit("…\\" + parts[-1], size, weight, width)

    def layout_folders(self, p: Paint, w: float, h: float):
        changed = sum(not same(f.get(self.shell), f.default()) for f in FOLDERS)
        self.header(p, [_("Folders"), ngettext("{n} place", "{n} places", len(FOLDERS)).format(n=len(FOLDERS)),
                        ngettext("{n} folder changed", "{n} folders changed", changed).format(n=changed) if changed
                        else _("all default")])

        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, Y = px0 + 28, py0 + 22
        self.label(p, X, Y, _("WHERE THINGS ARE SAVED, AND THE GAME FOLDERS READ"), px1 - px0 - 56)
        X1 = px1 - 28
        LW = min(380, (X1 - X) * 0.3)                  # title + what it is
        y = Y + 34
        # rows share the panel's height: 2-line descriptions when there is room, 1 line, else none (a row is never
        # lower than its 38-high folder box)
        # lower, down to 23-high rows with smaller boxes in a short window (150 % on a 1080p screen)
        if (py1 - 16 - y) / len(FOLDERS) < 40:
            y -= 6
        rh = max(23, min(84, (py1 - 16 - y) / len(FOLDERS)))
        what_lines = 2 if rh >= 58 else 1 if rh >= 44 else 0
        bh = min(38, rh - 2)
        for i, f in enumerate(FOLDERS):
            if i:
                p.rect((X, y - (8 if rh >= 40 else 1.5), X1, y - (7 if rh >= 40 else 0.5)), (255, 255, 255, 22))
            self.folder_row(p, f, X, X1, y, LW, what_lines, bh)
            y += rh
        self.notices(p, w, h, self.message or _("Every folder Honkai Studio saves into. Change… picks another one; "
                                                "files already saved stay where they are."))

    def folder_row(self, p: Paint, f, X: float, X1: float, y: float, LW: float, what_lines: int, bh: float = 38):
        """One folder: its name (and what it is, in what_lines lines), the folder, Change… / Open / Default.
        bh high (38; less in a short window), plus the description lines under the name when what_lines."""
        BW = (110, 84, 96)                             # Change…, Open, Default
        gap = 8
        ts, fs = (11, 10) if bh >= 30 else (9, 9)
        bx = X1 - sum(BW) - gap * 2
        got = f.get(self.shell)
        folder = str(Path(got)) if got else ""
        default = bool(folder) and same(folder, f.default())
        if what_lines:
            p.text(X, y + 4, self.fit(f.title, 11, "semi", LW - 16), 11, "semi")
            p.text(X, y + 26, f.what, 8, fill=DIM, width=LW - 16, lines=what_lines)
        else:
            p.text(X, y + bh / 2, self.fit(f.title, ts, "semi", LW - 16), ts, "semi", anchor="w")
        box = (X + LW, y, bx - 14, y + bh)
        p.glass(box, 10, tint=(10, 8, 30, 110))
        tag = self.fit(_("default"), 8, "", 90) if default else ""
        tag_w = p.tw(tag, 8) + 24 if default else 0
        p.icon(box[0] + 18, y + bh / 2, "folder", 11 if bh >= 30 else 9, GOLD_HEX)
        if folder:
            p.text(box[0] + 36, y + bh / 2, self.short(folder, fs, "semi", box[2] - box[0] - 50 - tag_w), fs,
                   "semi", anchor="w")
        else:
            p.text(box[0] + 36, y + bh / 2, self.fit(_("Not found: Change… to pick it"), fs, "", box[2] - box[0] - 50),
                   fs, fill=FAINT, anchor="w")
        if default:
            p.text(box[2] - 12, y + bh / 2, tag, 8, fill=FAINT, anchor="e")
        b = bx
        self.pill_button(p, (b, y + 2, b + BW[0], y + bh - 2), _("Change…"), lambda f=f: self.pick_folder(f),
                         f"{f.key}:pick", size=9)
        b += BW[0] + gap
        if folder:
            self.pill_button(p, (b, y + 2, b + BW[1], y + bh - 2), _("Open"),
                             lambda d=folder, c=not f.reads: self.open_folder(d, c), f"{f.key}:open", size=9)
        b += BW[1] + gap
        if folder and not default:
            self.pill_button(p, (b, y + 2, b + BW[2], y + bh - 2), _("Default"), lambda f=f: self.set_folder(f, ""),
                             f"{f.key}:default", size=9)
