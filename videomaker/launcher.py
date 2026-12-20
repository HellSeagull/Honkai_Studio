"""Recordings: the first step of making a video, in a game-launcher look.

Point it at the folder the recorder saves into. Every recording is read (videomaker.identify): team clips
go to their team, fights to their boss with their score, and the best take of each is picked (highest
score, then the newest). Click another take to use it instead, double-click to watch it.
"Make project" writes a .vmproj in the preset folder (intro, outro and music taken from that preset's last
project) and opens it in Video Maker.

Everything is drawn with Pillow onto one canvas (frosted panels, rounded pictures, the yellow button);
text stays as canvas text so it is sharp.

The wizard's pages are mixins, one file each in videomaker/pages/ (recordings, card, clips, music, render,
done; common = the model and the helpers several pages share). Recordings below joins them and holds the
shared plumbing: loading and watching the folder, navigation, painting, mouse handling.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog

from PIL import Image

from . import cardstep as cs
from . import identify as idf
from .engine import VIDEO_EXT, Renderer
from .engine import PresetBook, Project, default_rules_path
from .musicpicker import UserConfig
from studio.canvaspage import CanvasPage
from studio.i18n import _, ngettext
from studio.switcher import draw_switch
from .tgpage import TemplatePage
# everything below used to live here: kept importable from videomaker.launcher
from studio.look import (SKY_TOP, SKY_BOTTOM, GLASS, GLASS_EDGE, SIDEBAR, YELLOW, YELLOW_HI, YELLOW_INK, GOLD, WHITE,
                          DIM, FAINT, UI, UI_SEMI, ICONS, IC_MORE, IC, SIDE_W, YELLOW_HEX, GOLD_HEX, SS, _cached,
                          rr_mask, rr_outline, glass, _rounded, rounded_picture, _rounded_picture, _tiles, _panels,
                          tile_picture, ribbon_band, pill, sky, stars, _strength, _wall_key, backdrop, circle_img,
                          fmt_score, _FONTS, font_of, fit_text, Paint)  # noqa: F401
from .pages.common import (APP_DIR, THUMBS, RECORDER_CONFIG, SIDE_COL, STEPS, Rec, Slot, boss_name, take_rank,
                           default_take, GAMES, short_path, recorder_settings, recorder_base, set_recorder_base,
                           recorder_folder, thumb_for, fmt_len, clip_thumb, PRESET_NAMES, ProjectPage)  # noqa: F401
from .pages.recordings import RecordingsPage
from .pages.card import CardPage
from .pages.clips import ClipsPage
from .pages.music import MusicPage
from .pages.render import RenderPage
from .pages.done import DonePage
from .pages.done import PublishDialog  # noqa: F401


class Recordings(RecordingsPage, CardPage, ClipsPage, MusicPage, RenderPage, DonePage, ProjectPage, TemplatePage,
                 CanvasPage, tk.Frame):
    """Video Maker mode of Honkai Studio (studio.shell): Recordings -> Card -> Clips -> Music -> Render -> Done."""
    preload = False      # not built ahead: it scans the Recordings folder, reads every take (OCR) and watches it
    def __init__(self, master, folder: str | None = None):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.keys: list[tuple[str, callable]] = []        # bound on the window while this mode is shown
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)    # screen scaling (1.5 at 150 %)
        self.cfg = UserConfig()
        self.book = PresetBook(default_rules_path())
        self.dj = self.book.description(self.book.names[0])[0].get("descriptions_json")
        self.folder = folder or self.cfg.data.get("inbox_folder") or recorder_folder()
        self.recs: dict[str, Rec] = {}
        self.choices: dict[str, str] = {}         # slot key -> chosen path (user clicks)
        self.run_pick = ""                         # preset shown when the folder holds runs of several (pills)
        self.preset_force = ""                     # Preset picker (Recordings page): "" = Auto (read / folder name)
        self.queue: queue.Queue = queue.Queue()     # read takes, worker -> window
        self.jobs: queue.Queue = queue.Queue()      # takes to read, window -> worker
        self.gen = 0
        self.pending = 0
        self.message = ""
        self.hits: list[tuple[tuple, callable, callable | None]] = []
        self.hover_key = None
        self._photo = None                          # keep the PhotoImage alive
        self._bg_cache: tuple | None = None
        self._pics: dict[str, Image.Image] = {}
        self.page = "video"                          # "video" (Recordings), "card" or "done"
        self.takes_open = None                       # slot key whose full take list is shown
        self.take_page = 0
        self.calls: queue.Queue = queue.Queue()      # work threads -> window (callables)
        self.draft: cs.Draft | None = None
        self.draft_key = None
        self.card_drafts: dict = {}               # the run's card templates (Card step), pre-filled
        self.widgets: list[tuple[tk.Widget, tuple]] = []   # (widget, box) placed on the canvas this redraw
        self.card_state = "edit"                     # edit | busy | done
        self.card_out = ""                           # the card just made
        self.card_error = ""
        self.project_path = ""                       # the .vmproj made by Make project
        self.done_opts = {"move": True, "used": True, "others": True, "loose": False}
        self.cleaning = False
        self.uploading = ""                          # "Uploading… 42 %" while a YouTube upload runs
        self.up_queue = []                           # (Post, playlist title) waiting for that upload to end
        self.up_prog = (0.0, "")                      # (fraction, "120 MB of 451 MB · …")
        self.up_cancel: threading.Event | None = None
        # Clips page: the project file, its media facts (length, picture) read in the background
        self.cproj: Project | None = None
        self.cproj_key = ("", 0.0)
        self.cinfo: dict = {}
        self.cthumb: dict = {}
        self.cbusy = False
        self.clips_scroll = 0.0
        self._fonts: dict = {}
        self.sentries: dict = {}                     # Music / Render pages: number fields of the settings
        self.pk: dict | None = None                  # the music picker, open over the Music page
        self.sheet = None                            # the ✎ rules sheet, over the Clips / Music page
        self.rendering = False
        self.renderer: Renderer | None = None
        self.rprog = (0.0, "")
        self._final_thumbs: dict[str, str] = {}
        self.tg_init()

        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.init_canvas_page()
        self.watch_settings()
        self.keys += [("<F5>", lambda e: self.load(self.folder)),
                      ("<Escape>", lambda e: self.close_sheet() if self.sheet else self.tg_escape() or (self.close_picker() if self.pk
                                                                   else self.close_takes())),
                      ("<Control-o>", lambda e: self.pick_folder())]
        threading.Thread(target=self.worker, daemon=True).start()
        self.after(60, lambda: self.load(self.folder))
        self.after(100, self.poll)
        self.after(self.WATCH_MS, self.watch)

    # ------------------------------------------------------------ settings files: read again when they change
    def watch_settings(self):
        """rules.json, user_settings.json, the recorder's and the Template Generator's settings: a change on disk
        (an editor, the ✎ pop-up) is picked up within a second, no reload button."""
        from studio.watch import watch

        def rules_changed():
            try:
                self.book = PresetBook(default_rules_path())
                self._rules_mt = None
                self.say(_("rules.json changed: read again."))
            except Exception as e:
                self.say(_("⚠ rules.json can't be read ({error}); the last good rules stay in use.").format(error=e))

        def settings_changed():
            if self.cfg.reload():
                self.say(_("user_settings.json changed: read again."))

        def tg_changed():
            self._tg_check = (None, None)
            self.redraw_later()

        watch(self, default_rules_path(), rules_changed)
        watch(self, self.cfg.path, settings_changed)
        watch(self, RECORDER_CONFIG, self.redraw_later)
        if self.dj:
            watch(self, self.dj, tg_changed)

    def say(self, message: str):
        self.message = message
        self.redraw_later()

    # ------------------------------------------------------------ loading + watching
    # The folder is watched every 2 s. A take is read once it is complete: the recorder writes
    # "<video>.json" right after the video is finished; a file without one (copied by hand, older
    # recordings) counts as complete when its size hasn't changed for a few seconds.
    WATCH_MS = 2000

    def load(self, folder: str):
        self.gen += 1                       # results of the previous folder are dropped
        if os.path.normcase(os.path.normpath(folder)) != os.path.normcase(os.path.normpath(self.folder)):
            # another folder (game pill, folder button): the last run's project, card and run pick were that
            # folder's, so every page (Done included) is worked out again from the new folder's game
            self.project_path, self.card_out, self.draft_key, self.run_pick = "", "", None, ""
            self.preset_force = ""
        self.folder = folder
        self.cfg.data["inbox_folder"] = folder
        self.cfg.save()
        self.recs.clear()
        self.choices.clear()
        self.sizes: dict[str, int] = {}
        self.pending = 0
        self.first_scan = True
        self.scan()
        self.message = (ngettext("Reading {n} recording…", "Reading {n} recordings…", self.pending).format(n=self.pending)
                        if self.pending
                        else _("No recordings in this folder yet. New takes appear here as you save them."))
        self.redraw()

    def scan(self) -> bool:
        """Pick up new complete takes, drop deleted ones. True if anything changed."""
        folder = Path(self.folder)
        try:
            # newest first: the last take is usually the run that counts, so it is read first
            files = sorted((p for p in folder.iterdir() if p.suffix.lower() in VIDEO_EXT and p.is_file()),
                           key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            files = []
        names = {str(p) for p in files}
        changed = False
        for gone in [k for k in self.recs if k not in names]:
            del self.recs[gone]
            changed = True
        now = time.time()
        for p in files:
            k = str(p)
            if k in self.recs:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            sidecar = p.with_suffix(".json").exists()
            steady = self.sizes.get(k) == st.st_size and now - st.st_mtime > 4
            old = self.first_scan and now - st.st_mtime > 30
            self.sizes[k] = st.st_size
            if not (sidecar or steady or old):
                continue                    # still being written
            self.recs[k] = Rec(k, mtime=st.st_mtime)
            self.pending += 1
            self.jobs.put((self.gen, k))
            changed = True
            if not self.first_scan:
                self.message = _("New take: {name}, reading it…").format(name=p.name)
        self.first_scan = False
        return changed

    def watch(self):
        if self.scan():
            self.redraw()
        self.after(self.WATCH_MS, self.watch)

    def worker(self):
        """One reader thread for the whole session (the OCR engine lives in it)."""
        while True:
            gen, p = self.jobs.get()
            if gen != self.gen:
                continue
            try:
                ident = idf.identify(p, None, self.cfg.card_folder, self.dj)
                rec = Rec(p, ident, mtime=Path(p).stat().st_mtime)
                rec.thumb = thumb_for(rec)
            except Exception as e:  # keep going: one bad file must not stop the others
                rec = Rec(p, idf.Identity(p, notes=[f"error: {e}"]), mtime=0)
            self.queue.put((gen, rec))

    def poll(self):
        while True:                                 # one failing callback must not stop the loop: every later
            try:                                    # result (Publish's sign-in, upload end, Shorts) comes this way
                call = self.calls.get_nowait()
            except queue.Empty:
                break
            try:
                call()
            except Exception as e:
                import traceback
                traceback.print_exc()
                self.message = _("⚠ {name}: {error}").format(name=type(e).__name__, error=e)
        changed = False
        while True:
            try:
                gen, rec = self.queue.get_nowait()
            except queue.Empty:
                break
            if gen != self.gen or rec.path not in self.recs:
                continue
            self.recs[rec.path] = rec
            self.pending = max(0, self.pending - 1)
            changed = True
        if changed:
            done = len(self.recs) - self.pending
            if self.page == "video":
                self.message = (_("Reading recordings… {done}/{total}").format(done=done, total=len(self.recs))
                                if self.pending else self.summary())
            self.redraw()
        self.after(120, self.poll)

    def switch_game(self, exe: str):
        folder = recorder_folder(exe)
        if os.path.normcase(folder) != os.path.normcase(self.folder):
            self.load(folder)

    # ------------------------------------------------------------ grouping
    def presets_here(self) -> list[str]:
        """The presets of the recordings in the folder, newest run first."""
        out = []
        for r in sorted(self.recs.values(), key=lambda r: r.mtime, reverse=True):
            if r.ident and r.ident.preset and r.ident.preset not in out:
                out.append(r.ident.preset)
        return out

    def run_recs(self) -> list:
        """The recordings of the run shown: with runs of several presets in the folder, those of the picked one
        (recordings without a preset, e.g. team clips, go with any)."""
        here = self.presets_here()
        if len(here) < 2 and not self.preset_force:
            return list(self.recs.values())
        cur = self.preset()
        return [r for r in self.recs.values() if not (r.ident and r.ident.preset) or r.ident.preset == cur]

    def pick_run(self, preset: str):
        if preset != self.preset():
            self.run_pick, self.preset_force = preset, ""
            self.project_path, self.card_out, self.draft_key = "", "", None
            self.message = ""
            self.slide(1)
            self.redraw_later()

    def card(self) -> idf.Card | None:
        paths = [r.ident.card for r in self.run_recs() if r.ident and r.ident.card]
        return idf.read_card(self._most(paths, lambda r: r.ident.card)) if paths else None

    def _most(self, values: list, of) -> str:
        """The value most recordings have; a tie goes to the newest recording's (always the same pick: a set's
        order changes from one start to the next)."""
        best = max(map(values.count, set(values)))
        tied = {v for v in set(values) if values.count(v) == best}
        newest = sorted((r for r in self.recs.values() if r.ident and of(r) in tied), key=lambda r: (r.mtime, r.path))
        return of(newest[-1]) if newest else sorted(tied)[0]

    def slots(self) -> tuple[list[list[Slot]], list[Rec]]:
        """Columns of slots (one column per team, or per boss) and the recordings that fit nowhere."""
        card = self.card()
        run = self.run_recs()
        read = [r for r in run if r.ident]
        used, cols = set(), []
        if card and card.teams:
            for t in sorted(card.teams):
                boss = card.fights[t - 1][0] if t - 1 < len(card.fights) else _("Fight {n}").format(n=t)
                team = Slot(f"team{t}", _("Team {n}").format(n=t), "team",
                            [r for r in read if r.ident.kind == "team" and r.ident.team == t])
                fight = Slot(f"fight{t}", boss, "fight",
                             [r for r in read if r.ident.kind == "fight" and r.ident.team == t])
                cols.append([team, fight])
        elif self.preset() == "STARWARD":
            for i, (b, takes) in enumerate(self.boss_runs(read)):
                cols.append([Slot(f"fight:{b}:{i}", _(b) if b == "Boss not read" else b, "fight", takes)])
        else:
            bosses = []
            for r in read:
                if r.ident.kind == "fight" and boss_name(r.ident):
                    b = boss_name(r.ident)
                    if b not in bosses:
                        bosses.append(b)
            bosses.sort(key=self.fight_order)   # recording order, except Anomaly: Knights 1-4 then the King
            for b in bosses:
                cols.append([Slot(f"fight:{b}", b, "fight",
                                  [r for r in read if r.ident.kind == "fight" and boss_name(r.ident) == b])])
            # team clips before the card has its "Team N:" lines (no card yet): Team 1, 2… in recording order,
            # each put before the fight of the same rank. Once the card is made they are matched by name (above).
            teams = sorted((r for r in read if r.ident.kind == "team"), key=lambda r: (r.mtime, r.path))
            for i, r in enumerate(teams):
                slot = Slot(f"team{i + 1}", _("Team {n}").format(n=i + 1), "team", [r])
                if i < len(cols):
                    cols[i].insert(0, slot)
                else:
                    cols.append([slot])
        for col in cols:
            for s in col:
                want = self.choices.get(s.key)      # "" = unchecked by the user: the slot is left out
                s.chosen = "" if want == "" else want if want in {t.path for t in s.takes} else default_take(s)
                used.update(t.path for t in s.takes)
        loose = [r for r in run if r.ident and r.path not in used]
        return cols, loose

    @staticmethod
    def boss_runs(read: list) -> list[tuple[str, list]]:
        """Starward: one column per fight, in recording order. The same boss can be fought twice (fight 1 and
        fight 3), so takes are grouped in runs: a boss seen again after another boss starts a new fight.
        More than 3 runs (a misread in the middle) -> back to one column per boss."""
        fights = sorted((r for r in read if r.ident.kind == "fight" and r.ident.game == "HSR"),
                        key=lambda r: r.mtime)
        runs: list[tuple[str, list]] = []
        for r in fights:
            # a take whose boss wasn't read still gets a column of its own (not left out as "Not used")
            b = boss_name(r.ident) or "Boss not read"
            if runs and runs[-1][0] == b and b != "Boss not read":
                runs[-1][1].append(r)
            else:
                runs.append((b, [r]))
        if len(runs) > 3:
            merged: dict[str, list] = {}
            for b, takes in runs:
                merged.setdefault(b, []).extend(takes)
            runs = list(merged.items())
        return runs

    def fight_order(self, boss: str) -> tuple:
        """Anomaly: the rotation's Knights in the order of games/HSR/gamedata.json "knights", then the King
        (the Template Generator's HSR "king"). Others keep their recording order."""
        first = min((r.mtime for r in self.recs.values() if r.ident and boss_name(r.ident) == boss),
                    default=0)
        if self.preset() != "ANOMALY":
            return (0, first)
        try:
            king = json.loads(Path(self.dj).read_text(encoding="utf-8"))["Values"]["HSR"]["king"]
        except Exception:
            king = ""
        if not king:                         # never typed: this rotation's King (gamedata.json)
            try:
                from . import gamedata
                king = gamedata.suggest("HSR").get("king", "")
            except Exception:
                pass
        if king and idf.similar(boss, king) >= 0.9:
            return (2, first)
        knights = self.book.description("ANOMALY")[0].get("knights") or []
        if not knights:                      # this rotation's Knights: games/HSR/gamedata.json "values" (+ yours)
            try:
                from . import gamedata
                knights = [k.strip() for k in gamedata.suggest("HSR").get("knights", "").split(",") if k.strip()]
            except Exception:
                knights = []
        knight = next((i for i, k in enumerate(knights) if idf.similar(boss, k) >= 0.9), None)
        return (0, knight, first) if knight is not None else (1, first)

    def summary(self) -> str:
        cols, loose = self.slots()
        missing = [s.title for c in cols for s in c if not s.takes]
        odd = [r.ident.aspect for r in self.recs.values() if r.ident and getattr(r.ident, "aspect", "")]
        shape = (ngettext("{n} take is {shape}: only 16:9 recordings are read. Crop it to 16:9, or choose the preset "
                          "in the Preset picker.",
                          "{n} takes are not 16:9 ({shape}): only 16:9 recordings are read. Crop them to 16:9, or "
                          "choose the preset in the Preset picker.", len(odd)).format(
                     n=len(odd), shape=", ".join(sorted(set(odd)))) if odd else "")
        if not cols:
            problem = idf.ocr_problem()             # English texts (identify.py, N_): shown translated
            return _(problem) if problem else shape or _(
                "Nothing recognised yet. Is this the recorder's folder? If it is, a game update may have changed "
                "its screens: choose the preset in the Preset picker, and look for a newer Honkai Studio.")
        if missing:
            return _("Missing: {list}").format(list=", ".join(missing)) + ("  " + shape if shape else "")
        if not any(s.chosen for c in cols for s in c):
            return _("Nothing checked: click a take to use it.")
        return _("Everything is here. Check the picks, then make the project.") + \
            ("  " + ngettext("({n} other file ignored)", "({n} other files ignored)", len(loose)).format(n=len(loose))
             if loose else "")

    # ------------------------------------------------------------ drawing
    def redraw_later(self):
        if getattr(self, "_job", None):
            self.after_cancel(self._job)
        self._job = self.after(10, self.redraw)

    def picture(self, path: str) -> Image.Image | None:
        if not path:
            return None
        try:
            key = f"{path}|{os.path.getmtime(path)}"
        except OSError:
            return None
        if key not in self._pics:
            try:
                self._pics[key] = Image.open(path).convert("RGB")
            except OSError:
                return None
        return self._pics[key]

    def base(self, W, H) -> Image.Image:
        """Backdrop + sidebar at the real pixel size, rebuilt only when the size or the picture changes."""
        wall = next((str(f) for f in sorted((APP_DIR / "icons").glob("background.*"))
                     if f.suffix.lower() in (".webp", ".png", ".jpg", ".jpeg")), "")
        if wall:
            pic = wall
        else:                                      # no wallpaper: the best fight of the recordings
            fights = [r for r in self.recs.values() if r.ident and r.ident.kind == "fight" and r.thumb]
            pic = max(fights, key=take_rank).thumb if fights else ""
        key = (W, H, pic, _wall_key())
        if not self._bg_cache or self._bg_cache[0] != key:
            img = backdrop((W, H), self.picture(pic), wallpaper=bool(wall))
            sw = round(SIDE_W * self.k)
            img.alpha_composite(Image.new("RGBA", (sw, H), SIDEBAR), (0, 0))
            img.alpha_composite(Image.new("RGBA", (1, H), (255, 255, 255, 30)), (sw, 0))
            self._bg_cache = (key, img)
        return self._bg_cache[1].copy()

    def redraw(self):
        self._job = None
        if self.defer_paint():
            return
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        p = Paint(self.base(W, H), self.k, self._bg_cache[0] if self._bg_cache else None)
        self.layout(p, W / self.k, H / self.k)
        if self.sheet is not None:
            self.sheet.draw(self, p, W / self.k, H / self.k)
        self.present(p, self._bg_cache[1] if self._bg_cache else None)

    def layout(self, p: "Paint", w: float, h: float):
        """Everything below is in 96-dpi units; Paint scales it to the screen."""
        # sidebar: the mode switcher (Honkai Studio) + the steps
        draw_switch(self, p, "video")
        for i, (ic, name) in enumerate(STEPS):
            cy = 132 + i * 80
            active = ic == self.page
            here = True
            self.hits.append(((0, cy - 34, SIDE_W, cy + 46),
                              (lambda pg=ic: self.show_page(pg)) if here else self.later_steps, f"step:{ic}"))
            if not active and self.hover_key == f"step:{ic}":
                p.circle(SIDE_W / 2, cy, 50, (255, 255, 255, 28))
            if active:
                p.outline((SIDE_W / 2 - 25, cy - 25, SIDE_W / 2 + 25, cy + 25), 25, GOLD + (255,), 2)
                p.rect((0, cy - 16, 3, cy + 16), GOLD + (255,))
            p.icon(SIDE_W / 2, cy, ic, 16, WHITE if active else FAINT)
            p.text(SIDE_W / 2, cy + 31, self.fit(_(name), 8, "", SIDE_W - 4), 8, fill=DIM if active else FAINT, anchor="n")

        card = self.card()
        cols, loose = self.slots()
        if self.page == "card":
            self.sync_draft(cols)
        x0 = 128
        # title with a soft violet drop, then the ✦ ribbon on a band that fades out at both ends
        p.text(x0 + 2, 34, self.headline(), 30, "semi", fill="#2a1f66")
        p.text(x0, 32, self.headline(), 30, "semi")
        band_w, band_h, by = 600, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        parts = (self.card_ribbon() if self.page == "card" else self.done_ribbon(cols) if self.page == "done"
                 else self.clips_ribbon(cols) if self.page == "clips" else self.music_ribbon(cols) if self.page == "music"
                 else self.render_ribbon(cols) if self.page == "render"
                 else self.ribbon_parts(card, cols))
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, "    ✦    ".join(parts), 11, "semi", anchor="center")

        # round buttons, top right
        for i, (ic, fn) in enumerate((("folder", self.pick_folder),)):     # (no refresh: the folder is watched)
            cx, cy = w - 46 - i * 58, 44
            hot = self.hover_key == f"top{i}"
            p.circle(cx, cy, 42, (255, 255, 255, 60 if hot else 34))
            p.icon(cx, cy, ic, 13)
            self.hits.append(((cx - 21, cy - 21, cx + 21, cy + 21), fn, f"top{i}"))
        # game switch: two pills, the active one filled
        gx = w - 102                                  # left of the folder button
        for exe, label in reversed(GAMES):
            tw = 26 + p.tw(label, 10, "semi")
            active = os.path.normcase(recorder_folder(exe)) == os.path.normcase(self.folder)
            hot = self.hover_key == f"game:{exe}"
            box = (gx - tw, 28, gx, 60)
            if active:
                p.pill(box, (255, 255, 255, 235))
            else:
                p.glass(box, 16, tint=(255, 255, 255, 46 if hot else 22))
            p.text(gx - tw / 2, 44, label, 10, "semi", fill="#1c1838" if active else WHITE, anchor="center")
            self.hits.append((box, lambda e=exe: self.switch_game(e), f"game:{exe}"))
            gx -= tw + 10
        if not any(os.path.normcase(recorder_folder(e)) == os.path.normcase(self.folder) for e, _x in GAMES):
            p.text(gx - 6, 44, self.short_folder(), 9, fill=FAINT, anchor="e")
        # under the games: the Preset picker (Recordings page); elsewhere, runs of several presets in the folder
        # (e.g. Memorial + Superstring): one pill each
        here = self.presets_here()
        if self.page == "video":
            self.preset_picker(p, w, 128 + p.tw(self.headline(), 30, "semi") + 24, here)
        elif len(here) > 1:
            cur, rx = self.preset(), w - 102
            for pr in reversed(sorted(here)):
                label = PRESET_NAMES.get(pr, pr.title())
                tw = 26 + p.tw(label, 9, "semi")
                box = (rx - tw, 70, rx, 98)
                hot = self.hover_key == f"run:{pr}"
                if pr == cur:
                    p.pill(box, (255, 225, 74, 235))
                else:
                    p.glass(box, 14, tint=(255, 255, 255, 46 if hot else 22))
                p.text(rx - tw / 2, 84, label, 9, "semi", fill="#1c1838" if pr == cur else WHITE, anchor="center")
                self.hits.append((box, lambda pr=pr: self.pick_run(pr), f"run:{pr}"))
                rx -= tw + 8

        if self.page == "card":
            return self.layout_card(p, w, h)
        if self.page == "done":
            return self.layout_done(p, w, h, cols, loose)
        if self.page == "clips":
            return self.layout_clips(p, w, h, cols)
        if self.page == "music":
            return self.layout_music(p, w, h, cols)
        if self.page == "render":
            return self.layout_render(p, w, h, cols)
        return self.layout_video(p, w, h, card, cols, loose)

    def preset_picker(self, p, w, left: float, here: list[str]):
        """Preset: [Auto · read one] [each rules.json preset…], right-aligned under the game pills. The chosen one is
        yellow; a gold dot marks the presets the takes were read as."""
        auto = self.auto_preset()
        items = [("", _("Auto") + (f" · {PRESET_NAMES.get(auto, auto.title())}" if auto else ""))]
        items += [(pr, PRESET_NAMES.get(pr, pr.title())) for pr in self.book.names]
        caption = _("Preset")
        right = w - 102
        for size, pad, show_caption in ((9, 26, True), (8, 18, True), (8, 18, False)):
            widths = [pad + p.tw(t, size, "semi") + (10 if pr in here else 0) for pr, t in items]
            cap_w = p.tw(caption, size) + 10 if show_caption else 0
            total = sum(widths) + 8 * (len(widths) - 1) + cap_w
            if right - total >= left:
                break
        if right - total < left:                   # still too wide: equal shares, each label cut to fit
            share = max(40.0, (right - left - cap_w - 8 * (len(items) - 1)) / len(items))
            widths = [share] * len(items)
            total = sum(widths) + 8 * (len(widths) - 1) + cap_w
        x = max(left, right - total)
        if show_caption:
            p.text(x, 84, caption, size, fill=FAINT, anchor="w")
            x += cap_w
        for (pr, label), tw in zip(items, widths):
            box = (x, 70, x + tw, 98)
            on = pr == self.preset_force
            hot = self.hover_key == f"preset:{pr}"
            if on:
                p.pill(box, (255, 225, 74, 235))
            else:
                p.glass(box, 14, tint=(255, 255, 255, 46 if hot else 22))
            dot = 10 if pr in here else 0
            if dot:
                p.circle(x + 13, 84, 7, (28, 24, 56, 255) if on else GOLD + (255,))
            p.text(x + dot + (tw - dot) / 2, 84, self.fit(label, size, "semi", tw - dot - 12), size, "semi",
                   fill="#1c1838" if on else WHITE, anchor="center")
            self.hits.append((box, lambda pr=pr: self.pick_preset(pr), f"preset:{pr}"))
            x += tw + 8

    def side_box(self, w, h) -> tuple:
        """The right column (Recordings): under the top bar, above the yellow button."""
        return (w - 36 - SIDE_COL, 160, w - 36, h - 24 - 74 - 12 - 18)

    def notices(self, p, w, h, text=None, box=None, extra: list[str] = ()):
        """The Notices panel (bottom left, or box). Every line is kept inside it: what doesn't fit ends with …"""
        nx0, ny0, nx1, ny1 = box or (120, h - 122, min(720, w - 470), h - 24)
        p.glass((nx0, ny0, nx1, ny1), 16, tint=(10, 8, 30, 90))
        p.text(nx0 + 22, ny0 + 10, self.fit(_("Notices"), 12, "semi", nx1 - nx0 - 44), 12, "semi")
        p.rect((nx0 + 23, ny0 + 37, nx0 + 41, ny0 + 40), YELLOW + (255,))
        tw, y, bottom = nx1 - nx0 - 44, ny0 + 47, ny1 - 6
        for i, (s, size, fill) in enumerate([(self.message if text is None else text, 10, DIM)]
                                            + [(e, 9, FAINT) for e in extra if e]):
            lh = p.line_h(size)
            room = int((bottom - y) // lh)
            if room < 1 or not s:
                continue
            lines = p.wrap(s, size, "", tw, room)
            p.text(nx0 + 22, y, "\n".join(lines), size, fill=fill)
            y += len(lines) * lh + 6
        return nx0, ny0, nx1, ny1

    def big_button(self, p, w, h, label, fn, ready=True, key="make", primary=True):
        """The yellow launcher button, bottom right (left of the round button). primary=False: Enter doesn't
        press it (an action that replaces / recycles files or runs for long needs a click or a focused Tab)."""
        bh = 74
        bw = SIDE_COL - 74 - 18                    # exactly under the right column: never over the main panel
        bx, by = w - 36 - 74 - 18 - bw, h - 24 - bh - 12
        hot = self.hover_key == key
        color = ((YELLOW_HI if hot else YELLOW) + (255,)) if ready else (120, 112, 150, 255)
        p.pill((bx, by, bx + bw, by + bh), color, ink_circle=True)
        p.icon(bx + bh / 2 + bh * 0.12, by + bh / 2, "play", 13, YELLOW_HEX if ready else "#8a84a8")
        size = next((sz for sz in (17, 15, 13, 12) if p.tw(label, sz, "semi") <= bw - bh - 20), 12)
        p.text(bx + bh + (bw - bh) / 2 - 6, by + bh / 2, self.fit(label, size, "semi", bw - bh - 20), size, "semi",
               fill=YELLOW_INK if ready else "#3b3656", anchor="center")
        self.hits.append(((bx, by, bx + bw, by + bh), fn, key))
        if ready and primary:
            self.primary_key = key                 # Enter with no focus ring presses it (CanvasPage keyboard)
        return bx, by, bw, bh

    def round_button(self, p, cx, cy, icon, fn, key):
        p.circle(cx, cy, 74, (40, 36, 70, 235 if self.hover_key == key else 200))
        p.icon(cx, cy, icon, 17, WHITE if self.hover_key == key else DIM)
        self.hits.append(((cx - 37, cy - 37, cx + 37, cy + 37), fn, key))

    # ------------------------------------------------------------ card page (the Template Generator: tgpage)
    def show_page(self, page: str):
        if page == self.page:
            return
        self.sheet = None
        order = [s for s, _x in STEPS]
        if page in order and self.page in order:
            self.slide(order.index(page) - order.index(self.page))
        if self.page == "card":
            self.tg_commit()
            self.tg_pick = None
        if self.page in ("music", "render"):
            self.commit_sound()
        self.page = page
        if page in ("card", "done", "clips", "music", "render"):
            self.message = ""
        else:
            self.message = self.summary() if self.recs and not self.pending else self.message
        self.redraw()

    def later_steps(self):
        self.message = _("Render is still in Video Maker's window: the Render button on the Music page opens it.")
        self.redraw()

    def pick_preset(self, preset: str):
        """The Preset picker: "" = Auto, else this preset whatever the takes read (ODYSSEY, which the screen reading
        doesn't know, in the Recorder's StarRail.exe folder). Takes read as another preset are left out of the run;
        takes read as no preset go with it. Kept until another folder is shown."""
        if preset == self.preset_force:
            return
        before = self.preset()
        self.preset_force = preset
        if self.preset() != before:
            self.project_path, self.card_out, self.draft_key = "", "", None
            self.slide(1)
        self.message = (_("Preset: {preset}, whatever the takes read. Auto goes back to reading them.").format(
            preset=PRESET_NAMES.get(preset, preset.title())) if preset else self.summary())
        self.redraw_later()

    def preset(self) -> str:
        return self.preset_force or self.auto_preset()

    def auto_preset(self) -> str:
        """The preset the takes are read as (the most common one, or the run picked), else the folder's name."""
        if self.run_pick and self.run_pick in self.presets_here():
            return self.run_pick
        presets = [r.ident.preset for r in self.recs.values() if r.ident and r.ident.preset]
        if presets:
            return self._most(presets, lambda r: r.ident.preset)
        # no recording read as a preset (a mode the screen reading doesn't know, e.g. ODYSSEY): the folder's name
        # picks it, as rules.json says
        key = (self.folder, id(self.book))
        if getattr(self, "_folder_preset", (None, ""))[0] != key:
            try:
                got = self.book.detect(self.folder) or "" if self.folder else ""
            except OSError:
                got = ""
            self._folder_preset = (key, got)
        return self._folder_preset[1]

    def fit(self, text: str, size: int, weight: str, width: float) -> str:
        """text cut with … to fit width (96-dpi units), measured with the real font."""
        return fit_text(text, size, weight, width * self.k)

    def on_show(self):
        wait = getattr(self, "_study_wait", None)
        if wait and self.phases_saved_at(wait[0], "SUPERSTRING") > wait[1]:
            self._study_wait = None
            pp, _x = self.final_video(self.slots()[0])
            if pp:
                self.write_description(pp, _("Phases saved in Study."))

    def headline(self) -> str:
        p = self.preset()
        return {"MEMORIAL": "Memorial Arena", "SUPERSTRING": "Superstring", "STARWARD": "Starward",
                "ANOMALY": "Anomaly", "ODYSSEY": "Odyssey"}.get(p) or _("Recordings")

    def short_folder(self) -> str:
        p = Path(self.folder)
        return "…\\" + "\\".join(p.parts[-2:]) if len(p.parts) > 2 else str(p)

    # ------------------------------------------------------------ events
    def hit(self, e):
        ex, ey = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= ex <= x1 and y0 <= ey <= y1:
                return fn, key, (x0, y0, x1, y1)
        return None, None, None

    def on_click(self, e):
        if self.page == "card":
            self.cv.focus_set()                       # leaving a text field keeps what was typed
        fn, _k, _b = self.hit(e)
        if fn:
            fn()

    def on_double(self, e):
        """Double-click watches a take or a clip; anywhere else it counts as a second click (False)."""
        _f, key, _b = self.hit(e)
        if isinstance(key, tuple) and key[0] == "tile":
            os.startfile(key[1])   # watch it in the default player
        elif isinstance(key, tuple) and key[0] == "clip" and self.cproj:
            files = getattr(self.cproj, key[1])
            if key[2] < len(files) and Path(files[key[2]]).exists():
                os.startfile(files[key[2]])
        else:
            return False

    def on_wheel(self, e):
        if self.sheet is not None:
            return self.sheet.wheel(e.delta, e.x / self.k, e.y / self.k)
        if self.page == "card" and self.tg_wheel(e):
            return
        if self.pk and self.page == "music":
            side = "lib_scroll" if e.x / self.k < self.pk["split"] else "pl_scroll"
            self.pk[side] = max(0, self.pk[side] - int(e.delta / 120) * 3)
            self.redraw_later()
        elif self.page == "music" and self.wheel_sound(e):
            return
        elif self.page in ("clips", "music"):
            self.clips_scroll = max(0.0, self.clips_scroll - e.delta / 120 * 60)
            self.redraw_later()

    def on_motion(self, e):
        fn, key, box = self.hit(e)
        cursor = "hand2" if fn else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, box)      # an overlay: moving the mouse never repaints the page

    def pick_folder(self):
        f = filedialog.askdirectory(parent=self, initialdir=self.folder, title=_("Recordings folder"))
        if f:
            self.load(f)


def main(folder: str | None = None):
    """Honkai Studio's window, in Video Maker mode."""
    from studio.shell import run
    run("video", folder=folder)
