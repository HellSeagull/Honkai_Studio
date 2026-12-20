"""Library mode: the pictures the Card step uses (characters, bosses, weapons...), per game.

Left: one tab per kind, a search box and the entries as a grid. Right: the chosen entry: its picture, name,
short name, tags, type, default weapon / stigmata (kinds linked in library.json "defaults"), and every picture
it has, per style (how it looks in each template). What it can do:
  Make default / Own entry / Recycle         on the chosen picture
  Add picture… (Ctrl+V pastes one) / Merge into… / Recycle entry    on the entry
Every change is saved to Template_Generator/games/<GAME>/library.json at once; edits made to that file outside
the app are read again by themselves. Nothing is deleted for good: pictures go to the Recycle Bin.

A character / boss / King has everything the other pages need in one place (New, or New entry from a game picture,
pre-filled from the game's names): name and short name, other names ("aliases": OCR boss titles, card texts), hashtags
(also its descriptions.json line, made when it is named, so descriptions and character cards know it) and YouTube
tags (videomaker/gamedata.py: shared games/<GAME>/gamedata.json "tag_names", yours saved in user_settings.json
"game_data").

Entries | From game (toggle next to the title): From game browses the pictures taken from the game's own files
(animestudio/work/library, see animestudio/staging.py): Update from game (runs animestudio.gamelib in a Job, with
Cancel), one tab per category (games.json "staging"), a ★ tab with the pictures that fit the chosen entry, a New
tab (not there at the previous update), search (Ctrl+F). A picture is copied into an entry (Add to <entry> /
Add to… / New entry); the staging files are never moved or deleted.
"""
from __future__ import annotations

import hashlib
import os
import queue
import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox

from PIL import Image, ImageDraw, ImageGrab

from studio import appearance as ap
from studio.canvaspage import CanvasPage, ScrollDrag
from studio.i18n import N_, _, ngettext
from studio.switcher import draw_switch, mode_name
from studio.jobs import Job
from studio.watch import watch
from animestudio import gamelib
from animestudio.cli import Cancelled
from animestudio.staging import Staging, norm
from Template_Generator.library.lib import Library, games
from studio.look import SIDE_W, SIDEBAR, DIM, FAINT, GOLD, GOLD_HEX, WHITE, YELLOW, Paint, backdrop, ribbon_band
from videomaker.launcher import Recordings
from videomaker.cardstep import generator
from videomaker import gamedata
from videomaker.description import fold
from videomaker.tgpage import PANEL_TINT

GAME_NAMES = {"HI3": "Honkai Impact 3rd", "HSR": "Star Rail"}
DETAIL_W = 430
TILE_W, TILE_H, TILE_PIC, GAP = 124, 156, 116, 12
FIELD_BG, FIELD_EDGE, FIELD_FOCUS = "#231d4e", "#4b4385", "#f6d77a"
LABELS = {"name": N_("Name"), "short": N_("Short name"), "aliases": N_("Other names"), "tags": N_("Hashtags"),
          "youtube": N_("YouTube tags")}
SAVED = {"name": N_("{name}: name saved."), "short": N_("{name}: short name saved."),
         "tags": N_("{name}: hashtags saved.")}


def pics_types():
    return [(_("Pictures"), "*.png *.jpg *.jpeg *.webp *.bmp"), (_("All files"), "*.*")]
DESC_GROUPS = {"character": "Characters", "boss": "Bosses", "king": "Bosses"}   # kinds known to descriptions.json
SS = 3


def _rr(w, h, r, color) -> Image.Image:
    big = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r * SS, fill=color)
    return big.resize((w, h), Image.LANCZOS)


class LibraryPage(CanvasPage, tk.Frame):
    preload = False      # not built ahead: its first picture opens every thumbnail on screen, repainting as they come
    round_button = Recordings.round_button
    fit = Recordings.fit

    def __init__(self, master):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.hits: list = []
        self.hover_key = None
        self.message = ""
        self._fonts: dict = {}
        self._base = None
        self._job = None
        self._tiles: dict = {}
        self.entries: dict = {}
        self.games = games()
        self.game = self.games[0] if self.games else ""
        self.lib: Library | None = None
        self.kind = ""
        self.search = ""
        self.scroll = 0
        self.max_scroll = 0
        self.sel: dict | None = None
        self.dirty: set = set()                # (entry, field) typed in but not saved yet (saved on leaving it)
        self.fresh: dict | None = None         # the entry just made with New (its short name follows its name)
        self.pic: tuple | None = None          # (style, rel) shown big
        self.add_style = ""
        self.picker: dict | None = None        # Merge into… / default weapon…: the grid picks instead
        self.thumbs: dict = {}                 # (game, rel, size) -> Image | None
        self.sized: dict = {}
        self.wanted: set = set()
        self.calls: queue.Queue = queue.Queue()
        self.pool = ThreadPoolExecutor(max_workers=4)
        # From game: the staging library (animestudio/work/library)
        self.view = "entries"                  # or "game"
        self.stg: Staging | None = None
        self.gcat = ""                         # category key, "match" (fits the chosen entry) or "new"
        self.gsearch = ""
        self.gscroll = 0
        self.gpic = None                       # staging Pic chosen
        self.upd: dict | None = None           # Update from game running: job, status, done, total
        self.need_settings = False             # a game folder is missing: offer Settings › Folders
        self.stg_visible: set = set()          # staging thumbnails on screen (others aren't loaded)
        self._matches = (None, [])
        self.keys = [("<Control-v>", lambda e: self.paste()), ("<Escape>", lambda e: self.escape()),
                     ("<Control-f>", lambda e: self.focus_search())]
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.init_canvas_page()
        self.open_game(self.game)
        watch(self, gamelib.LIBRARY / "index.json", self.reload_staging)
        self.after(60, self.poll)

    # ------------------------------------------------------------ data
    def open_game(self, game: str):
        self.game = game
        self.sel, self.pic, self.picker, self.scroll, self.message = None, None, None, 0, ""
        if not game:
            self.lib = None
            return
        self.lib = Library.load(game)
        self.load_staging()
        kinds = self.lib.kinds_used()
        self.kind = self.kind if self.kind in kinds else (kinds[0] if kinds else "")
        watch(self, self.lib.file, lambda g=game: self.reload(g))
        self.redraw_later()

    def reload(self, game):
        if game != self.game:
            return
        sel = (self.sel["kind"], self.sel["id"]) if self.sel else None
        try:
            self.lib = Library.load(game)
        except (OSError, ValueError) as e:
            self.message = _("⚠ library.json can't be read ({error}); fix it and it is read again.").format(error=e)
            return self.redraw_later()
        self.sel = self.lib.get(*sel) if sel else None
        self.message = _("library.json changed: read again.")
        self.redraw_later()

    def changed(self, msg: str = ""):
        try:
            self.lib.save()
            self.message = msg
        except OSError as e:
            self.message = _("⚠ library.json could not be saved: {error}").format(error=e)
        self.redraw_later()

    def select(self, it: dict | None):
        self.sel = it
        self.pic = None
        if it:
            pics = it.get("pictures", {})
            style = next((s for s in pics if pics[s]), None)
            self.pic = (style, pics[style][0]) if style else None
            self.add_style = style or (self.lib.styles(it["kind"]) or ["default"])[0]
        self.redraw_later()

    def show_kind(self, kind: str):
        if kind != self.kind:
            order = self.lib.kinds_used()
            self.slide(1 if self.kind not in order or order.index(kind) > order.index(self.kind) else -1)
            self.kind, self.scroll, self.picker = kind, 0, None
            self.redraw_later()

    # ------------------------------------------------------------ From game: the staging library
    def load_staging(self):
        try:
            self.stg = Staging.load(self.game)
        except Exception as e:                  # a broken staging folder must not take the Library down
            self.stg, self.message = None, _("⚠ The pictures from the game can't be read: {error}").format(error=e)
        self.gpic, self.gscroll, self._matches = None, 0, (None, [])
        self.thumbs = {k: v for k, v in self.thumbs.items() if k[0] != "stg"}
        self.sized = {k: v for k, v in self.sized.items() if k[0][0] != "stg"}
        cats = [c for c, _x, _y in self.stg.categories] if self.stg else []
        if self.gcat not in cats + ["match", "new"]:
            self.gcat = cats[0] if cats else ""

    def reload_staging(self):
        """index.json changed (an update from the command line): read again, unless our own update runs."""
        if self.upd is None and self.lib:
            self.load_staging()
            self.redraw_later()

    def show_view(self, view: str):
        if view == self.view:
            return
        self.slide(1 if view == "game" else -1)
        self.view, self.picker = view, None
        if view == "game" and self.sel and self.matches():
            self.gcat, self.gscroll = "match", 0
        self.redraw_later()

    def focus_search(self):
        e = self.entries.get("gsearch" if self.view == "game" and not self.picker else "search")
        if e:
            e[0].focus_set()
            e[0].select_range(0, "end")

    def matches(self) -> list:
        """Staging pictures that fit the chosen entry (its name / short name), best first."""
        it = self.sel
        if not self.stg or not it:
            return []
        key = (id(self.stg), id(it), it.get("name"), it.get("short"))
        if self._matches[0] != key:
            self._matches = (key, self.stg.matches(it.get("name", ""), it.get("short", "")))
        return self._matches[1]

    def gpictures(self) -> list:
        if self.gcat == "match":
            q = self.gsearch.casefold().split()
            return [p for p in self.matches() if all(w in p.key for w in q)]
        return self.stg.pictures(self.gcat, self.gsearch)

    def show_gcat(self, cat: str):
        if cat != self.gcat:
            self.gcat, self.gscroll = cat, 0
            self.redraw_later()

    def set_gsearch(self, text, final):
        if text != self.gsearch:
            self.gsearch, self.gscroll = text, 0
            self.redraw_later()

    def choose_gpic(self, pic):
        self.gpic = None if pic is self.gpic else pic
        self.redraw_later()

    def default_style(self, it: dict) -> str:
        pics = it.get("pictures", {})
        return next((s for s in pics if pics[s]), None) or (self.lib.styles(it["kind"]) or ["default"])[0]

    def add_staging(self, it: dict, pic, style: str | None = None, msg: str = ""):
        """Copy a staging picture into an entry (lib.add_picture: Template_Generator/games/<GAME>/pictures)."""
        style = style or self.default_style(it)
        try:
            with Image.open(pic.path) as im:
                im.load()
                rel = self.lib.add_picture(it, style, im, pic.name)
        except (OSError, ValueError) as e:
            self.message = _("⚠ {name} can't be read ({error}): run Update from game again.").format(name=Path(pic.rel).name, error=e)
            return self.redraw_later()
        if it is not self.sel:
            self.select(it)
        self.pic, self.add_style = (style, rel), style
        self.changed(msg or _("{pic} added to {name} ({style}).").format(pic=pic.name, name=it["name"], style=style))

    def add_staging_to(self, pic):
        """Add to…: the grid lists the entries of the picture's kind; the one clicked gets it."""
        kind = self.stg.kind_of(pic.category)
        kind = kind if kind in self.lib.kinds else (self.sel["kind"] if self.sel else self.kind)

        def done(target):
            self.picker = None
            self.slide(-1)
            self.add_staging(target, pic)
        self.pick_for(_("Add {pic} to…").format(pic=pic.name), kind, done)

    def new_from_staging(self, pic):
        """New entry named after the picture (games.json says which field and kind); if an entry of that name is
        already there, the picture goes to it instead."""
        kind = self.stg.kind_of(pic.category)
        kind = kind if kind in self.lib.kinds else self.kind
        name = self.stg.entry_name(pic)
        same = next((it for it in self.lib.of_kind(kind) if norm(it.get("name", "")) == norm(name)
                     or norm(it.get("short", "")) == norm(name)), None)
        if same:
            return self.add_staging(same, pic, msg=_("{name} was already there: {pic} added to it.").format(name=same["name"], pic=pic.name))
        it = self.lib.new_item(kind, name)
        other = [str(pic.meta.get(f) or "").strip() for f in self.stg.alias_fields(pic)]
        other = [o for o in dict.fromkeys(other) if o and norm(o) != norm(name)]
        if other:                                   # its other names, from the game's own data (a battlesuit's)
            it["aliases"] = other
        self.kind = kind
        self.add_staging(it, pic, (self.lib.styles(kind) or ["default"])[0],
                         msg=_("New {kind} {name}: check its short name, other names, tags and type.").format(
                             kind=self.lib.one(kind).lower(), name=name))

    # -- Update from game (a Job: the extraction runs in a thread, its news comes back here)
    def start_update(self):
        if self.upd or not self.stg:
            return
        game, title = self.game, self.stg.info.get("title", self.game)
        kinds = gamelib.folder_kinds(game)           # Star Rail: no data cache (names come from its install)
        install = gamelib.folder(game, "game")
        cache = gamelib.folder(game, "cache") if "cache" in kinds else ""
        no_game, no_cache = not install, "cache" in kinds and not cache
        if no_game or no_cache:
            self.need_settings = True
            if no_game and no_cache:
                self.message = _("⚠ {title} folder and its data cache not found: set them in Settings › Folders.").format(
                    title=title)
            elif no_game:
                self.message = _("⚠ {title} folder not found: set it in Settings › Folders.").format(title=title)
            else:
                self.message = _("⚠ Its data cache not found: set it in Settings › Folders.")
            return self.redraw_later()
        self.need_settings, self.message = False, ""
        self.upd = {"status": N_("Starting…"), "done": 0, "total": 0, "stopping": False}

        def work(job):
            return gamelib.update_from_game(game, install, cache, status=job.status, progress=job.progress,
                                            stop=job.stop)
        self.upd["job"] = Job(self, work, on_status=self._upd_status, on_progress=self._upd_progress,
                              on_done=self._upd_done, on_error=self._upd_error)
        self.redraw_later()

    def cancel_update(self):
        if self.upd:
            self.upd["job"].cancel()
            self.upd["stopping"] = True
            self.redraw_later()

    @staticmethod
    def _when(st) -> str:
        """When the library was updated, the month in the interface language (the abbreviation only in English)."""
        if not st.updated:
            return ""
        from studio import i18n
        t = time.localtime(st.updated)
        month = i18n.month_name(t.tm_mon)
        return f"{t.tm_mday:02d} {month[:3] if i18n.current() == 'en' else month} {t.tm_year} {t.tm_hour:02d}:{t.tm_min:02d}"

    def _upd_status(self, text):
        if self.upd and not self.upd["stopping"]:
            self.upd["status"] = text
            self.redraw_later()

    def _upd_progress(self, done, total):
        if self.upd:
            self.upd["done"], self.upd["total"] = done, total
            self.redraw_later()

    def _upd_done(self, summary):
        self.upd = None
        self.load_staging()
        new = self.stg.new_count() if self.stg else 0
        n = summary.get("game_files", 0)
        if self.stg and self.stg.has_prev:
            self.message = ngettext("Updated: {n} picture, {new} new.", "Updated: {n} pictures, {new} new.", n).format(
                n=n, new=new)
        else:
            self.message = ngettext("Updated: {n} picture.", "Updated: {n} pictures.", n).format(n=n)
        self.redraw_later()

    def _upd_error(self, e):
        self.upd = None
        self.load_staging()
        if isinstance(e, Cancelled):
            if self.stg and self.stg.ready:
                self.message = _("Update stopped.")
            else:
                self.message = _("Update stopped. Update from game again to get the pictures.")
        else:
            first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
            self.need_settings = "Settings" in first or "not found" in first
            self.message = _("⚠ Update failed: {error}").format(error=gamelib.tr_status(first, _))
        self.redraw_later()

    def open_settings(self):
        self.shell.switch("settings")
        view = getattr(self.shell, "views", {}).get("settings")
        if view is not None and hasattr(view, "show_page"):
            view.show_page("folders")

    def can_close(self) -> bool:
        if self.upd:                            # the CLI / scripts are killed at their next line
            self.upd["job"].cancel()
        return True

    # ------------------------------------------------------------ thumbnails (loaded in the background)
    def thumb(self, rel: str, px: int, size: int = 256, stg: bool = False) -> Image.Image | None:
        """The picture fitted in px × px (pixels), or None while it loads. stg: a staging picture."""
        key = ("stg" if stg else self.game, rel, size)
        base = self.thumbs.get(key)
        if base is None:
            if key not in self.thumbs and key not in self.wanted:
                self.wanted.add(key)
                if stg:
                    self.pool.submit(self._load_stg, key)
                else:
                    lib = self.lib
                    self.pool.submit(self._load, lib, key)
            return None
        if base is False:                                   # unreadable picture
            return False
        sk = (key, px)
        im = self.sized.get(sk)
        if im is None:
            im = base.copy()
            scale = min(px / im.width, px / im.height)
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
            if len(self.sized) > 1500:
                self.sized.clear()
            self.sized[sk] = im
        return im

    def _load(self, lib, key):
        im = lib.thumb(key[1], key[2])
        self.calls.put(lambda: self._loaded(key, im))

    def _load_stg(self, key):
        """A staging thumbnail, cached in work/.thumbs. Skipped if it scrolled out of sight meanwhile (asked again
        when it comes back)."""
        rel, size = key[1], key[2]
        if rel not in self.stg_visible:
            self.calls.put(lambda: self.wanted.discard(key))
            return
        src = gamelib.LIBRARY / rel
        im = None
        try:
            st = src.stat()
            h = hashlib.md5(f"{rel}|{st.st_mtime_ns}|{st.st_size}|{size}".encode()).hexdigest()[:16]
            cache = gamelib.WORK / ".thumbs" / f"{h}.png"
            try:
                with Image.open(cache) as c:
                    im = c.convert("RGBA")
            except (OSError, ValueError):
                with Image.open(src) as o:
                    im = o.convert("RGBA")
                im.thumbnail((size, size), Image.LANCZOS)
                try:
                    cache.parent.mkdir(exist_ok=True)
                    tmp = cache.with_name(f"{cache.stem}.{os.getpid()}.tmp.png")
                    im.save(tmp)
                    os.replace(tmp, cache)
                except OSError:
                    pass
        except (OSError, ValueError):
            im = None
        self.calls.put(lambda: self._loaded(key, im))

    def _loaded(self, key, im):
        self.wanted.discard(key)
        self.thumbs[key] = im if im is not None else False

    def poll(self):
        got = False
        while True:
            try:
                self.calls.get_nowait()()
                got = True
            except queue.Empty:
                break
        if got and not self.wanted:
            self.redraw_later()
        elif got and not self._job:
            self._job = self.after(120, self.redraw)        # a few at a time while many still load
        self.after(60, self.poll)

    # ------------------------------------------------------------ entries (text fields)
    def entry(self, key, box, value, apply, ident=None):
        got = self.entries.get(key)
        if got is None:
            frame = tk.Frame(self.cv, bg=FIELD_BG, highlightthickness=1, highlightbackground=FIELD_EDGE,
                             highlightcolor=FIELD_FOCUS)
            e = tk.Entry(frame, bg=FIELD_BG, fg=WHITE, insertbackground=WHITE, relief="flat", bd=0,
                         font=("Segoe UI", 10), highlightthickness=0, selectbackground="#5a4ea0",
                         selectforeground=WHITE)
            e.pack(fill="both", expand=True, padx=round(6 * self.k))
            e.frame, e.ident = frame, object()
            e.bind("<KeyRelease>", lambda ev, k=key: self._typed(k), add="+")
            e.bind("<FocusOut>", lambda ev, k=key: self._typed(k, final=True), add="+")
            e.bind("<Return>", lambda ev: self.cv.focus_set())
            e.bind("<Escape>", lambda ev: self.cv.focus_set())
            got = self.entries[key] = [e, apply]
        e = got[0]
        got[1] = apply
        try:
            focused = self.focus_get() is e
        except (tk.TclError, KeyError):
            focused = False
        if e.ident != ident or (not focused and e.get() != value):
            e.delete(0, "end")
            e.insert(0, value)
            e.ident = ident
        self.widgets.append((e.frame, box))

    def _typed(self, key, final=False):
        e, apply = self.entries[key]
        apply(e.get(), final)

    # ------------------------------------------------------------ actions
    @staticmethod
    def saved_text(it, field) -> str:
        return _(SAVED.get(field, N_("{name}: other names saved."))).format(name=it.get("name"))

    def set_field(self, it, field, final):
        def apply(text, done):
            text = text.strip()
            if (it.get(field) or "") == text:
                if done and (id(it), field) in self.dirty:     # typed live, saved when the field is left
                    self.dirty.discard((id(it), field))
                    self.describe(it, it.get("tags", "") if field == "tags" else None)
                    self.changed(self.saved_text(it, field))
                return
            if not done:
                self.dirty.add((id(it), field))
            if field == "name" and it is self.fresh and it.get("short") == it.get("name") and text:
                it["short"] = text                  # a new entry's short name follows its name until set
                self.redraw_later()
            if text:
                it[field] = text
            else:
                it.pop(field, None)
            if done:
                self.dirty.discard((id(it), field))
                self.describe(it, it.get("tags", "") if field == "tags" else None)
                self.changed(self.saved_text(it, field))
        return apply

    # -- a character / boss in one place: the Library entry, its descriptions.json entry (description names and
    #    hashtags), its YouTube tags (games/<GAME>/gamedata.json + yours in user_settings.json "game_data")
    def group(self, it) -> str:
        """The descriptions.json group of an entry's kind ("Characters" / "Bosses"), "" for weapons, logos…"""
        return DESC_GROUPS.get(it.get("kind", ""), "")

    def desc_key(self, it, data=None) -> str:
        """The entry's key in descriptions.json (spelled as that file has it), "" if it has none yet."""
        grp = self.group(it)
        if not grp:
            return ""
        yd = generator().yd
        data = yd.load() if data is None else data
        for n in (it.get("short"), it.get("name"), it.get("id")):
            for k in (yd.key_for(n, grp), n) if n else ():
                got = yd.find(data, self.game, grp, k)
                if got:
                    return got
        return ""

    def describe(self, it, tags: str | None = None):
        """A named character / boss gets its line in descriptions.json (so descriptions, tags and character cards
        know it); tags = its hashtags typed here. Never renames or removes a line."""
        grp = self.group(it)
        name = (it.get("name") or "").strip()
        if not grp or not name or name == "New":
            return
        try:
            yd = generator().yd
            data = yd.load()
            short = (it.get("short") or "").strip()
            key = self.desc_key(it, data) or (short if short and short != "New" else name)
            e = data.setdefault(self.game, {}).setdefault(grp, {}).get(key)
            changed = e is None
            e = data[self.game][grp].setdefault(key, {"label": "", "tags": ""})
            if grp == "Characters" and not e.get("name") and name != key:
                e["name"], changed = name, True
            if tags is not None and " ".join(tags.split()) != e.get("tags", ""):
                e["tags"], changed = " ".join(tags.split()), True
            if changed:
                yd.save(data)
        except Exception as err:
            self.message = _("⚠ descriptions.json could not be saved: {error}").format(error=err)

    def yt_tags(self, it) -> str:
        """Its YouTube tags as the descriptions will use them (shared + yours), "" if none are set."""
        names = gamedata.tag_names(self.game)
        f = {fold(k): v for k, v in names.items()}
        for n in (self.desc_key(it), it.get("short"), it.get("name")):
            if n and fold(n) in f:
                return f[fold(n)]
        return ""

    def set_yt(self, it):
        def apply(text, done):
            if not done or " ".join(text.split()) == " ".join(self.yt_tags(it).split()):
                return
            self.describe(it)
            key = self.desc_key(it) or (it.get("short") or it.get("name") or "").strip()
            if not key or key == "New":
                return
            try:
                gamedata.set_youtube_tags(self.game, key, text)
                self.message = _("{name}: YouTube tags saved (yours, in user_settings.json).").format(name=it.get("name"))
            except Exception as err:
                self.message = _("⚠ YouTube tags could not be saved: {error}").format(error=err)
            self.redraw_later()
        return apply

    def set_aliases(self, it):
        def apply(text, done):
            names = [n.strip() for n in text.split(",") if n.strip()]
            if names == list(it.get("aliases") or []):
                if done and (id(it), "aliases") in self.dirty:
                    self.dirty.discard((id(it), "aliases"))
                    self.changed(self.saved_text(it, "aliases"))
                return
            if not done:
                self.dirty.add((id(it), "aliases"))
            if names:
                it["aliases"] = names
            else:
                it.pop("aliases", None)
            if done:
                self.changed(self.saved_text(it, "aliases"))
        return apply

    def set_search(self, text, final):
        if text != self.search:
            self.search, self.scroll = text, 0
            self.redraw_later()

    def set_type(self, it, t):
        if it.get("type") == t:
            it.pop("type")
        else:
            it["type"] = t
        if it.get("type"):
            self.changed(_("{name}: type {type}.").format(name=it["name"], type=it["type"]))
        else:
            self.changed(_("{name}: type cleared.").format(name=it["name"]))

    def new_entry(self):
        it = self.fresh = self.lib.new_item(self.kind, "New")
        self.select(it)
        self.search = ""
        if self.group(it):
            self.changed(_("New {kind}: its name, short name, other names, hashtags and YouTube tags on the right, "
                           "then Add picture… or Ctrl+V (or From game › Add to).").format(
                               kind=self.lib.one(self.kind).lower()))
        else:
            self.changed(_("New entry: name it, then Add picture… or paste one (Ctrl+V)."))

    def pick_for(self, title, kind, on_pick, allow_none=False, exclude=None):
        self.picker = {"title": title, "kind": kind, "on_pick": on_pick, "none": allow_none, "exclude": exclude,
                       "scroll": 0}
        self.slide(1)
        self.redraw_later()

    def escape(self):
        if self.picker:
            self.picker = None
            self.slide(-1)
            self.redraw_later()
        elif self.view == "game" and self.gpic:
            self.gpic = None
            self.redraw_later()
        else:
            self.cv.focus_set()

    def merge(self, it):
        def done(target):
            self.lib.merge(it, target)
            self.picker = None
            self.select(target)
            self.changed(_("{name} merged into {target}.").format(name=it["name"], target=target["name"]))
        self.pick_for(_("Merge {name} into…").format(name=it["name"]), it["kind"], done, exclude=it)

    def set_default(self, it, kind):
        def done(target):
            if target is None:
                it.pop(kind, None)
            else:
                it[kind] = target["id"]
            self.picker = None
            if target:
                self.changed(_("{name}: {kind} {target}.").format(name=it["name"], kind=self.lib.one(kind).lower(),
                                                                  target=target["name"]))
            else:
                self.changed(_("{name}: {kind} cleared.").format(name=it["name"], kind=self.lib.one(kind).lower()))
        self.pick_for(_("Default {kind} of {name}").format(kind=self.lib.one(kind).lower(), name=it["name"]), kind, done,
                      allow_none=True)

    def make_default(self, it, style, rel):
        self.lib.make_default(it, style, rel)
        self.changed(_("{name}: this picture is now the first for {style}.").format(name=it["name"], style=style))

    def own_entry(self, it, style, rel):
        new = self.lib.split(it, style, rel)
        self.select(new)
        self.changed(_("New entry {name} with that picture: rename it, or Merge into… another.").format(name=new["name"]))

    def recycle_picture(self, it, style, rel):
        if self.lib.recycle_picture(it, style, rel):
            self.select(it)
            self.changed(_("Picture sent to the Recycle Bin ({name}).").format(name=Path(rel).name))
        else:
            self.message = _("⚠ {name} couldn't go to the Recycle Bin (is it open somewhere?).").format(name=Path(rel).name)
            self.redraw_later()

    def recycle_entry(self, it):
        import copy
        from videomaker.cleanup import keep_deleted
        name = it["name"]
        n = sum(len(ps) for ps in it.get("pictures", {}).values())
        pics = (ngettext("Its {n} picture goes to the Recycle Bin.", "Its {n} pictures go to the Recycle Bin.", n).format(n=n)
                if n else _("It has no pictures."))
        if not messagebox.askyesno(_("Recycle"), _(
                "Remove {name} from the library?\n\nIts name, tags, other names and links are lost. {pictures} The "
                "entry itself is kept in library.deleted.json next to library.json, so it can be copied back by "
                "hand.").format(name=name, pictures=pics), parent=self):
            return
        try:
            keep_deleted(self.lib.file, {"entry": copy.deepcopy(it)})
        except OSError as e:
            self.message = _("⚠ {name} was not removed: library.deleted.json could not be written ({error}).").format(
                name=name, error=e)
            return self.redraw_later()
        if self.lib.recycle_item(it):
            self.select(None)
            self.changed(_("{name} removed; its pictures are in the Recycle Bin.").format(name=name))
        else:
            self.message = _("⚠ Some pictures of {name} couldn't go to the Recycle Bin.").format(name=name)
            self.changed(self.message)

    def cycle_style(self, d):
        styles = self.lib.styles(self.sel["kind"]) or ["default"]
        i = styles.index(self.add_style) if self.add_style in styles else 0
        self.add_style = styles[(i + d) % len(styles)]
        self.redraw_later()

    def add_files(self):
        if not self.sel:
            return
        files = filedialog.askopenfilenames(parent=self, title=_("Pictures for {name} ({style})").format(name=self.sel["name"], style=self.add_style),
                                            filetypes=pics_types())
        added = 0
        for f in files:
            try:
                im = Image.open(f)
                im.load()
            except (OSError, ValueError):
                continue
            rel = self.lib.add_picture(self.sel, self.add_style, im, Path(f).stem)
            self.pic, added = (self.add_style, rel), added + 1
        if added:
            self.changed(ngettext("{n} picture added to {name} ({style}).", "{n} pictures added to {name} ({style}).", added).format(
                n=added, name=self.sel["name"], style=self.add_style))

    def paste(self):
        if self.focus_get().__class__ is tk.Entry:
            return
        if not self.sel:
            self.message = _("Choose an entry first (or + New), then paste its picture.")
            return self.redraw_later()
        try:
            got = ImageGrab.grabclipboard()
        except Exception:
            got = None
        name = self.sel.get("short") or self.sel["name"]
        if isinstance(got, list):
            f = next((f for f in got if Path(f).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp")), None)
            got = Image.open(f) if f else None
            name = Path(f).stem if f else name
        if got is None:
            self.message = _("⚠ No picture in the clipboard (copy one: right-click → Copy image).")
            return self.redraw_later()
        rel = self.lib.add_picture(self.sel, self.add_style, got, name)
        self.pic = (self.add_style, rel)
        self.changed(_("Pasted into {name} ({style}).").format(name=self.sel["name"], style=self.add_style))

    # ------------------------------------------------------------ events
    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key
        return None, None

    def on_click(self, e):
        fn, _x = self.hit(e)
        self.cv.focus_set()
        if fn:
            fn()

    def on_motion(self, e):
        fn, key = self.hit(e)
        cursor = "hand2" if fn and key else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, self.box_of(key))

    def set_scroll(self, v):
        """The scroll bar dragged (whole rows)."""
        v = max(0, min(self.max_scroll, round(v)))
        if self.picker:
            self.picker["scroll"] = v
        elif self.view == "game":
            self.gscroll = v
        else:
            self.scroll = v

    def on_wheel(self, e):
        step = -1 if e.delta > 0 else 1
        if self.picker:
            self.picker["scroll"] = max(0, min(self.max_scroll, self.picker["scroll"] + step))
        elif self.view == "game":
            self.gscroll = max(0, min(self.max_scroll, self.gscroll + step))
        else:
            self.scroll = max(0, min(self.max_scroll, self.scroll + step))
        self.redraw_later()

    def on_show(self):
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
                wall = Image.open(p).convert("RGB") if p else None
            except OSError:
                wall = None
            img = backdrop((W, H), wall, wallpaper=True)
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
        p = Paint(self.base(W, H), self.k, self._base[0])
        self.layout(p, W / self.k, H / self.k)
        self.present(p, self._base[1])

    def button(self, p, box, label, fn, key, main=False, size=9, icon=None):
        hot = self.hover_key == key
        if main:
            p.pill(box, YELLOW + (255,), False)
        else:
            p.pill(box, (255, 255, 255, 62 if hot else 30), False)
        cx = (box[0] + box[2]) / 2
        if icon:
            p.icon(box[0] + 18, (box[1] + box[3]) / 2, icon, 10, "#1c1a12" if main else WHITE)
            cx += 9
        p.text(cx, (box[1] + box[3]) / 2, self.fit(label, size, "semi", box[2] - box[0] - 12 - (18 if icon else 0)), size,
               "semi", fill="#1c1a12" if main else WHITE, anchor="center")
        self.hits.append((box, fn, key))

    def bw(self, p, label, size=9, icon=False) -> float:
        return p.tw(label, size, "semi") + 32 + (18 if icon else 0)

    def layout(self, p: Paint, w: float, h: float):
        draw_switch(self, p, "library")
        x0 = 128
        title = mode_name("library")
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        vx = x0 + p.tw(title, 30, "semi") + 28                       # Entries | From game
        for v, label in (("entries", _("Entries")), ("game", _("From game"))):
            bw = p.tw(label, 10, "semi") + 36
            box = (vx, 34, vx + bw, 68)
            on = v == self.view
            p.pill(box, (255, 255, 255, 235) if on else (255, 255, 255, 26))
            p.text((box[0] + box[2]) / 2, 51, label, 10, "semi", fill="#1c1838" if on else WHITE, anchor="center")
            if not on:
                self.hits.append((box, lambda v=v: self.show_view(v), f"vw:{v}"))
            vx = box[2] + 6
        # game pills, top right
        gx = w - 36
        for g in reversed(self.games):
            label = GAME_NAMES.get(g, g)
            bw = p.tw(label, 10, "semi") + 36
            box = (gx - bw, 34, gx, 68)
            on = g == self.game
            p.pill(box, (255, 255, 255, 235) if on else (255, 255, 255, 60 if self.hover_key == f"g:{g}" else 26))
            p.text((box[0] + box[2]) / 2, 51, label, 10, "semi", fill="#1c1838" if on else WHITE, anchor="center")
            if not on:
                self.hits.append((box, lambda g=g: self.open_game(g), f"g:{g}"))
            gx = box[0] - 8
        if not self.lib:
            p.text(x0, 120, _("No library yet: run Template_Generator\\library\\extract.py, or add a game folder with a "
                              "library.json under Template_Generator\\games."), 11, fill=DIM, width=w - x0 - 60, lines=3)
            return
        n_pics = sum(len(v) for it in self.lib.items for v in it.get("pictures", {}).values())
        band_w, band_h, by = 600, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        parts = [GAME_NAMES.get(self.game, self.game),
                 ngettext("{n} entry", "{n} entries", len(self.lib.items)).format(n=len(self.lib.items)),
                 ngettext("{n} picture", "{n} pictures", n_pics).format(n=n_pics)]
        if self.view == "game":
            parts = [GAME_NAMES.get(self.game, self.game), _("From game")]
            if self.stg and self.stg.ready:
                parts.append(ngettext("{n} picture", "{n} pictures", len(self.stg.pics)).format(n=len(self.stg.pics)))
                if self.stg.has_prev:
                    parts.append(_("{n} new").format(n=self.stg.new_count()))
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, self.fit("    ✦    ".join(parts), 11, "semi", band_w - 30), 11,
               "semi", anchor="center")
        if self.message:
            mx = x0 - 10 + band_w + 24
            p.text(mx, by + band_h / 2, self.message, 9, fill="#ff9f9f" if self.message.startswith("⚠") else DIM,
                   anchor="w", width=w - 36 - mx, lines=2)

        dx0 = w - 36 - DETAIL_W
        main = (120, 160, dx0 - 20, h - 24)
        p.glass(main, 20, tint=PANEL_TINT)
        if self.view == "game" and not self.picker:
            self.layout_game(p, main)
        else:
            self.stg_visible = set()
            self.layout_grid(p, main)
        detail = (dx0, 160, w - 36, h - 24)
        p.glass(detail, 20, tint=PANEL_TINT)
        self.layout_detail(p, detail)

    # -- the grid (entries of a kind, or the picker's)
    def layout_grid(self, p, box):
        px0, py0, px1, py1 = box
        X, X1 = px0 + 24, px1 - 24
        y = py0 + 20
        pk = self.picker
        if pk:
            p.text(X, y + 15, pk["title"], 13, "semi", anchor="w", width=X1 - X - 140, lines=1)
            cw = self.bw(p, _("Cancel"))
            self.button(p, (X1 - cw, y, X1, y + 30), _("Cancel"), self.escape, "pk-cancel")
            kind = pk["kind"]
        else:
            kind = self.kind
            tx = X
            for k in self.lib.kinds_used():
                label = f"{self.lib.label(k)}  {sum(1 for it in self.lib.items if it['kind'] == k)}"
                tw = p.tw(label, 10, "semi") + 28
                if tx + tw > X1 - 345:
                    break
                tb = (tx, y, tx + tw, y + 30)
                on = k == self.kind
                p.pill(tb, (255, 255, 255, 235) if on else (255, 255, 255, 60 if self.hover_key == f"k:{k}" else 22))
                p.text(tx + tw / 2, y + 15, label, 10, "semi", fill="#1c1838" if on else WHITE, anchor="center")
                if not on:
                    self.hits.append((tb, lambda k=k: self.show_kind(k), f"k:{k}"))
                tx += tw + 6
            nw = self.bw(p, _("New"), icon=True)
            self.button(p, (X1 - nw, y, X1, y + 30), _("New"), self.new_entry, "new", icon="add")
            sx1 = X1 - nw - 10
            self.entry("search", (sx1 - 200, y, sx1, y + 30), self.search, self.set_search)
            p.icon(sx1 - 214, y + 15, "\ue721", 11, DIM)                       # magnifier
        y += 46
        items = self.lib.of_kind(kind, "" if pk else self.search)
        tiles = ([None] if pk and pk["none"] else []) + [it for it in items if not (pk and it is pk["exclude"])]
        cols = max(1, int((X1 - X + GAP) // (TILE_W + GAP)))
        rows_vis = max(1, int((py1 - 16 - y + GAP) // (TILE_H + GAP)))
        rows = (len(tiles) + cols - 1) // cols
        self.max_scroll = max(0, rows - rows_vis)
        scroll = min(pk["scroll"] if pk else self.scroll, self.max_scroll)
        if pk:
            pk["scroll"] = scroll
        else:
            self.scroll = scroll
        if not tiles:
            p.text(X, y + 4, self.fit(_("Nothing here.") if pk else _("Nothing here.  + New adds an entry."), 10, "", X1 - X),
                   10, fill=FAINT)
        gx0 = X + (X1 - X - (cols * (TILE_W + GAP) - GAP)) / 2
        for i, it in enumerate(tiles[scroll * cols:(scroll + rows_vis) * cols]):
            r, c = divmod(i, cols)
            tx, ty = gx0 + c * (TILE_W + GAP), y + r * (TILE_H + GAP)
            self.tile(p, tx, ty, it, pk)
        if self.max_scroll:
            top, bot = y, py1 - 16
            th = max(30, (bot - top) * rows_vis / rows)
            t = top + (bot - top - th) * scroll / self.max_scroll
            p.rect((px1 - 12, t, px1 - 8, t + th), (255, 255, 255, 70))
            ScrollDrag((px1 - 12, top, px1 - 8, bot), (t, t + th), self.max_scroll, self.set_scroll).add(self)

    def tile(self, p, tx, ty, it, pk):
        key = f"t:{it['id'] if it else '-none-'}"
        on = it is not None and it is self.sel and not pk
        hot = self.hover_key == key
        TW, TH = p.K(TILE_W), p.K(TILE_H)
        bg = self._tiles.get((TW, TH, hot))
        if bg is None:
            bg = self._tiles[(TW, TH, hot)] = _rr(TW, TH, p.K(12), (255, 255, 255, 34 if hot else 16))
        p.composite(bg, p.K(tx), p.K(ty))
        if on:
            p.outline((tx, ty, tx + TILE_W, ty + TILE_H), 12, GOLD + (255,), 2)
        if it is None:
            p.icon(tx + TILE_W / 2, ty + TILE_PIC / 2 + 4, "close", 22, FAINT)
            p.text(tx + TILE_W / 2, ty + TILE_H - 22, _("None"), 9, "semi", fill=DIM, anchor="center")
            self.hits.append(((tx, ty, tx + TILE_W, ty + TILE_H), lambda: pk["on_pick"](None), key))
            return
        rel = Library.first_picture(it)
        if rel:
            im = self.thumb(rel, p.K(TILE_PIC - 8))
            if im:
                p.composite(im, p.K(tx + TILE_W / 2) - im.width // 2, p.K(ty + 4 + TILE_PIC / 2) - im.height // 2)
            elif im is None and (self.game, rel, 256) not in self.thumbs:
                p.text(tx + TILE_W / 2, ty + TILE_PIC / 2, "…", 12, fill=FAINT, anchor="center")
        else:
            p.text(tx + TILE_W / 2, ty + TILE_PIC / 2, self.fit(_("no picture"), 8, "", TILE_W - 12), 8, fill=FAINT, anchor="center")
        p.text(tx + TILE_W / 2, ty + TILE_PIC + 18, self.fit(it.get("short") or it["name"], 9, "semi", TILE_W - 12),
               9, "semi", anchor="center")
        if it.get("name") and it.get("name") != it.get("short"):
            p.text(tx + TILE_W / 2, ty + TILE_PIC + 32, self.fit(it["name"], 7, "", TILE_W - 12), 7, fill=FAINT,
                   anchor="center")
        if it.get("type"):
            t = it["type"]
            bw = p.tw(t, 7, "semi") + 12
            p.pill((tx + 6, ty + 6, tx + 6 + bw, ty + 22), (12, 10, 32, 200))
            p.text(tx + 6 + bw / 2, ty + 14, t, 7, "semi", fill=GOLD_HEX, anchor="center")
        n = sum(len(v) for v in it.get("pictures", {}).values())
        if n > 1:
            p.text(tx + TILE_W - 8, ty + 8, str(n), 7, "semi", fill=DIM, anchor="ne")
        fn = (lambda it=it: pk["on_pick"](it)) if pk else (lambda it=it: self.select(it))
        self.hits.append(((tx, ty, tx + TILE_W, ty + TILE_H), fn, key))

    # -- the chosen entry
    def layout_detail(self, p, box):
        px0, py0, px1, py1 = box
        X, X1 = px0 + 24, px1 - 24
        it = self.sel
        if it is None or it not in self.lib.items:
            if self.view == "game":
                p.text(X, py0 + 24, _("No entry chosen."), 11, "semi", width=X1 - X, lines=1)
                p.text(X, py0 + 52, _("Choose one in Entries: back here, the ★ tab lists the game's pictures that fit "
                                      "it, and Add to puts the one you click into it. New entry makes an entry from "
                                      "the picture itself."), 9, fill=DIM, width=X1 - X, lines=8)
                return
            p.text(X, py0 + 24, _("Choose an entry on the left."), 11, "semi", width=X1 - X, lines=1)
            p.text(X, py0 + 52, _("Here you name it, set its type and default gear, sort its pictures, merge two "
                                  "spellings of one character (Merge into…) and add pictures (Add picture… or "
                                  "Ctrl+V)."), 9, fill=DIM, width=X1 - X, lines=7)
            return
        kinfo = self.lib.kinds.get(it["kind"], {})
        ident = (self.game, it["kind"], it["id"], id(it))
        # bottom up: actions, pictures, links/type, fields; the preview gets the rest
        y = py1 - 20 - 32
        acts = [(_("Add picture…"), self.add_files, "add", True), (_("Merge into…"), lambda: self.merge(it), "merge", False),
                (_("Recycle"), lambda: self.recycle_entry(it), "recycle", False)]
        ax = X
        for label, fn, key, main in acts:
            bw = self.bw(p, label)
            self.button(p, (ax, y, ax + bw, y + 32), label, fn, f"d:{key}", main=main)
            ax += bw + 8
        y -= 34
        # the style new pictures go to
        paste_as = _("Add / paste as")
        p.text(X, y + 13, paste_as, 8, fill=FAINT, anchor="w")
        cx = X + p.tw(paste_as, 8) + 10
        sb = (cx, y, cx + 170, y + 26)
        p.pill(sb, (255, 255, 255, 30))
        p.text((sb[0] + sb[2]) / 2, y + 13, self.fit(self.add_style, 9, "semi", 120), 9, "semi", anchor="center")
        for d, ic, bx in ((-1, "left", sb[0] + 12), (1, "right", sb[2] - 12)):
            p.icon(bx, y + 13, ic, 7, DIM)
            self.hits.append(((bx - 12, y, bx + 12, y + 26), lambda d=d: self.cycle_style(d), f"st:{d}"))
        # pictures per style
        pics = it.get("pictures", {})
        TH = 58
        rows = []
        for style, lst in pics.items():
            per = max(1, int((X1 - X - 96) // (TH + 6)))
            rows += [(style if i == 0 else "", lst[i:i + per]) for i in range(0, len(lst), per)]
        pic_h = len(rows) * (TH + 8) + (40 if self.pic else 0) + 22
        y_pics = y - 10 - pic_h
        # fields
        if self.group(it):            # a character / boss: everything the other pages need, in one place
            fields = [("name", it.get("name", ""), self.set_field(it, "name", False)),
                      ("short", it.get("short", ""), self.set_field(it, "short", False)),
                      ("aliases", ", ".join(it.get("aliases") or []), self.set_aliases(it)),
                      ("tags", it.get("tags", ""), self.set_field(it, "tags", False)),
                      ("youtube", self.yt_tags(it), self.set_yt(it))]
        else:
            fields = [(f, it.get(f, ""), self.set_field(it, f, False)) for f in ("name", "short", "tags")]
        fields_h = len(fields) * 36 + (34 if kinfo.get("typed") and self.lib.types else 0) \
            + 46 * bool(kinfo.get("defaults"))
        y_fields = y_pics - 6 - fields_h
        prev_h = max(0, y_fields - 10 - (py0 + 20))
        yy = py0 + 20
        if self.pic and prev_h > 60:
            im = self.thumb(self.pic[1], p.K(min(prev_h, X1 - X)), 512)
            if im:
                p.composite(im, p.K((X + X1) / 2) - im.width // 2, p.K(yy + prev_h / 2) - im.height // 2)
            p.text(X1, yy + prev_h - 2, self.fit(f"{self.pic[0]} · {Path(self.pic[1]).name}", 8, "", X1 - X), 8,
                   fill=FAINT, anchor="se")
        elif prev_h > 60:
            p.text((X + X1) / 2, yy + prev_h / 2, self.fit(_("No picture yet: Add picture… or Ctrl+V"), 9, "", X1 - X), 9, fill=FAINT,
                   anchor="center")
        y = y_fields
        for field, value, apply in fields:
            label = _(LABELS[field]) if self.group(it) or field != "tags" else _("Tags")
            p.text(X, y + 15, self.fit(label, 9, "", 96), 9, fill=DIM, anchor="w")
            self.entry(f"f:{field}", (X + 100, y + 1, X1, y + 29), value, apply, ident)
            y += 36
        if kinfo.get("typed") and self.lib.types:
            p.text(X, y + 13, self.fit(_("Type"), 9, "", 96), 9, fill=DIM, anchor="w")
            tx = X + 100
            tw = (X1 - tx - 4 * (len(self.lib.types) - 1)) / len(self.lib.types)
            for t in self.lib.types:
                b = (tx, y, tx + tw, y + 26)
                on = it.get("type") == t
                p.pill(b, YELLOW + (255,) if on else (255, 255, 255, 60 if self.hover_key == f"ty:{t}" else 22))
                p.text((b[0] + b[2]) / 2, y + 13, self.fit(t, 8, "semi", tw - 6), 8, "semi",
                       fill="#1c1a12" if on else WHITE, anchor="center")
                self.hits.append((b, lambda t=t: self.set_type(it, t), f"ty:{t}"))
                tx += tw + 4
            y += 34
        if kinfo.get("defaults"):
            dx = X
            for kind in kinfo["defaults"]:
                other = self.lib.get(kind, it.get(kind, "")) if it.get(kind) else None
                b = (dx, y, dx + (X1 - X - 10) / 2, y + 40)
                hot = self.hover_key == f"df:{kind}"
                p.pill(b, (255, 255, 255, 50 if hot else 22))
                rel = Library.first_picture(other) if other else None
                im = self.thumb(rel, p.K(32)) if rel else None
                if im:
                    p.composite(im, p.K(b[0] + 24) - im.width // 2, p.K(y + 20) - im.height // 2)
                elif not other:
                    p.icon(b[0] + 24, y + 20, "add", 10, DIM)
                label = self.lib.one(kind)
                p.text(b[0] + 46, y + 12, label.upper(), 7, "semi", fill=GOLD_HEX, anchor="w")
                p.text(b[0] + 46, y + 28, self.fit(other["name"] if other else _("none"), 9, "semi", b[2] - b[0] - 56),
                       9, "semi", fill=WHITE if other else FAINT, anchor="w")
                self.hits.append((b, lambda kind=kind: self.set_default(it, kind), f"df:{kind}"))
                dx = b[2] + 10
            y += 46
        # pictures
        y = y_pics
        p.text(X, y, self.fit(_("PICTURES"), 9, "semi", X1 - X), 9, "semi", fill=GOLD_HEX)
        y += 22
        for style, lst in rows:
            if style:
                p.text(X, y + TH / 2, self.fit(style, 8, "semi", 88), 8, "semi", fill=DIM, anchor="w")
            tx = X + 96
            for rel in lst:
                st = next(s for s, l in pics.items() if rel in l)
                b = (tx, y, tx + TH, y + TH)
                key = f"p:{rel}"
                p.composite(self._small_bg(p.K(TH), self.hover_key == key), p.K(tx), p.K(y))
                im = self.thumb(rel, p.K(TH - 6))
                if im:
                    p.composite(im, p.K(tx + TH / 2) - im.width // 2, p.K(y + TH / 2) - im.height // 2)
                if self.pic == (st, rel):
                    p.outline(b, 8, GOLD + (255,), 2)
                if pics[st][0] == rel and len(pics[st]) > 1:
                    p.text(tx + 4, y + 2, "★", 7, fill=GOLD_HEX)
                self.hits.append((b, lambda st=st, rel=rel: self._show_pic(st, rel), key))
                tx += TH + 6
            y += TH + 8
        if self.pic:
            st, rel = self.pic
            ax = X
            acts = []
            if pics.get(st) and pics[st][0] != rel:
                acts.append((_("Make default"), lambda: self.make_default(it, st, rel), "mk"))
            if sum(len(v) for v in pics.values()) > 1:
                acts.append((_("Own entry"), lambda: self.own_entry(it, st, rel), "own"))
            acts.append((_("Recycle picture"), lambda: self.recycle_picture(it, st, rel), "rp"))
            for label, fn, key in acts:
                bw = self.bw(p, label, 8)
                self.button(p, (ax, y + 4, ax + bw, y + 30), label, fn, f"pa:{key}", size=8)
                ax += bw + 6

    @staticmethod
    def cat_text(label: str) -> str:
        """A category / sub-folder name from the game's data; only the app's own "Unsorted" is translated."""
        return _("Unsorted") if label == "Unsorted" else label

    def _small_bg(self, px, hot):
        k = ("s", px, hot)
        if k not in self._tiles:
            self._tiles[k] = _rr(px, px, round(8 * self.k), (255, 255, 255, 40 if hot else 18))
        return self._tiles[k]

    def _show_pic(self, style, rel):
        self.pic = (style, rel)
        self.add_style = style
        self.redraw_later()

    # -- From game: the staging library
    def layout_game(self, p, box):
        px0, py0, px1, py1 = box
        X, X1 = px0 + 24, px1 - 24
        y = py0 + 20
        st = self.stg
        self.stg_visible = set()
        if st is None:
            p.text(X, y, _("Pictures from the game: not supported for {game} yet.").format(
                game=GAME_NAMES.get(self.game, self.game)), 12, "semi", width=X1 - X, lines=2)
            p.text(X, y + 48, _("Only the games listed in animestudio/games.json (with a \"staging\" part) can be read "
                                "for now."), 9, fill=DIM, width=X1 - X, lines=3)
            return
        if not st.ready:
            return self.layout_game_empty(p, X, y, X1)
        # categories (wrap to a second row when they don't fit)
        tabs = []
        m = self.matches()
        if m:
            tabs.append(("match", f"★ {self.sel.get('short') or self.sel['name']}", len(m)))
        elif self.gcat == "match":
            self.gcat = st.categories[0][0]
        tabs += st.categories
        n_new = st.new_count()
        if st.has_prev:
            tabs.append(("new", _("New"), n_new))
        tx = X
        for cat, label, n in tabs:
            text = f"{self.cat_text(label)}  {n}"
            tw = min(p.tw(text, 10, "semi") + 28, X1 - X)
            if tx + tw > X1 and tx > X:
                tx, y = X, y + 36
            tb = (tx, y, tx + tw, y + 30)
            on = cat == self.gcat
            gold = cat == "match"
            p.pill(tb, (255, 255, 255, 235) if on else (GOLD + (70,) if gold else (255, 255, 255, 22)))
            p.text(tx + tw / 2, y + 15, self.fit(text, 10, "semi", tw - 16), 10, "semi",
                   fill="#1c1838" if on else WHITE, anchor="center")
            if not on:
                self.hits.append((tb, lambda c=cat: self.show_gcat(c), f"gc:{cat}"))
            tx += tw + 6
        y += 40
        # search · status · Update / Cancel
        p.icon(X + 8, y + 15, "\ue721", 11, DIM)
        sw = min(220, (X1 - X) * 0.35)
        self.entry("gsearch", (X + 22, y, X + 22 + sw, y + 30), self.gsearch, self.set_gsearch)
        self.update_row(p, X + 22 + sw + 14, y, X1)
        y += 42
        # the grid
        bar_h = 64 if self.gpic else 0
        bottom = py1 - 16 - (bar_h + 10 if bar_h else 0)
        pics = self.gpictures()
        cols = max(1, int((X1 - X + GAP) // (TILE_W + GAP)))
        rows_vis = max(1, int((bottom - y + GAP) // (TILE_H + GAP)))
        rows = (len(pics) + cols - 1) // cols
        self.max_scroll = max(0, rows - rows_vis)
        self.gscroll = min(self.gscroll, self.max_scroll)
        if not pics:
            p.text(X, y + 4, self.fit(_("Nothing matches the search.") if self.gsearch.strip() else _("Nothing here."), 10, "",
                                      X1 - X), 10, fill=FAINT)
        shown = pics[self.gscroll * cols:(self.gscroll + rows_vis) * cols]
        self.stg_visible = {pic.rel for pic in shown}
        gx0 = X + (X1 - X - (cols * (TILE_W + GAP) - GAP)) / 2
        for i, pic in enumerate(shown):
            r, c = divmod(i, cols)
            self.stile(p, gx0 + c * (TILE_W + GAP), y + r * (TILE_H + GAP), pic)
        if self.max_scroll:
            top, bot = y, bottom
            th = max(30, (bot - top) * rows_vis / rows)
            t = top + (bot - top - th) * self.gscroll / self.max_scroll
            p.rect((px1 - 12, t, px1 - 8, t + th), (255, 255, 255, 70))
            ScrollDrag((px1 - 12, top, px1 - 8, bot), (t, t + th), self.max_scroll, self.set_scroll).add(self)
        if self.gpic:
            self.action_bar(p, (X, py1 - 16 - bar_h, X1, py1 - 16), self.gpic)

    def layout_game_empty(self, p, X, y, X1):
        """No staging library yet: what Update from game does, the folders it reads, the button."""
        st = self.stg
        title = st.info.get("title", self.game)
        p.text(X, y, self.fit(_("Pictures from the game"), 14, "semi", X1 - X), 14, "semi")
        y += 34
        sorts = ", ".join(st.label(c).lower() for c in st.cats if c != "_unsorted")
        p.text(X, y, _("Update from game reads {title}'s own files (with AnimeStudio, downloaded once), names "
                       "pictures from the game's data and sorts them: {sorts}. It takes a few minutes (longer the "
                       "first time). Nothing goes into your library until you add a picture to an entry.").format(
                           title=title, sorts=sorts), 10, fill=DIM, width=X1 - X, lines=7)
        y += 7 * 20 + 6
        missing = False
        try:
            kinds = gamelib.folder_kinds(self.game)
        except Exception:
            kinds = ["game"]
        for kind, label in (("game", _("{title} folder").format(title=title)), ("cache", _("Data cache"))):
            if kind not in kinds:
                continue
            try:
                path = gamelib.folder(self.game, kind)
            except Exception:
                path = ""
            missing = missing or not path
            lw = p.tw(label, 9, "semi") + 12
            p.text(X, y, label, 9, "semi", fill=GOLD_HEX)
            p.text(X + lw, y, self.fit(path if path else _("not found: set it in Settings › Folders"), 9, "", X1 - X - lw),
                   9, fill=DIM if path else "#ff9f9f")
            y += 22
        y += 14
        if self.upd:
            self.update_row(p, X, y, X1)
            return
        label = _("Update from game")
        bw = self.bw(p, label, 10, icon=True)
        self.button(p, (X, y, X + bw, y + 36), label, self.start_update, "upd", main=True, size=10, icon="refresh")
        if missing or self.need_settings:
            sw = self.bw(p, _("Settings › Folders"))
            self.button(p, (X + bw + 10, y + 2, X + bw + 10 + sw, y + 34), _("Settings › Folders"), self.open_settings,
                        "settings")

    def update_row(self, p, x0, y, x1):
        """One 30-high row: while an update runs its latest line, a progress bar and Cancel; otherwise when the
        pictures were last updated and the Update button."""
        u = self.upd
        if u:
            label = _("Cancel") if not u["stopping"] else _("Stopping…")
            bw = self.bw(p, label)
            self.button(p, (x1 - bw, y, x1, y + 30), label, self.cancel_update, "upd-cancel")
            tx1 = x1 - bw - 12
            done, total = u["done"], u["total"]
            pct = f"{done * 100 // total} %  " if total else ""
            p.text(x0, y + 10, self.fit(pct + (_("Stopping…") if u["stopping"] else gamelib.tr_status(_(u["status"]), _)), 9, "semi", tx1 - x0), 9, "semi", anchor="w")
            p.rect((x0, y + 23, tx1, y + 27), (255, 255, 255, 30))
            if total:
                p.rect((x0, y + 23, x0 + (tx1 - x0) * min(1.0, done / total), y + 27), YELLOW + (255,))
            return
        if self.need_settings:
            sw = self.bw(p, _("Settings › Folders"))
            self.button(p, (x1 - sw, y, x1, y + 30), _("Settings › Folders"), self.open_settings, "settings")
            x1 -= sw + 8
        bw = self.bw(p, _("Update"), icon=True)
        self.button(p, (x1 - bw, y, x1, y + 30), _("Update"), self.start_update, "upd", icon="refresh")
        st = self.stg
        info = ""
        if st and st.updated:
            n = len(st.pics)
            if st.has_prev:
                info = ngettext("Updated {when}  ·  {n} picture  ·  {new} new since the update before",
                                "Updated {when}  ·  {n} pictures  ·  {new} new since the update before", n).format(
                                    when=self._when(st), n=n, new=st.new_count())
            else:
                info = ngettext("Updated {when}  ·  {n} picture", "Updated {when}  ·  {n} pictures", n).format(
                    when=self._when(st), n=n)
        p.text(x0, y + 15, self.fit(info, 8, "", x1 - bw - 12 - x0), 8, fill=FAINT, anchor="w")

    def stile(self, p, tx, ty, pic):
        """A staging picture's tile: picture, name, second line, NEW badge."""
        key = f"s:{pic.rel}"
        TW, TH = p.K(TILE_W), p.K(TILE_H)
        bg = self._tiles.get((TW, TH, False))
        if bg is None:
            bg = self._tiles[(TW, TH, False)] = _rr(TW, TH, p.K(12), (255, 255, 255, 16))
        p.composite(bg, p.K(tx), p.K(ty))
        if pic is self.gpic:
            p.outline((tx, ty, tx + TILE_W, ty + TILE_H), 12, GOLD + (255,), 2)
        im = self.thumb(pic.rel, p.K(TILE_PIC - 8), 256, stg=True)
        if im:
            p.composite(im, p.K(tx + TILE_W / 2) - im.width // 2, p.K(ty + 4 + TILE_PIC / 2) - im.height // 2)
        elif im is None:
            p.text(tx + TILE_W / 2, ty + TILE_PIC / 2, "…", 12, fill=FAINT, anchor="center")
        else:
            p.text(tx + TILE_W / 2, ty + TILE_PIC / 2, self.fit(_("can't read"), 8, "", TILE_W - 12), 8, fill=FAINT, anchor="center")
        p.text(tx + TILE_W / 2, ty + TILE_PIC + 18, self.fit(pic.name, 9, "semi", TILE_W - 12), 9, "semi",
               anchor="center")
        if pic.sub:
            p.text(tx + TILE_W / 2, ty + TILE_PIC + 32, self.fit(pic.sub, 7, "", TILE_W - 12), 7, fill=FAINT,
                   anchor="center")
        if pic.new:
            badge = _("NEW")
            bw = p.tw(badge, 7, "semi") + 12
            p.pill((tx + 6, ty + 6, tx + 6 + bw, ty + 22), YELLOW + (255,))
            p.text(tx + 6 + bw / 2, ty + 14, badge, 7, "semi", fill="#1c1a12", anchor="center")
        self.hits.append(((tx, ty, tx + TILE_W, ty + TILE_H), lambda pic=pic: self.choose_gpic(pic), key))

    def action_bar(self, p, box, pic):
        """The chosen staging picture: what it is, and Add to <entry> (as <style>) / Add to… / New entry."""
        x0, y0, x1, y1 = box
        p.pill(box, (255, 255, 255, 20))
        cy = (y0 + y1) / 2
        im = self.thumb(pic.rel, p.K(y1 - y0 - 10), 256, stg=True)
        self.stg_visible.add(pic.rel)
        if im:
            p.composite(im, p.K(x0 + 14 + (y1 - y0 - 10) / 2) - im.width // 2, p.K(cy) - im.height // 2)
        bx = x1 - 14
        it = self.sel if self.sel in self.lib.items else None
        acts = [(_("New entry"), lambda: self.new_from_staging(pic), "ga:new", False),
                (_("Add to…"), lambda: self.add_staging_to(pic), "ga:to", it is None)]
        if it:
            acts.append((_("Add to {name}").format(name=self.fit(it.get("short") or it["name"], 9, "semi", 110)),
                         lambda: self.add_staging(it, pic, self.add_style), "ga:add", True))
        for label, fn, key, main in acts:
            bw = self.bw(p, label)
            self.button(p, (bx - bw, cy - 16, bx, cy + 16), label, fn, key, main=main)
            bx -= bw + 8
        if it:                                   # the style it goes to (same choice as Add / paste as)
            sb = (bx - 150, cy - 13, bx, cy + 13)
            p.pill(sb, (255, 255, 255, 30))
            p.text((sb[0] + sb[2]) / 2, cy, self.fit(_("as {style}").format(style=self.add_style), 8, "semi", 104), 8, "semi",
                   anchor="center")
            for d, ic, ax in ((-1, "left", sb[0] + 12), (1, "right", sb[2] - 12)):
                p.icon(ax, cy, ic, 7, DIM)
                self.hits.append(((ax - 12, sb[1], ax + 12, sb[3]), lambda d=d: self.cycle_style(d), f"gst:{d}"))
            bx = sb[0] - 8
        tx0 = x0 + 14 + (y1 - y0 - 10) + 12
        tw = bx - 8 - tx0
        if tw > 40:
            p.text(tx0, cy - 9, self.fit(pic.name, 10, "semi", tw), 10, "semi", anchor="w")
            where = " · ".join(x for x in (self.cat_text(pic.sub), self.cat_text(self.stg.label(pic.category)), Path(pic.rel).name) if x)
            p.text(tx0, cy + 10, self.fit(where, 8, "", tw), 8, fill=FAINT, anchor="w")
