"""Music Video mode: a song + videos -> a video cut on the beat, a circle visualizer around a logo, the lyrics.

Steps (left bar):
  Song     pick a song of the music library: its beats, tempo and loud parts are found
  Videos   add videos: each is studied once (scenes, motion, black bars)
  Lyrics   found online (LRCLIB) or in the .lrc next to the song; paste them and "Line up" if not found
  Plan     which piece of which video plays on each beat span: Swap, Lock, Shuffle, pace
  Look     visualizer, logo, lyrics, beat flash: a still of the result follows every change
  Render   the video, into the render folder (Settings › Folders) / Music Video
Everything is remembered in musicvideo.json (per song: the plan), defaults in musicvideo/styles.json.
"""
from __future__ import annotations

import copy
import json
import math
import os
import queue
import re
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog

from PIL import Image, ImageDraw

from studio.canvaspage import CanvasPage, Slider
from studio.i18n import _, N_, ngettext
from studio.librarypage import LibraryPage
from studio.switcher import draw_switch, mode_name
from studio.watch import watch
from videomaker.engine import AUDIO_EXT, VIDEO_EXT, render_dir
from studio.look import DIM, FAINT, GOLD, GOLD_HEX, SIDE_W, WHITE, YELLOW, YELLOW_INK, Paint, ribbon_band
from videomaker.pages.common import SIDE_COL
from videomaker.launcher import Recordings
from videomaker.musicpicker import UserConfig
from videomaker.tgpage import PANEL_TINT

from . import STATE, STYLES, lyrics, plan, render
from .audio import Song, analyze
from .scenes import Study, cached, study

STEPS = [("music", N_("Song")), ("video", N_("Videos")), ("edit", N_("Lyrics")), ("clips", N_("Plan")),
         ("\ue790", N_("Look")), ("render", N_("Render"))]
PAGES = ["song", "videos", "lyrics", "plan", "look", "render"]
PACES = {"Calm": {"loud": 2, "mid": 4, "quiet": 8}, "Normal": {"loud": 1, "mid": 2, "quiet": 4},
         "Fast": {"loud": 1, "mid": 1, "quiet": 2}}
PACE_NAMES = {"Calm": N_("Calm"), "Normal": N_("Normal"), "Fast": N_("Fast")}      # shown; the keys are stored
PALETTE = ["#ffe14a", "#ffffff", "#7fe7ff", "#ff7ad9", "#b48cff", "#ff5a5a", "#7dff9a"]
VIDEO_COLORS = [(255, 225, 74), (127, 231, 255), (255, 122, 217), (180, 140, 255), (125, 255, 154),
                (255, 160, 90), (255, 90, 90), (200, 200, 220)]
FIELD_BG, FIELD_EDGE = "#231d4e", "#4b4385"
ROW = 34


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def fmt_t(t: float) -> str:
    return f"{int(t // 60)}:{int(t % 60):02d}"


def safe_name(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", s)
    return " ".join(s.split())[:90].strip(" .") or "Music video"


class MusicVideoPage(CanvasPage, tk.Frame):
    preload = False      # not built ahead: it analyses the last song and studies every chosen video in the background
    round_button = Recordings.round_button
    big_button = Recordings.big_button
    notices = Recordings.notices
    side_box = Recordings.side_box
    fit = Recordings.fit
    entry = LibraryPage.entry
    _typed = LibraryPage._typed
    button = LibraryPage.button
    bw = LibraryPage.bw
    base = LibraryPage.base

    def __init__(self, master):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.hits: list = []
        self.hover_key = None
        self.message = ""
        self._base = None
        self._job = None
        self.entries: dict = {}
        self.calls: queue.Queue = queue.Queue()
        self.page = "song"
        self.state = self.load_state()
        self.defaults = self.load_defaults()
        self.song: Song | None = None
        self.song_busy = ""
        self.studies: dict[str, Study] = {}
        self.study_prog: dict[str, float] = {}
        self.study_err: dict[str, str] = {}
        self.study_q: queue.Queue = queue.Queue()
        self.pieces: list[plan.Piece] = []
        self.sel = -1                           # chosen piece (Plan)
        self.view_t0 = 0.0                      # Plan: the start of the close-up
        self.lines: list[lyrics.Line] = []
        self.lyric_state = ""                   # file / found / plain / none / instrumental / pasted / busy
        self.lyric_text = None                  # tk.Text of the Lyrics page
        self._lyric_job = None
        self.song_search = ""
        self.song_scroll = 0
        self.vid_scroll = 0                     # Videos: the first row shown
        self._remove_job = None                 # Videos: save + plan again once removals stop
        self.song_files: list[str] = []
        self.still_img: Image.Image | None = None
        self.still_t = None
        self._still_job = None
        self._still_busy = False
        self._overlay = None
        self.rendering = None                   # {"progress", "text", "cancel": Event, "out"}
        self.rendered = ""
        self.thumbs: dict = {}
        self.tap = None                         # Tap along running: {"i", "t0", "ready"}
        self.tap_lines: list[lyrics.Line] = []
        self.look_tab = "visualizer"
        self.lyrics_view = "text"                      # the Lyrics tab of Look: Text (colours, place) or Motion
        self.lt0, self.lspan = 0.0, 20.0        # Lyrics timeline: its start and length (seconds)
        self.sel_line = -1                      # the line chosen on the timeline
        self.lcursor = None                     # where Play starts when no line is chosen
        self.play = None                        # the song playing on the Lyrics page: {"t0", "from"}
        self._strip = None                      # (x0, y0, x1, y1, t0, span) of the timeline, for the playhead
        self.keys = [("<Escape>", self.escape), ("<space>", self.tap_key)]
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.init_canvas_page()
        threading.Thread(target=self.study_worker, daemon=True).start()
        watch(self, STYLES, self.styles_changed)
        self.load_songs()
        for v in self.state.get("videos", []):
            self.queue_study(v)
        if self.state.get("song") and Path(self.state["song"]).exists():
            self.choose_song(self.state["song"], first=True)
        self.after(60, self.poll)

    # ------------------------------------------------------------ settings
    @staticmethod
    def load_state() -> dict:
        try:
            d = json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d.setdefault("videos", [])
        d.setdefault("look", {})
        d.setdefault("plans", {})
        d.setdefault("pace", "Normal")
        d.setdefault("seed", 1)
        return d

    @staticmethod
    def load_defaults() -> dict:
        try:
            return json.loads(STYLES.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def styles_changed(self):
        self.defaults = self.load_defaults()
        self.look_changed()

    def save(self):
        try:
            STATE.write_text(json.dumps(self.state, indent=1, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            self.message = _("⚠ musicvideo.json could not be saved: {error}").format(error=e)

    def style(self) -> dict:
        s = deep_merge(self.defaults, self.state.get("look", {}))
        s.pop("_help", None)
        return s

    def get(self, path: str, default=None):
        cur = self.style()
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def put(self, path: str, value):
        parts = path.split(".")
        cur = self.state["look"]
        for part in parts[:-1]:
            cur = cur.setdefault(part, {})
        cur[parts[-1]] = value
        self.save()
        self.look_changed()

    # ------------------------------------------------------------ background work
    def run(self, fn, done=None, fail=None):
        """fn() in a thread; done(result) / fail(error) back in Tk's thread."""
        def work():
            try:
                res = fn()
            except Exception as e:                     # shown on the page, never a crash
                import traceback
                traceback.print_exc()
                if fail:
                    self.calls.put(lambda e=e: fail(e))
                return
            if done:
                self.calls.put(lambda: done(res))
        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        got = False
        while True:
            try:
                self.calls.get_nowait()()
                got = True
            except queue.Empty:
                break
        if got:
            self.redraw_later()
        self.after(60, self.poll)

    # ------------------------------------------------------------ song
    def library_folder(self) -> str:
        return UserConfig().data.get("music_library") or ""

    def load_songs(self):
        folder = self.library_folder()
        try:
            files = sorted((str(f) for f in Path(folder).iterdir() if f.suffix.lower() in AUDIO_EXT),
                           key=lambda f: Path(f).stem.lower()) if folder else []
        except OSError:
            files = []
        self.song_files = files

    def pick_library(self):
        d = filedialog.askdirectory(parent=self, title=_("Music library folder"), initialdir=self.library_folder() or None)
        if d:
            cfg = UserConfig()
            cfg.library = d
            cfg.save()
            self.load_songs()
            self.redraw_later()

    def pick_song_file(self):
        f = filedialog.askopenfilename(parent=self, title=_("Song"), filetypes=[
            (_("Music"), " ".join(f"*{e}" for e in sorted(AUDIO_EXT))), (_("All files"), "*.*")])
        if f:
            self.choose_song(f)

    def choose_song(self, path: str, first=False):
        path = str(Path(path))
        if self.song and os.path.normcase(self.song.path) == os.path.normcase(path) and not first:
            return
        self.state["song"] = path
        self.save()
        self.song = None
        self.pieces, self.sel, self.lines, self.lyric_state = [], -1, [], ""
        self._overlay, self.still_img = None, None
        self.song_busy = _("Listening to the song…")
        self.set_lyric_text(None)

        def step(msg):
            self.calls.put(lambda: setattr(self, "song_busy", msg))
        self.run(lambda: analyze(path, step), self.song_ready, self.song_failed)
        self.redraw_later()

    def song_ready(self, song: Song):
        if os.path.normcase(song.path) != os.path.normcase(self.state.get("song", "")):
            return
        self.song, self.song_busy = song, ""
        self.view_t0 = 0.0
        self.message = _("{name}: {tempo} BPM, {beats} beats.").format(
            name=Path(song.path).stem, tempo=f"{song.tempo:.0f}", beats=len(song.beats))
        self.load_lyrics()
        self.replan(keep_saved=True)

    def song_failed(self, e):
        self.song_busy = ""
        self.message = _("⚠ {error}").format(error=e)

    # ------------------------------------------------------------ videos
    def add_videos(self):
        files = filedialog.askopenfilenames(parent=self, title=_("Videos for the music video"), filetypes=[
            (_("Videos"), " ".join(f"*{e}" for e in sorted(VIDEO_EXT))), (_("All files"), "*.*")])
        self.add_paths(files)

    def add_folder(self):
        d = filedialog.askdirectory(parent=self, title=_("A folder of videos"))
        if d:
            self.add_paths(sorted(str(f) for f in Path(d).iterdir() if f.suffix.lower() in VIDEO_EXT))

    def add_paths(self, files):
        have = {os.path.normcase(v) for v in self.state["videos"]}
        added = 0
        for f in files:
            f = str(Path(f))
            if os.path.normcase(f) not in have:
                self.state["videos"].append(f)
                have.add(os.path.normcase(f))
                self.queue_study(f)
                added += 1
        if added:
            self.save()
            self.message = ngettext("{n} video added: studying them…", "{n} videos added: studying them…",
                                    added).format(n=added)
        self.redraw_later()

    def remove_video(self, v):
        self.remove_videos([v])

    def remove_all_videos(self):
        n = len(self.state["videos"])
        self.remove_videos(list(self.state["videos"]))
        if n:
            self.message = ngettext("{n} video taken off the list (the files are kept).",
                                    "{n} videos taken off the list (the files are kept).", n).format(n=n)

    def remove_videos(self, gone):
        """Take videos off the list (never the files). The list changes at once; saving and planning again wait
        until the clicks stop, so several removals in a row stay quick."""
        gone = set(gone)
        self.state["videos"] = [x for x in self.state["videos"] if x not in gone]
        for v in gone:
            self.studies.pop(v, None)
            self.study_prog.pop(v, None)
            self.study_err.pop(v, None)
        self.vid_scroll = min(self.vid_scroll, max(0, len(self.state["videos"]) - 1))
        if self._remove_job:
            self.after_cancel(self._remove_job)
        self._remove_job = self.after(600, self.removed)
        self.redraw_later()

    def removed(self):
        self._remove_job = None
        self.save()
        self.replan()

    def queue_study(self, v):
        st = cached(v) if Path(v).exists() else None
        if st is not None:
            st.path = v                                   # the cache may have been made under another spelling
            self.studies[v] = st
            render.set_crop(v, st.crop)
            return
        if not Path(v).exists():
            self.study_err[v] = "missing"
            return
        self.study_prog[v] = 0.0
        self.study_q.put(v)

    def study_worker(self):
        while True:
            v = self.study_q.get()
            if v not in self.state["videos"]:
                continue

            def prog(f, v=v):
                self.calls.put(lambda: self.study_prog.__setitem__(v, f))
            try:
                st = study(v, prog, lambda v=v: v not in self.state["videos"])
            except Exception as e:
                self.calls.put(lambda e=e, v=v: self.study_failed(v, e))
                continue
            if st is not None:
                self.calls.put(lambda st=st, v=v: self.study_done(v, st))

    def study_done(self, v, st: Study):
        self.study_prog.pop(v, None)
        st.path = v
        self.studies[v] = st
        render.set_crop(v, st.crop)
        if not self.study_prog:
            self.message = _("Every video studied.")
            self.replan(keep_saved=True)

    def study_failed(self, v, e):
        self.study_prog.pop(v, None)
        self.study_err[v] = str(e)

    def ready_studies(self) -> list[Study]:
        return [self.studies[v] for v in self.state["videos"] if v in self.studies]

    # ------------------------------------------------------------ plan
    def song_key(self) -> str:
        return os.path.normcase(os.path.abspath(self.song.path)) if self.song else ""

    def plan_key(self) -> dict:
        return {"videos": sorted(os.path.normcase(os.path.abspath(s.path)) for s in self.ready_studies()),
                "pace": self.state.get("pace", "Normal")}

    def cuts(self) -> dict:
        return {**self.get("cuts", {}), **PACES.get(self.state.get("pace", "Normal"), {})}

    def replan(self, keep_saved=False, shuffle=False):
        """Plan again (locked pieces stay). keep_saved: the song's saved plan, if it was made from the same
        videos and pace."""
        if not self.song:
            return self.redraw_later()
        sts = self.ready_studies()
        saved = self.state["plans"].get(self.song_key(), {})
        if keep_saved and saved.get("key") == self.plan_key() and saved.get("pieces"):
            self.pieces = plan.from_json(saved["pieces"])
            same = {os.path.normcase(os.path.abspath(v)): v for v in self.state["videos"]}
            for q in self.pieces:                       # the videos as they were added (one spelling)
                q.video = same.get(os.path.normcase(os.path.abspath(q.video)), q.video) if q.video else ""
        elif sts and not self.study_prog:
            if shuffle:
                self.state["seed"] = int(self.state.get("seed", 1)) + 1
            self.pieces = plan.make(self.song, sts, self.cuts(), int(self.state.get("seed", 1)), self.pieces)
            self.store_plan()
        else:
            self.pieces = plan.make(self.song, [], self.cuts()) if not sts else self.pieces
        self.sel = min(self.sel, len(self.pieces) - 1)
        self.still_img = None
        self.look_changed()

    def store_plan(self):
        if self.song:
            self.state["plans"][self.song_key()] = {"key": self.plan_key(), "pieces": plan.to_json(self.pieces)}
            self.save()

    def set_pace(self, name):
        self.state["pace"] = name
        self.replan()

    def swap(self, i):
        if 0 <= i < len(self.pieces) and self.song:
            if plan.swap(self.song, self.ready_studies(), self.pieces, i, int(time.time() * 1000) % 100000):
                self.store_plan()
                self.message = _("Another piece for that beat.")
            else:
                self.message = _("No other piece fits there.")
            self.look_changed()

    def lock(self, i):
        if 0 <= i < len(self.pieces):
            self.pieces[i].locked = not self.pieces[i].locked
            self.store_plan()
            self.redraw_later()

    def watch_here(self, t: float, span: float = 12.0):
        """A quick half-size render of span seconds around t, opened in the video player."""
        if not self.song or not self.pieces:
            return
        from . import CACHE
        out = CACHE / "preview.mp4"
        t0 = max(0.0, t - 2.0)
        self.message = _("Making a preview from {time}…").format(time=fmt_t(t0))
        self.run(lambda: render.render(self.style(), self.song, self.pieces, self.lines, out, t_from=t0,
                                       t_to=t0 + span, scale=0.5),
                 lambda f: (os.startfile(f), setattr(self, "message", _("Preview opened in the video player."))),
                 lambda e: setattr(self, "message", _("⚠ Preview failed: {error}").format(error=e)))
        self.redraw_later()

    # ------------------------------------------------------------ lyrics
    def load_lyrics(self):
        song = self.song
        lines, st = lyrics.load(song.path)
        if st:
            self.lines, self.lyric_state = lines, st
            self.set_lyric_text(self.lyrics_as_text())
            return
        self.find_online()

    def find_online(self):
        if not self.song:
            return
        song = self.song
        self.lyric_state = "busy"
        self.message = _("Looking for the lyrics online (lrclib.net)…")
        self.run(lambda: lyrics.lookup(song.path, song.duration), lambda r: self.lyrics_found(song, *r),
                 lambda e: self.lyrics_found(song, [], "offline", e))
        self.redraw_later()

    def lyrics_found(self, song, lines, st, err=None):
        if song is not self.song:
            return
        if st == "found":
            self.lines, self.lyric_state = lines, "found"
            self.save_lyrics()
            self.message = ngettext("Lyrics found online: {n} line, saved next to the song (.lrc).",
                                    "Lyrics found online: {n} lines, saved next to the song (.lrc).",
                                    len(lines)).format(n=len(lines))
        elif st == "plain":
            self.lines = lyrics.align("\n".join(l.text for l in lines), song.energy, Song.STEP, song.beats,
                                      song.duration)
            self.lyric_state = "pasted"
            self.save_lyrics()
            self.message = _("Lyrics found online, but without times: use Tap along on the Lyrics page to time them.")
        elif st == "instrumental":
            self.lines, self.lyric_state = [], "instrumental"
            self.message = _("This song is instrumental (lrclib.net): no lyrics.")
        elif st == "offline":
            self.lines, self.lyric_state = [], "none"
            self.message = _("⚠ lrclib.net couldn't be reached ({error}). Paste the lyrics on the Lyrics page.").format(error=err)
        else:
            self.lines, self.lyric_state = [], "none"
            self.message = _("No lyrics found online. Paste them on the Lyrics page, then Tap along.")
        self.set_lyric_text(self.lyrics_as_text())
        self.look_changed()

    def lyrics_as_text(self) -> str:
        if not self.lines:
            return ""
        return "\n".join(ln for ln in lyrics.to_lrc(self.lines).splitlines() if ln.strip() and not ln.endswith("]"))

    def save_lyrics(self):
        if self.song:
            try:
                lyrics.save(self.song.path, self.lines, self.lyric_state == "instrumental")
            except OSError as e:
                self.message = _("⚠ The .lrc could not be saved next to the song: {error}").format(error=e)

    def set_instrumental(self):
        if self.lyric_state == "instrumental":
            self.lyric_state = "none"
            self.save_lyrics()                                  # the .lrc keeps only the title
            self.message = _("Marked as having lyrics: paste them, or Find online.")
        else:
            self.lines, self.lyric_state = [], "instrumental"
            self.save_lyrics()
            self.set_lyric_text("")
            self.message = _("No lyrics on this song.")
        self.look_changed()

    def box_lines(self) -> list[str]:
        """The lines typed or pasted in the box, without their times."""
        if self.lyric_text is None:
            return [l.text for l in self.lines]
        text = self.lyric_text.get("1.0", "end")
        return [x for x in (" ".join(lyrics.TAG.sub("", l).split()) for l in text.splitlines()) if x]

    def line_up(self):
        """A quick first guess of the times (spread over the song): Tap along gives the real ones."""
        if not self.song:
            return
        plain = self.box_lines()
        if not plain:
            self.message = _("Paste the lyrics first (one line per sung line).")
            return self.redraw_later()
        self.lines = lyrics.align("\n".join(plain), self.song.energy, Song.STEP, self.song.beats, self.song.duration)
        self.lyric_state = "pasted"
        self.save_lyrics()
        self.set_lyric_text(self.lyrics_as_text())
        self.message = ngettext("{n} line spread over the song (a guess). Tap along to time it for real.",
                                "{n} lines spread over the song (a guess). Tap along to time them for real.",
                                len(self.lines)).format(n=len(self.lines))
        self.look_changed()

    # -- Tap along: the song plays, Space starts each line
    TAP_REACTION = 0.15                 # a key press comes about this late after the line is heard

    def start_tap(self):
        if not self.song or self.tap:
            return
        plain = self.box_lines()
        if not plain:
            self.message = _("Paste the lyrics first (one line per sung line), then Tap along.")
            return self.redraw_later()
        old = {l.text: l for l in self.lines}
        self.tap_lines = [lyrics.Line(old[t].t if t in old else 0.0, t) for t in plain]
        self.tap = {"i": 0, "t0": None, "ready": False}
        self.message = _("Getting the song ready…")
        self.cv.focus_set()
        song = self.song
        self.stop_play()

        def make():
            return self.song_wav(song)

        def go(f):
            if not self.tap:
                return
            import winsound
            winsound.PlaySound(str(f), winsound.SND_FILENAME | winsound.SND_ASYNC)
            self.tap.update(t0=time.perf_counter(), ready=True)
            self.message = _("Press Space as each line starts. Esc stops.")
            self.tap_tick()

        def fail(e):
            self.tap = None
            self.message = _("⚠ The song can't be played: {error}").format(error=e)
        self.run(make, go, fail)
        self.redraw_later()

    def tap_tick(self):
        if self.tap:
            if time.perf_counter() - self.tap["t0"] > self.song.duration + 1:
                return self.stop_tap(done=True)
            self.redraw_later()
            self.after(150, self.tap_tick)

    def tap_key(self, e=None):
        if self.focus_get() is self.lyric_text:
            return
        if self.play and self.play.get("t0") and not self.tap:
            return self.play_tap()
        tp = self.tap
        if not tp or not tp["ready"]:
            return
        t = max(0.0, time.perf_counter() - tp["t0"] - self.TAP_REACTION)
        i = tp["i"]
        if i < len(self.tap_lines):
            self.tap_lines[i].t = round(t, 2)
            tp["i"] = i + 1
        if tp["i"] >= len(self.tap_lines):
            self.after(1500, lambda: self.stop_tap(done=True))
        self.redraw_later()
        return "break"

    def stop_tap(self, e=None, done=False):
        tp, self.tap = self.tap, None
        if not tp:
            return
        try:
            import winsound
            winsound.PlaySound(None, 0)
        except Exception:
            pass
        n = tp["i"]
        if n:
            lines = self.tap_lines
            # lines not tapped keep their order after the last tapped one
            for k in range(n, len(lines)):
                lines[k].t = max(lines[k].t, lines[k - 1].t + 0.5)
            self.lines = lyrics.finish(sorted(lines, key=lambda l: l.t), self.song.duration)
            self.lyric_state = "pasted"
            self.save_lyrics()
            self.set_lyric_text(self.lyrics_as_text())
            self.message = (ngettext("All {n} line timed and saved.", "All {n} lines timed and saved.", n).format(n=n)
                            if n == len(lines) else
                            _("{n} of {total} lines timed and saved. Tap along again for the rest.").format(
                                n=n, total=len(lines)))
            self.look_changed()
        else:
            self.message = _("Tap along stopped.")
        self.redraw_later()

    # -- the timeline: each line a block, dragged; the song played from a spot
    def song_wav(self, song) -> Path:
        """The song as a .wav (kept in the cache): winsound plays only .wav files."""
        import subprocess
        from . import CACHE
        from .audio import NO_WINDOW, ffmpeg, file_key
        wav = CACHE / f"song_{file_key(song.path)}.wav"
        if not wav.exists():
            CACHE.mkdir(parents=True, exist_ok=True)
            part = wav.with_suffix(".part.wav")
            subprocess.run([ffmpeg(), "-y", "-v", "error", "-i", song.path, "-vn", "-ac", "2", "-ar", "44100",
                            "-c:a", "pcm_s16le", str(part)], check=True, creationflags=NO_WINDOW)
            os.replace(part, wav)
        return wav

    def play_from(self, t):
        if not self.song or self.tap:
            return
        self.stop_play()
        song = self.song
        t = max(0.0, min(song.duration - 0.5, t))
        self.play = {"from": t, "t0": None}
        self.message = _("Getting the song ready…")
        from . import CACHE

        def make():
            import wave
            full = self.song_wav(song)
            out = CACHE / "play.wav"
            with wave.open(str(full), "rb") as r:
                r.setpos(min(r.getnframes() - 1, int(t * r.getframerate())))
                data = r.readframes(r.getnframes())
                with wave.open(str(out), "wb") as w:
                    w.setparams(r.getparams())
                    w.writeframes(data)
            return out

        def go(f):
            if not self.play or self.song is not song:
                return
            import winsound
            winsound.PlaySound(str(f), winsound.SND_FILENAME | winsound.SND_ASYNC)
            self.play["t0"] = time.perf_counter() - t
            self.message = self._play_msg = (
                _("Playing. Space: the chosen line starts now (then the next one is chosen). Esc stops.")
                if self.sel_line >= 0 else _("Playing. Click a line, then Space starts it. Esc stops."))
            self.play_tick()
            self.redraw_later()

        def fail(e):
            self.play = None
            self.message = _("⚠ The song can't be played: {error}").format(error=e)
        self.run(make, go, fail)
        self.redraw_later()

    def play_now(self) -> float:
        return time.perf_counter() - self.play["t0"] if self.play and self.play.get("t0") else -1.0

    def stop_play(self):
        if self.play:
            self.play = None
            try:
                import winsound
                winsound.PlaySound(None, 0)
            except Exception:
                pass
            if self.message and self.message == getattr(self, "_play_msg", None):
                self.message = ""
            self.redraw_later()

    def play_tick(self):
        if not self.play:
            return
        now = self.play_now()
        if now > self.song.duration:
            return self.stop_play()
        st = self._strip
        if self.page == "lyrics" and st:
            x0, y0, x1, y1, t0, span = st
            if not (t0 <= now <= t0 + span * 0.92):            # keep the playhead in view
                self.lt0 = max(0.0, min(max(0.0, self.song.duration - self.lspan), now - self.lspan * 0.1))
                self.redraw_later()
            else:
                x = (x0 + (now - t0) / span * (x1 - x0)) * self.k
                self.cv.coords("playhead", x, y0 * self.k, x, y1 * self.k)
                self.cv.tag_raise("playhead")
        self.after(40, self.play_tick)

    def play_tap(self):
        """Space while playing: the chosen line starts now (its length kept), then the next one is chosen."""
        i = self.sel_line
        if not (0 <= i < len(self.lines)):
            return "break"
        t = max(0.0, self.play_now() - self.TAP_REACTION)
        l = self.lines[i]
        self.retime_line(i, t, t + (l.end - l.t), "move")
        nxt = self.lines.index(l) + 1
        self.sel_line = nxt if nxt < len(self.lines) else -1
        return "break"

    def select_line(self, i):
        self.sel_line = -1 if i == self.sel_line else i
        t = self.lyric_text
        if t is not None:
            t.tag_remove("cur", "1.0", "end")
            if self.sel_line >= 0:
                t.tag_add("cur", f"{i + 1}.0", f"{i + 1}.end")
                t.see(f"{i + 1}.0")
        self.redraw_later()

    def retime_line(self, i, a, b, mode):
        """Line i now starts at a and ends at b. mode: move (its word times move with it) or start / end
        (they are stretched). A line that touched its neighbour keeps touching it; lines never overlap."""
        lines = self.lines
        if not (0 <= i < len(lines)) or not self.song:
            return
        dur = self.song.duration
        touch = [k + 1 < len(lines) and lines[k].end >= lines[k + 1].t - 0.05 for k in range(len(lines))]
        l = lines[i]
        a = max(0.0, min(dur - 0.2, a))
        b = max(a + 0.2, min(dur, b))
        if l.words:
            if mode == "move":
                l.words = [(wt + a - l.t, w) for wt, w in l.words]
            else:
                k = (b - a) / max(0.05, l.end - l.t)
                l.words = [(a + (wt - l.t) * k, w) for wt, w in l.words]
        l.t, l.end = round(a, 2), round(b, 2)
        if i > 0 and touch[i - 1]:
            p = lines[i - 1]
            p.end = max(p.t + 0.2, min(l.t, p.t + lyrics.LINE_MAX))
        lines.sort(key=lambda x: x.t)
        for k in range(len(lines) - 1):                      # no overlap
            if lines[k].end > lines[k + 1].t:
                lines[k].end = max(lines[k].t + 0.1, lines[k + 1].t)
        self.sel_line = lines.index(l)
        if self.lyric_state in ("none", ""):
            self.lyric_state = "pasted"
        self.save_lyrics()
        self.set_lyric_text(self.lyrics_as_text())
        if self.lyric_text is not None and self.sel_line >= 0:
            self.lyric_text.tag_add("cur", f"{self.sel_line + 1}.0", f"{self.sel_line + 1}.end")
        self.message = _("“{text}” now {start} → {end}, saved.").format(
            text=l.text[:40], start=fmt_t(l.t), end=fmt_t(l.end))
        self.look_changed()

    def lyric_timeline(self, p, box):
        """The song around the lyrics: an overview of the whole song on top, then lt0 … lt0 + lspan with every
        line as a block (two lanes, so neighbours don't hide each other)."""
        X, y, X1, y1 = box
        dur = self.song.duration
        self.lspan = min(self.lspan, dur)
        self.lt0 = max(0.0, min(max(0.0, dur - self.lspan), self.lt0))
        t0, span = self.lt0, self.lspan
        # overview
        oy0, oy1 = y, y + 12
        p.pill((X, oy0 + 3, X1, oy1 - 3), (255, 255, 255, 30))
        for l in self.lines:
            x = X + l.t / dur * (X1 - X)
            p.rect((x, oy0 + 2, x + 1.2, oy1 - 2), (255, 255, 255, 120))
        wx0, wx1 = X + t0 / dur * (X1 - X), X + (t0 + span) / dur * (X1 - X)
        p.outline((wx0, oy0, max(wx0 + 6, wx1), oy1), 4, GOLD + (255,), 1)
        OverviewDrag(self, (X, oy0 - 3, X1, oy1 + 3)).add()
        # close-up
        sy0, sy1 = oy1 + 8, y1 - 14
        sbox = (X, sy0, X1, sy1)
        p.rect(sbox, (0, 0, 0, 60))
        self.energy_graph(p, (X, sy0 + (sy1 - sy0) * 0.45, X1, sy1), t0, t0 + span, beats=True)
        W = X1 - X

        def xt(t):
            return X + (t - t0) / span * W
        step = 5 if span <= 30 else 10 if span <= 60 else 20
        tt = (int(t0 // step) + 1) * step
        while tt < t0 + span:
            p.text(xt(tt), sy1 + 2, fmt_t(tt), 7, fill=FAINT, anchor="n")
            tt += step
        blocks = []
        lane_h = (sy1 - sy0 - 10) / 2
        for i, l in enumerate(self.lines):
            if l.end < t0 or l.t > t0 + span:
                continue
            ly0 = sy0 + 4 + (i % 2) * (lane_h + 2)
            bx0, bx1 = xt(l.t), max(xt(l.t) + 4, xt(l.end))
            vis = (max(X, bx0), ly0, min(X1, bx1), ly0 + lane_h)
            sel = i == self.sel_line
            p.pill(vis, (246, 215, 122, 235) if sel else (255, 255, 255, 54))
            if vis[2] - vis[0] > 26:
                p.text(vis[0] + 8, ly0 + lane_h / 2, self.fit(l.text, 8, "semi" if sel else "", vis[2] - vis[0] - 14),
                       8, "semi" if sel else "", fill=YELLOW_INK if sel else WHITE, anchor="w")
            blocks.append((i, (bx0, ly0, bx1, ly0 + lane_h)))
        if self.lcursor is not None and t0 <= self.lcursor <= t0 + span:
            cx = xt(self.lcursor)
            p.rect((cx - 0.6, sy0, cx + 0.6, sy1), (255, 255, 255, 170))
        self._strip = (X, sy0, X1, sy1, t0, span)
        k = self.k
        now = self.play_now()
        hx = xt(now) if t0 <= now <= t0 + span else -100

        def op(cv):
            cv.create_line(hx * k, sy0 * k, hx * k, sy1 * k, fill="#ffd84a", width=max(2, round(2 * k)),
                           tags=("t", "playhead"))
        p.ops.append(op)
        self.drags.append((sbox, LineDrag(self, sbox, t0, span, blocks)))

    def nudge(self, dt):
        if self.lines:
            self.lines = lyrics.shift(self.lines, dt)
            self.save_lyrics()
            self.set_lyric_text(self.lyrics_as_text())
            self.message = (_("Lyrics later by {s:.2f} s.") if dt > 0 else _("Lyrics earlier by {s:.2f} s.")).format(s=abs(dt))
            self.look_changed()

    def set_lyric_text(self, text):
        self._lyric_set = text
        if self.lyric_text is not None and text is not None:
            self.lyric_text.delete("1.0", "end")
            self.lyric_text.insert("1.0", text)
            self.lyric_text.edit_modified(False)

    def lyric_widget(self):
        if self.lyric_text is None:
            frame = tk.Frame(self.cv, bg=FIELD_BG, highlightthickness=1, highlightbackground=FIELD_EDGE,
                             highlightcolor="#f6d77a")
            t = tk.Text(frame, bg=FIELD_BG, fg=WHITE, insertbackground=WHITE, relief="flat", bd=0, wrap="none",
                        font=("Segoe UI", 10), highlightthickness=0, selectbackground="#5a4ea0", undo=True,
                        padx=round(10 * self.k), pady=round(8 * self.k), spacing1=round(2 * self.k))
            t.pack(fill="both", expand=True)
            t.frame = frame
            t.bind("<<Modified>>", self.lyric_typed)
            t.tag_configure("cur", background="#4a3f90")
            self.lyric_text = t
            if getattr(self, "_lyric_set", None):
                self.set_lyric_text(self._lyric_set)
        return self.lyric_text

    def lyric_typed(self, e=None):
        t = self.lyric_text
        if t is None or not t.edit_modified():
            return
        t.edit_modified(False)
        if self._lyric_job:
            self.after_cancel(self._lyric_job)
        self._lyric_job = self.after(900, self.lyric_read)

    def lyric_read(self):
        """Typed text with [mm:ss] times: read and saved. Text without times waits for Line up."""
        self._lyric_job = None
        text = self.lyric_text.get("1.0", "end").strip()
        if lyrics.TAG.search(text):
            self.lines = lyrics.finish(lyrics.parse_lrc(text), self.song.duration if self.song else None)
            if self.lyric_state in ("none", "instrumental", ""):
                self.lyric_state = "pasted"
            self.save_lyrics()
            self.look_changed()
        else:
            self.redraw_later()

    # ------------------------------------------------------------ look
    def look_changed(self):
        self._overlay = None
        if self.page == "look":
            self.still_later()
        self.redraw_later()

    def still_later(self, delay=250):
        if self._still_job:
            self.after_cancel(self._still_job)
        self._still_job = self.after(delay, self.make_still)

    def make_still(self):
        self._still_job = None
        if not self.song or self._still_busy:
            if self._still_busy:
                self.still_later(300)
            return
        t = self.preview_t()
        self._still_busy = True
        style, song, pieces, lines, ov = self.style(), self.song, list(self.pieces), list(self.lines), self._overlay

        def work():
            img, ov2 = render.still(style, song, pieces, lines, t, 960, 540, ov)
            return img, ov2

        def done(r):
            self._still_busy = False
            self.still_img, self._overlay = r
            self.still_t = t

        def fail(e):
            self._still_busy = False
            self.message = _("⚠ Preview: {error}").format(error=e)
        self.run(work, done, fail)

    def preview_t(self) -> float:
        if not self.song:
            return 0.0
        t = self.state.get("preview_t")
        if t is None:                                   # the first sung line, else the loudest moment
            if self.lines:
                t = self.lines[0].t + 0.6
            else:
                e = self.song.energy
                t = (e.index(max(e)) * Song.STEP) if e else self.song.duration / 3
        return max(0.0, min(self.song.duration - 0.1, float(t)))

    def set_preview_t(self, t):
        self.state["preview_t"] = float(t)
        self.save()
        self.still_later(10)
        self.redraw_later()

    def choose_logo(self):
        f = filedialog.askopenfilename(parent=self, title=_("Logo (shown inside the circle)"), filetypes=[
            (_("Pictures"), "*.png *.jpg *.jpeg *.webp *.bmp"), (_("All files"), "*.*")])
        if f:
            self.put("logo.path", f)

    # ------------------------------------------------------------ render
    def out_name(self) -> str:
        if self.state.get("out_name_for") == (self.song.path if self.song else "") and self.state.get("out_name"):
            return self.state["out_name"]
        if not self.song:
            return ""
        terms = lyrics.search_terms(self.song.path)
        return safe_name(terms[0] if terms else Path(self.song.path).stem)

    def set_out_name(self, text, final):
        self.state["out_name"] = safe_name(text) if final else text
        self.state["out_name_for"] = self.song.path if self.song else ""
        if final:
            self.save()

    def out_path(self) -> Path:
        """The render folder / Music Video / <name>.mp4: an existing file is never overwritten (name_2…)."""
        d = render_dir() / "Music Video"
        name = safe_name(self.out_name())
        f = d / f"{name}.mp4"
        n = 2
        while f.exists():
            f = d / f"{name}_{n}.mp4"
            n += 1
        return f

    def start_render(self):
        if self.rendering:
            return
        if not self.ready_to_render():
            self.message = self.not_ready_text()
            return self.redraw_later()
        out = self.out_path()
        cancel = threading.Event()
        self.rendering = {"progress": 0.0, "text": _("Starting…"), "cancel": cancel, "out": out, "t0": time.time()}
        self.rendered = ""
        style, song, pieces, lines = self.style(), self.song, list(self.pieces), list(self.lines)

        def prog(f, text):
            self.calls.put(lambda: self.rendering and self.rendering.update(progress=f, text=text))

        def done(f):
            secs = time.time() - self.rendering["t0"]
            self.rendering = None
            self.rendered = str(f)
            self.message = _("Done in {time}: {name}").format(time=fmt_t(secs), name=Path(f).name)

        def fail(e):
            self.rendering = None
            self.message = (_("Stopped.") if isinstance(e, render.Cancelled)
                            else _("⚠ Render failed: {error}").format(error=e))
        self.run(lambda: render.render(style, song, pieces, lines, out, prog, cancel.is_set), done, fail)
        self.redraw_later()

    def cancel_render(self):
        if self.rendering:
            self.rendering["cancel"].set()
            self.rendering["text"] = _("Stopping…")
            self.redraw_later()

    def can_close(self) -> bool:
        if self.rendering:
            from tkinter import messagebox
            if not messagebox.askyesno("Honkai Studio", _("A music video is being made. Stop it and close?"),
                                       parent=self):
                return False
            self.rendering["cancel"].set()
        return True

    def ready_to_render(self) -> bool:
        return bool(self.song and self.pieces and all(p.video for p in self.pieces) and not self.study_prog)

    def not_ready_text(self) -> str:
        if not self.song:
            return _("Choose a song first.")
        if not self.state["videos"]:
            return _("Add videos first (Videos).")
        if self.study_prog:
            return _("Wait until every video is studied.")
        return _("Some beats have no piece: add more videos.")

    # ------------------------------------------------------------ events
    def escape(self, e=None):
        if self.tap:
            self.stop_tap()
        elif self.play:
            self.stop_play()
        else:
            self.cv.focus_set()

    def on_hide(self):
        if self.tap:
            self.stop_tap()
        self.stop_play()

    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key
        return None, None

    def on_click(self, e):
        fn, _key = self.hit(e)
        if not (self.lyric_text is not None and str(e.widget).startswith(str(self.lyric_text))):
            self.cv.focus_set()
        if fn:
            fn()

    def on_motion(self, e):
        fn, key = self.hit(e)
        cursor = "hand2" if fn and key else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, self.box_of(key))

    def on_wheel(self, e):
        step = -1 if e.delta > 0 else 1
        if self.page == "song":
            self.song_scroll = max(0, min(getattr(self, "max_scroll", 0), self.song_scroll + step * 3))
        elif self.page == "videos":
            self.vid_scroll = max(0, min(getattr(self, "max_vid_scroll", 0), self.vid_scroll + step))
        elif self.page == "lyrics" and self.song:
            if e.state & 0x4:                                   # Ctrl + wheel: zoom
                mid = self.lt0 + self.lspan / 2
                self.lspan = max(6.0, min(90.0, self.lspan * (1.25 if step > 0 else 0.8)))
                self.lt0 = mid - self.lspan / 2
            else:
                self.lt0 += step * self.lspan / 4
            self.lt0 = max(0.0, min(max(0.0, self.song.duration - self.lspan), self.lt0))
        elif self.page == "plan" and self.song:
            span = self.view_span()
            self.view_t0 = max(0.0, min(max(0.0, self.song.duration - span), self.view_t0 + step * span / 4))
        self.redraw_later()

    def on_show(self):
        self.load_songs()
        if self.page == "look":
            self.still_later(50)
        self.redraw_later()

    def show_page(self, page):
        if page == self.page:
            return
        self.slide(1 if PAGES.index(page) > PAGES.index(self.page) else -1)
        self.page = page
        if page == "look":
            self.still_later(30)
        self.redraw_later()

    # ------------------------------------------------------------ drawing
    def redraw_later(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(12, self.redraw)

    def redraw(self):
        self._job = None
        if self.defer_paint():
            return
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        p = Paint(self.base(W, H), self.k, self._base[0])
        self.layout(p, W / self.k, H / self.k)
        self.present(p, self._base[1])

    def pill_button(self, p, box, label, fn, key, on=False, size=9):
        p.pill(box, (255, 255, 255, 235) if on else (255, 255, 255, 26))
        p.text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, self.fit(label, size, "semi", box[2] - box[0] - 10),
               size, "semi", fill="#1c1838" if on else WHITE, anchor="center")
        if not on:
            self.hits.append((box, fn, key))

    def layout(self, p: Paint, w: float, h: float):
        draw_switch(self, p, "musicvideo")
        for i, (ic, name) in enumerate(STEPS):
            cy = 132 + i * 80
            pg = PAGES[i]
            active = pg == self.page
            self.hits.append(((0, cy - 34, SIDE_W, cy + 46), lambda pg=pg: self.show_page(pg), f"step:{pg}"))
            if active:
                p.outline((SIDE_W / 2 - 25, cy - 25, SIDE_W / 2 + 25, cy + 25), 25, GOLD + (255,), 2)
                p.rect((0, cy - 16, 3, cy + 16), GOLD + (255,))
            p.icon(SIDE_W / 2, cy, ic, 16, WHITE if active else FAINT)
            p.text(SIDE_W / 2, cy + 31, self.fit(_(name), 8, "", SIDE_W - 8), 8, fill=DIM if active else FAINT, anchor="n")
        x0 = 128
        title = Path(self.song.path).stem if self.song else mode_name("musicvideo")
        title = self.fit(title, 30, "semi", w - x0 - 60)
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        band_w, band_h, by = 600, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        parts = self.ribbon()
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, self.fit("    ✦    ".join(parts), 11, "semi", band_w - 60), 11,
               "semi", anchor="center")
        getattr(self, f"layout_{self.page}")(p, w, h)

    def ribbon(self) -> list[str]:
        if self.song_busy:
            return [self.song_busy]
        if not self.song:
            return [_("Choose a song")]
        out = [fmt_t(self.song.duration), f"{self.song.tempo:.0f} BPM"]
        n = len(self.state["videos"])
        out.append(ngettext("{n} video", "{n} videos", n).format(n=n) if n else _("no videos yet"))
        if self.pieces and all(p.video for p in self.pieces):
            out.append(ngettext("{n} cut", "{n} cuts", len(self.pieces)).format(n=len(self.pieces)))
        return out

    def right_panel(self, p, w, h, extra=()):
        side = self.side_box(w, h)
        self.notices(p, w, h, box=side, extra=list(extra))
        return side

    def main_box(self, w, h) -> tuple:
        return (120, 160, w - 36 - SIDE_COL - 20, h - 24)

    def next_button(self, p, w, h, page, label):
        self.big_button(p, w, h, label, lambda: self.show_page(page), True, "next")

    # -- Song
    def layout_song(self, p, w, h):
        px0, py0, px1, py1 = box = self.main_box(w, h)
        p.glass(box, 20, tint=PANEL_TINT)
        X, X1 = px0 + 24, px1 - 24
        y = py0 + 20
        folder = self.library_folder()
        p.text(X, y + 15, _("Music library"), 13, "semi", anchor="w")
        lw = p.tw(_("Music library"), 13, "semi") + 14
        bw1, bw2 = self.bw(p, _("Folder…")), self.bw(p, _("Other file…"))
        self.button(p, (X1 - bw2, y, X1, y + 30), _("Other file…"), self.pick_song_file, "otherfile")
        self.button(p, (X1 - bw2 - 8 - bw1, y, X1 - bw2 - 8, y + 30), _("Folder…"), self.pick_library, "libfolder")
        sx1 = X1 - bw2 - bw1 - 24
        self.entry("songsearch", (max(X + lw + 140, sx1 - 220), y, sx1, y + 30), self.song_search, self.set_song_search)
        y += 46
        files = [f for f in self.song_files if self.song_search.lower() in Path(f).stem.lower()]
        rows = max(1, int((py1 - 16 - y) // ROW))
        self.max_scroll = max(0, len(files) - rows)
        self.song_scroll = min(self.song_scroll, self.max_scroll)
        if not files:
            p.text(X, y + 6, _("No music in {folder}").format(folder=folder) if folder else _("Choose the folder of your music (Folder…)."), 10,
                   fill=FAINT, width=X1 - X, lines=2)
        cur = os.path.normcase(self.state.get("song", ""))
        for i, f in enumerate(files[self.song_scroll:self.song_scroll + rows]):
            b = (X - 8, y, X1, y + ROW - 4)
            on = os.path.normcase(f) == cur
            if on:
                p.pill(b, (255, 255, 255, 46))
            has = lyrics.lrc_path(f).exists()
            p.icon(X + 8, y + (ROW - 4) / 2, "note", 10, GOLD_HEX if on else FAINT)
            tag = _("lyrics") if has else ""
            tw = p.tw(tag, 8) + 12 if tag else 0
            p.text(X + 26, y + (ROW - 4) / 2, self.fit(Path(f).stem, 10, "semi" if on else "", X1 - X - 40 - tw), 10,
                   "semi" if on else "", fill=WHITE if on else DIM, anchor="w")
            if tag:
                p.text(X1 - 10, y + (ROW - 4) / 2, tag, 8, fill=FAINT, anchor="e")
            self.hits.append((b, lambda f=f: self.choose_song(f), f"song:{f}"))
            y += ROW
        if self.max_scroll:
            top, bot = py0 + 66, py1 - 16
            th = max(30, (bot - top) * rows / len(files))
            t = top + (bot - top - th) * self.song_scroll / self.max_scroll
            p.rect((px1 - 12, t, px1 - 8, t + th), (255, 255, 255, 70))
        # right: the chosen song
        side = self.side_box(w, h)
        sx0, sy0, sx1, sy1 = side
        p.glass(side, 16, tint=(10, 8, 30, 90))
        SX = sx0 + 22
        yy = sy0 + 14
        if self.song_busy:
            p.text(SX, yy, self.song_busy, 11, "semi")
        elif self.song:
            s = self.song
            p.text(SX, yy, self.fit(_("The song"), 12, "semi", sx1 - SX - 22), 12, "semi")
            p.rect((SX + 1, yy + 27, SX + 19, yy + 30), YELLOW + (255,))
            yy += 42
            for k, v in ((_("Length"), fmt_t(s.duration)), (_("Tempo"), f"{s.tempo:.0f} BPM"), (_("Beats"), f"{len(s.beats)}"),
                         (_("Lyrics"), self.lyric_label())):
                p.text(SX, yy, self.fit(k, 9, "", 74), 9, fill=FAINT)
                p.text(SX + 80, yy, self.fit(v, 10, "semi", sx1 - SX - 100), 10, "semi")
                yy += 24
            gh = min(110, sy1 - yy - 60)
            if gh > 30:
                self.energy_graph(p, (SX, yy + 8, sx1 - 22, yy + 8 + gh), 0, s.duration)
                p.text(SX, yy + 14 + gh, _("loudness: cuts come faster where it is high"), 8, fill=FAINT,
                       width=sx1 - SX - 22, lines=2)
            if self.message:
                p.text(SX, sy1 - 46, self.message, 9, fill="#ff9f9f" if self.message.startswith("⚠") else DIM,
                       width=sx1 - SX - 22, lines=2)
        else:
            p.text(SX, yy, _("Choose a song on the left."), 11, "semi", width=sx1 - SX - 22, lines=2)
            p.text(SX, yy + 44, _("Its beats, tempo and loud parts are found by themselves, and its lyrics are looked "
                                  "up online."), 9, fill=DIM, width=sx1 - SX - 22, lines=4)
        self.big_button(p, w, h, _("Next: Videos"), lambda: self.show_page("videos"), bool(self.song), "next")
        self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "folder", self.pick_library, "rb")

    def set_song_search(self, text, final):
        if text != self.song_search:
            self.song_search, self.song_scroll = text, 0
            self.redraw_later()

    def lyric_label(self) -> str:
        label = {"file": _("from the .lrc file"), "found": _("found online"), "plain": _("found online (no times)"),
                 "pasted": _("pasted, timed by you"), "none": _("none found"), "instrumental": _("instrumental"),
                 "busy": _("looking…"), "offline": _("lrclib.net unreachable")}.get(self.lyric_state, "—")
        if self.lines:
            label += " · " + ngettext("{n} line", "{n} lines", len(self.lines)).format(n=len(self.lines))
        return label

    def energy_graph(self, p, box, t0, t1, beats=False):
        """The song's loudness from t0 to t1 in box (a filled curve), the beats as ticks."""
        x0, y0, x1, y1 = box
        Wp, Hp = max(2, p.K(x1 - x0)), max(2, p.K(y1 - y0))
        key = ("eg", self.song.path, Wp, Hp, round(t0, 2), round(t1, 2), beats)
        im = self.thumbs.get(key)
        if im is None:
            im = Image.new("RGBA", (Wp, Hp), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            e = self.song.energy
            pts = [(0, Hp)]
            for x in range(Wp):
                t = t0 + (t1 - t0) * x / Wp
                pts.append((x, Hp - 2 - (Hp - 4) * self.song.energy_at(t)))
            pts.append((Wp, Hp))
            d.polygon(pts, fill=(255, 225, 74, 70))
            d.line(pts[1:-1], fill=(255, 225, 74, 200), width=max(1, round(self.k)))
            if beats:
                down = set(round(b, 3) for b in self.song.downbeats)
                for b in self.song.beats:
                    if t0 <= b <= t1:
                        x = (b - t0) / (t1 - t0) * Wp
                        strong = round(b, 3) in down
                        d.line([(x, 0 if strong else Hp * 0.55), (x, Hp)],
                               fill=(255, 255, 255, 110 if strong else 45), width=1)
            if len(self.thumbs) > 300:
                self.thumbs.clear()
            self.thumbs[key] = im
        p.composite(im, p.K(x0), p.K(y0))

    # -- Videos
    def layout_videos(self, p, w, h):
        px0, py0, px1, py1 = box = self.main_box(w, h)
        p.glass(box, 20, tint=PANEL_TINT)
        X, X1 = px0 + 24, px1 - 24
        y = py0 + 20
        p.text(X, y + 15, _("Videos"), 13, "semi", anchor="w")
        b1, b2 = self.bw(p, _("Add videos…"), icon=True), self.bw(p, _("Add a folder…"))
        self.button(p, (X1 - b1, y, X1, y + 30), _("Add videos…"), self.add_videos, "addv", main=True, icon="add")
        self.button(p, (X1 - b1 - 8 - b2, y, X1 - b1 - 8, y + 30), _("Add a folder…"), self.add_folder, "addf")
        vids = self.state["videos"]
        if vids:
            b3 = self.bw(p, _("Remove all"))
            bx = X1 - b1 - 8 - b2 - 8
            self.button(p, (bx - b3, y, bx, y + 30), _("Remove all"), self.remove_all_videos, "rmall")
        y += 48
        if not vids:
            p.text(X, y, _("Add the videos to cut from: recordings, compilations, trailers… Each one is studied once "
                           "(its scenes, how lively each moment is, black bars) and the best moments are put on the "
                           "beats."), 10, fill=DIM, width=X1 - X, lines=4)
        TH = 54
        fit = max(1, int((py1 - 12 - y + 10) // (TH + 10)))
        if len(vids) > fit:                                  # leave a row for the "above / more" hints
            fit = max(1, int((py1 - 12 - y - 8) // (TH + 10)))
        self.max_vid_scroll = max(0, len(vids) - fit)
        self.vid_scroll = min(self.vid_scroll, self.max_vid_scroll)
        first = self.vid_scroll
        if first:
            p.text(X1, y - 12, _("{n} above (wheel)").format(n=first), 9, fill=FAINT, anchor="e")
        for i, v in enumerate(vids):
            if i < first:
                continue
            if i >= first + fit:
                p.text(X, y, _("+ {n} more (wheel)").format(n=len(vids) - i), 9, fill=FAINT)
                break
            st = self.studies.get(v)
            col = VIDEO_COLORS[i % len(VIDEO_COLORS)]
            p.rect((X, y + 4, X + 4, y + TH - 4), col + (255,))
            tx = X + 14
            if st and st.scenes:
                im = self.thumb_img(st, len(st.scenes) // 3, p.K(TH * 16 / 9), p.K(TH))
                if im:
                    p.composite(im, p.K(tx), p.K(y))
            tx += TH * 16 / 9 + 14
            p.text(tx, y + 6, self.fit(Path(v).name, 10, "semi", X1 - tx - 50), 10, "semi")
            if st:
                usable = st.usable
                parts = [fmt_t(st.duration), ngettext("{n} scene", "{n} scenes", len(st.scenes)).format(n=len(st.scenes)),
                         _("{time} usable").format(time=fmt_t(usable)), f"{st.width}×{st.height}"]
                if st.crop != [0.0, 0.0, 1.0, 1.0]:
                    parts.append(_("black bars cut"))
                info = "  ·  ".join(parts)
                p.text(tx, y + 28, self.fit(info, 9, "", X1 - tx - 50), 9, fill=DIM)
            elif v in self.study_prog:
                f = self.study_prog[v]
                stext = _("Studying… {pct} %").format(pct=f"{f * 100:.0f}")
                p.text(tx, y + 28, stext, 9, fill=GOLD_HEX)
                bx0, bx1 = tx + p.tw(stext, 9) + 12, min(X1 - 50, tx + 360)
                p.pill((bx0, y + 33, bx1, y + 39), (255, 255, 255, 30))
                if f > 0.01:
                    p.pill((bx0, y + 33, bx0 + max(6, (bx1 - bx0) * f), y + 39), YELLOW + (255,))
            else:
                p.text(tx, y + 28, self.fit("⚠ " + self.study_err.get(v, _("not read")), 9, "", X1 - tx - 50), 9, fill="#ff9f9f")
            cb = (X1 - 30, y + TH / 2 - 14, X1 - 2, y + TH / 2 + 14)
            p.icon((cb[0] + cb[2]) / 2, (cb[1] + cb[3]) / 2, "close", 9, DIM)
            self.hits.append((cb, lambda v=v: self.remove_video(v), f"rmv:{v}"))
            y += TH + 10
        total = sum(s.usable for s in self.ready_studies())
        extra = []
        if self.song:
            fmts = dict(total=fmt_t(total), song=fmt_t(self.song.duration))
            extra.append(_("{total} of usable footage for a {song} song.  More footage gives more variety.").format(**fmts)
                         if total < self.song.duration * 2 else
                         _("{total} of usable footage for a {song} song.").format(**fmts))
        self.right_panel(p, w, h, extra)
        self.big_button(p, w, h, _("Next: Lyrics"), lambda: self.show_page("lyrics"), True, "next")
        self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "add", self.add_videos, "rb")

    def thumb_img(self, st: Study, i: int, Wp: int, Hp: int):
        """Scene i's picture filling Wp×Hp pixels (cropped), with round corners."""
        key = ("th", st.key, i, Wp, Hp)
        im = self.thumbs.get(key)
        if im is None:
            try:
                src = Image.open(st.thumb(i)).convert("RGB")
            except OSError:
                return None
            c = st.crop
            sw, sh = src.size
            src = src.crop((int(c[0] * sw), int(c[1] * sh), int(c[2] * sw), int(c[3] * sh)))
            sw, sh = src.size
            s = max(Wp / sw, Hp / sh)
            src = src.resize((max(1, round(sw * s)), max(1, round(sh * s))), Image.BILINEAR)
            l, t = (src.width - Wp) // 2, (src.height - Hp) // 2
            im = src.crop((l, t, l + Wp, t + Hp)).convert("RGBA")
            r = max(2, min(Wp, Hp) // 8)
            m = Image.new("L", (Wp * 2, Hp * 2), 0)
            ImageDraw.Draw(m).rounded_rectangle((0, 0, Wp * 2 - 1, Hp * 2 - 1), r * 2, fill=255)
            im.putalpha(m.resize((Wp, Hp), Image.LANCZOS))
            if len(self.thumbs) > 600:
                self.thumbs.clear()
            self.thumbs[key] = im
        return im

    # -- Lyrics
    def layout_lyrics(self, p, w, h):
        px0, py0, px1, py1 = box = self.main_box(w, h)
        p.glass(box, 20, tint=PANEL_TINT)
        X, X1 = px0 + 24, px1 - 24
        y = py0 + 20
        p.text(X, y + 15, _("Lyrics"), 13, "semi", anchor="w")
        tapping = self.tap is not None
        acts = [(_("Find online"), self.find_online, "find", False),
                (_("Guess times"), self.line_up, "lineup", False),
                (_("Stop") if tapping else _("Tap along"), self.stop_tap if tapping else self.start_tap, "tap",
                 tapping or self.lyric_state in ("none", "pasted", "")),
                (_("No lyrics") if self.lyric_state != "instrumental" else _("Has lyrics"), self.set_instrumental, "instr",
                 False)]
        ax = X1
        for label, fn, key, main in reversed(acts):
            bw = self.bw(p, label)
            self.button(p, (ax - bw, y, ax, y + 30), label, fn, key, main=main)
            ax -= bw + 8
        y += 46
        if not self.song:
            p.text(X, y, _("Choose a song first."), 10, fill=DIM)
            self.right_panel(p, w, h)
            return
        if tapping:
            self.layout_tap(p, (X, y, X1, py1 - 20))
        else:
            # timing nudge
            tl = _("Timing")
            p.text(X, y + 14, tl, 9, fill=FAINT, anchor="w")
            nx = X + max(60, p.tw(tl, 9) + 12)
            for label, dt in (("− 0.5 s", -0.5), ("− 0.1 s", -0.1), ("+ 0.1 s", 0.1), ("+ 0.5 s", 0.5)):
                bw = self.bw(p, label, 8)
                self.button(p, (nx, y, nx + bw, y + 28), label, lambda dt=dt: self.nudge(dt), f"n{dt}", size=8)
                nx += bw + 6
            p.text(nx + 10, y + 14, self.fit(_("earlier / later, every line"), 8, "", X1 - nx - 140), 8, fill=FAINT,
                   anchor="w")
            playing = self.play is not None
            pl = _("■  Stop") if playing else _("▶  Play")
            bw = self.bw(p, pl, 8)
            self.button(p, (X1 - bw, y, X1, y + 28), pl, self.stop_play if playing else
                        lambda: self.play_from(self.lines[self.sel_line].t - 2.0 if 0 <= self.sel_line < len(self.lines)
                                               else (self.lcursor if self.lcursor is not None else self.lt0)),
                        "play", main=playing, size=8)
            y += 40
            if self.lines and self.lyric_state != "instrumental":
                self.lyric_timeline(p, (X, y, X1, y + 118))
                y += 128
            else:
                self._strip = None
            if self.lyric_state == "instrumental":
                p.text(X, y + 6, _("Instrumental: the video has no lyrics. (“Has lyrics” to add some.)"), 10, fill=DIM,
                       width=X1 - X, lines=2)
            else:
                t = self.lyric_widget()
                self.widgets.append((t.frame, (X, y, X1, py1 - 20)))
        hint = {"none": _("Paste the lyrics in the box (one line per sung line), then Tap along: the song plays and you "
                          "press Space as each line starts. Lines with [mm:ss.xx] times are used as they are."),
                "pasted": _("Your times. Drag a line on the timeline (its middle moves it, its ends change when it starts "
                            "and stops), Play to hear it, edit a time in the box, or Tap along again."),
                "found": _("Found on lrclib.net and saved as a .lrc next to the song. Drag a line on the timeline to "
                           "change when it shows (middle: move, ends: start / stop), or edit the box: saved by itself."),
                "file": _("From the .lrc next to the song. Drag a line on the timeline to change when it shows (middle: "
                          "move, ends: start / stop). Play to hear it; while playing, Space starts the chosen line. "
                          "Wheel: scroll, Ctrl + wheel: zoom.")}.get(
            self.lyric_state, "")
        self.right_panel(p, w, h, [_("Lyrics: {state}").format(state=self.lyric_label()), hint])
        self.big_button(p, w, h, _("Next: Plan"), lambda: self.show_page("plan"), True, "next")
        self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "refresh", self.find_online, "rb")

    def layout_tap(self, p, box):
        """Tap along: the line to start next, big, with the ones around it."""
        X, y0, X1, y1 = box
        tp, lines = self.tap, self.tap_lines
        i = tp["i"]
        el = time.perf_counter() - tp["t0"] if tp.get("t0") else 0.0
        p.text(X, y0 + 4, self.fit((f"{fmt_t(el)} / {fmt_t(self.song.duration)}" if tp["ready"]
                                    else _("Getting the song ready…"))
                                   + "     ·     " + _("line {i} of {n}").format(i=min(i + 1, len(lines)), n=len(lines)),
                                   10, "", X1 - X), 10, fill=DIM)
        if tp["ready"] and self.song.duration:
            p.pill((X, y0 + 30, X1, y0 + 36), (255, 255, 255, 30))
            p.pill((X, y0 + 30, X + max(6, (X1 - X) * min(1, el / self.song.duration)), y0 + 36), YELLOW + (255,))
        cy = (y0 + y1) / 2
        for k, (size, weight, fill, dy) in {-2: (11, "", FAINT, -110), -1: (13, "", DIM, -64), 0: (24, "semi", WHITE, 0),
                                            1: (13, "", DIM, 70), 2: (11, "", FAINT, 112)}.items():
            j = i + k
            if 0 <= j < len(lines):
                txt = lines[j].text + (f"   {lines[j].t:.1f} s" if j < i else "")
                p.text((X + X1) / 2, cy + dy, self.fit(txt, size, weight, X1 - X - 40), size, weight, fill=fill,
                       anchor="center")
        if i >= len(lines):
            p.text((X + X1) / 2, cy, self.fit(_("Every line is timed."), 20, "semi", X1 - X), 20, "semi", fill=GOLD_HEX, anchor="center")
        p.text((X + X1) / 2, y1 - 20, self.fit(_("Space: this line starts now     ·     Esc: stop (the lines tapped so far are kept)"),
                                               9, "", X1 - X), 9, fill=FAINT, anchor="center")

    # -- Plan
    def view_span(self) -> float:
        return min(self.song.duration, 24.0) if self.song else 24.0

    def layout_plan(self, p, w, h):
        px0, py0, px1, py1 = box = self.main_box(w, h)
        p.glass(box, 20, tint=PANEL_TINT)
        X, X1 = px0 + 24, px1 - 24
        y = py0 + 20
        p.text(X, y + 15, _("Cuts"), 13, "semi", anchor="w")
        # pace pills + shuffle
        sw = self.bw(p, _("Shuffle"), icon=True)
        self.button(p, (X1 - sw, y, X1, y + 30), _("Shuffle"), lambda: self.replan(shuffle=True), "shuffle",
                    icon="refresh")
        px = X1 - sw - 16
        for name in reversed(list(PACES)):
            shown = _(PACE_NAMES.get(name, name))
            bw = p.tw(shown, 9, "semi") + 26
            self.pill_button(p, (px - bw, y, px, y + 30), shown, lambda n=name: self.set_pace(n), f"pace:{name}",
                             on=self.state.get("pace", "Normal") == name)
            px -= bw + 6
        p.text(px - 6, y + 15, _("Pace"), 9, fill=FAINT, anchor="e")
        y += 46
        if not self.song:
            p.text(X, y, _("Choose a song first."), 10, fill=DIM)
            return self.right_panel(p, w, h)
        if not self.pieces or not any(q.video for q in self.pieces):
            msg = (_("Studying the videos…") if self.study_prog else _("Add videos to cut from (Videos)."))
            p.text(X, y, msg, 10, fill=DIM)
            return self.right_panel(p, w, h)
        song = self.song
        # overview: the whole song, the close-up's window
        oh = 40
        ob = (X, y, X1, y + oh)
        self.energy_graph(p, ob, 0, song.duration)
        vids = self.state["videos"]
        for q in self.pieces:                                       # colour of each piece's video, under it
            if q.video in vids:
                c = VIDEO_COLORS[vids.index(q.video) % len(VIDEO_COLORS)]
                xa = X + (X1 - X) * q.t0 / song.duration
                xb = X + (X1 - X) * q.t1 / song.duration
                p.rect((xa, y + oh + 2, max(xa + 1, xb - 0.5), y + oh + 6), c + (220,))
        span = self.view_span()
        self.view_t0 = max(0.0, min(song.duration - span, self.view_t0))
        vx0 = X + (X1 - X) * self.view_t0 / song.duration
        vx1 = X + (X1 - X) * (self.view_t0 + span) / song.duration
        p.outline((vx0, y - 2, vx1, y + oh + 8), 6, (255, 255, 255, 200), 1)
        for line in self.lines:
            lx = X + (X1 - X) * line.t / song.duration
            p.rect((lx, y - 6, lx + 1, y - 2), (255, 255, 255, 120))
        self.hits.append(((X, y - 6, X1, y + oh + 8), self.overview_click, "overview"))
        y += oh + 22
        # close-up: pieces as pictures, beats as ticks
        ch = 96
        p.text(X, y - 4, _("{a} – {b}   (wheel: move along the song)").format(
            a=fmt_t(self.view_t0), b=fmt_t(self.view_t0 + span)), 8, fill=FAINT)
        y += 14
        cb = (X, y, X1, y + ch)
        tx = lambda t: X + (X1 - X) * (t - self.view_t0) / span
        for i, q in enumerate(self.pieces):
            if q.t1 < self.view_t0 or q.t0 > self.view_t0 + span:
                continue
            a, b = max(X, tx(q.t0)), min(X1, tx(q.t1))
            if b - a < 2:
                continue
            st = self.studies.get(q.video)
            if st and q.scene >= 0 and b - a > 6:
                im = self.thumb_img(st, q.scene, max(2, p.K(b - a - 2)), p.K(ch - 14))
                if im:
                    p.composite(im, p.K(a + 1), p.K(y))
            c = VIDEO_COLORS[vids.index(q.video) % len(VIDEO_COLORS)] if q.video in vids else (90, 90, 110)
            p.rect((a + 1, y + ch - 10, b - 1, y + ch - 6), c + (255,))
            if q.locked:
                p.text(a + 5, y + 4, "🔒", 8)
            if i == self.sel:
                p.outline((a, y - 2, b, y + ch - 12), 6, GOLD + (255,), 2)
            self.hits.append(((a, y, b, y + ch), lambda i=i: self.select_piece(i), f"pc:{i}"))
        self.energy_graph(p, (X, y + ch, X1, y + ch + 34), self.view_t0, self.view_t0 + span, beats=True)
        # lyrics in the close-up
        for line in self.lines:
            if line.end < self.view_t0 or line.t > self.view_t0 + span:
                continue
            a, b = max(X, tx(line.t)), min(X1, tx(line.end))
            if b - a > 20:
                p.text(a + 2, y + ch + 38, self.fit(line.text, 8, "", b - a - 4), 8, fill=DIM)
        y += ch + 62
        # the chosen piece
        if 0 <= self.sel < len(self.pieces) and y + 90 < py1:
            q = self.pieces[self.sel]
            st = self.studies.get(q.video)
            ph = min(150, py1 - y - 20)
            pw = ph * 16 / 9
            if st and q.scene >= 0:
                im = self.thumb_img(st, q.scene, p.K(pw), p.K(ph))
                if im:
                    p.composite(im, p.K(X), p.K(y))
            ix = X + pw + 20
            p.text(ix, y, self.fit(Path(q.video).name, 11, "semi", X1 - ix), 11, "semi")
            info = dict(start=f"{fmt_t(q.t0)}.{int(q.t0 * 10) % 10}", length=f"{q.length:.2f}",
                        src=f"{fmt_t(q.src)}.{int(q.src * 10) % 10}")
            p.text(ix, y + 24, self.fit(
                _("song {start} → {length} s   ·   from {src} in the video   ·   locked").format(**info) if q.locked
                else _("song {start} → {length} s   ·   from {src} in the video").format(**info), 9, "", X1 - ix),
                9, fill=DIM)
            ay = y + 56
            ax = ix
            for label, fn, key, main in ((_("Swap"), lambda: self.swap(self.sel), "swap", True),
                                         (_("Unlock") if q.locked else _("Lock"), lambda: self.lock(self.sel), "lock", False),
                                         (_("Watch here"), lambda: self.watch_here(q.t0), "watchhere", False)):
                bw = self.bw(p, label)
                self.button(p, (ax, ay, ax + bw, ay + 32), label, fn, f"pa:{key}", main=main)
                ax += bw + 8
        else:
            p.text(X, y, _("Click a piece to swap it for another, lock it (Shuffle keeps it), or watch that moment."),
                   9, fill=FAINT, width=X1 - X, lines=2)
        missing = sum(1 for q in self.pieces if not q.video)
        nums = dict(cuts=ngettext("{n} cut", "{n} cuts", len(self.pieces)).format(n=len(self.pieces)),
                    videos=ngettext("{n} video", "{n} videos", len(self.ready_studies())).format(n=len(self.ready_studies())),
                    missing=missing)
        self.right_panel(p, w, h, [_("{cuts} from {videos}, {missing} without a piece (add videos).").format(**nums)
                                   if missing else _("{cuts} from {videos}.").format(**nums),
                                   _("Lively scenes go to loud parts, calm ones to quiet parts. Pace: how often it cuts.")])
        self.big_button(p, w, h, _("Next: Look"), lambda: self.show_page("look"), True, "next")
        self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "watch",
                          lambda: self.watch_here(self.view_t0 + 2), "rb")

    def overview_click(self):
        if not self.song:
            return
        x = (self.cv.winfo_pointerx() - self.cv.winfo_rootx()) / self.k
        X, X1 = 144, self.main_box(self.cv.winfo_width() / self.k, 0)[2] - 24
        t = (x - X) / max(1, X1 - X) * self.song.duration
        self.view_t0 = max(0.0, t - self.view_span() / 2)
        self.redraw_later()

    def select_piece(self, i):
        self.sel = -1 if self.sel == i else i
        self.redraw_later()

    # -- Look
    def slider(self, p, x, y, w, label, path, lo, hi, step=0.01, fmt="{:.2f}", scale=1.0, value=None, apply=None):
        v = self.get(path, lo) if value is None else value
        v = min(hi, max(lo, v))
        p.text(x, y + 11, self.fit(label, 9, "", 118), 9, fill=DIM, anchor="w")
        tx0, tx1 = x + 124, x + w - 46
        p.pill((tx0, y + 8, tx1, y + 14), (255, 255, 255, 40))
        p.text(x + w, y + 11, fmt(v) if callable(fmt) else fmt.format(v * scale), 9, fill=WHITE, anchor="e")
        dflt = self.defaults
        for part in path.split("."):
            dflt = dflt.get(part, {}) if isinstance(dflt, dict) else None
        sl = Slider(path, (tx0, y, tx1, y + 22), v, lo, hi, apply=apply or (lambda val, path=path: self.put(path, val)),
                    step=step, reset=dflt if isinstance(dflt, (int, float)) else None)
        sl.draw(self, p)
        self.drags.append(((tx0 - 8, y, tx1 + 8, y + 22), sl))

    def toggle(self, p, x, y, label, path):
        on = bool(self.get(path, True))
        b = (x, y, x + p.tw(label, 9, "semi") + 26, y + 26)
        self.pill_button(p, b, label, lambda: self.put(path, not on), f"tg:{path}", on=False)
        if on:
            p.pill(b, YELLOW + (255,))
            p.text((b[0] + b[2]) / 2, y + 13, label, 9, "semi", fill=YELLOW_INK, anchor="center")
            self.hits.append((b, lambda: self.put(path, not on), f"tg:{path}"))
        return b[2] + 8

    def swatches(self, p, x, y, path):
        cur = (self.get(path, "") or "").lower()
        cols = PALETTE + ([cur] if cur and cur not in [c.lower() for c in PALETTE] else [])
        for c in cols:
            on = c.lower() == cur
            rgb = tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
            p.circle(x + 11, y + 11, 22 if on else 18, rgb + (255,))
            if on:
                p.outline((x - 2, y - 2, x + 24, y + 24), 13, (255, 255, 255, 255), 2)
            self.hits.append(((x - 2, y - 2, x + 24, y + 24), lambda c=c: self.put(path, c), f"sw:{path}:{c}"))
            x += 28
        # any other colour (the system colour picker)
        p.outline((x, y, x + 22, y + 22), 11, (255, 255, 255, 150), 1)
        p.text(x + 11, y + 11, "+", 11, "semi", anchor="center")
        self.hits.append(((x - 2, y - 2, x + 24, y + 24), lambda: self.pick_color(path), f"sw:{path}:+"))
        return x + 28

    def pick_color(self, path):
        got = colorchooser.askcolor(color=self.get(path, "#ffffff") or "#ffffff", parent=self, title=_("Colour"))
        if got and got[1]:
            self.put(path, got[1].lower())

    def put_many(self, values: dict):
        """Several look settings at once ("a.b": value), one save and one new preview."""
        for path, value in values.items():
            parts = path.split(".")
            cur = self.state["look"]
            for part in parts[:-1]:
                cur = cur.setdefault(part, {})
            cur[parts[-1]] = value
        self.save()
        self.look_changed()

    def pills(self, p, x, y, x1, label, path, options, size=8, cur=None):
        """A row of choices for one setting: label, then (text, value) pills."""
        cur = self.get(path, options[0][1]) if cur is None else cur
        if label:
            p.text(x, y + 13, self.fit(label, 8, "", 52), 8, fill=FAINT, anchor="w")
            x += 56
        for text, val in options:
            b = (x, y, x + p.tw(text, size, "semi") + 16, y + 26)
            if b[2] > x1:
                break
            self.pill_button(p, b, text, lambda v=val: self.put(path, v), f"pl:{path}:{val}", on=cur == val, size=size)
            x = b[2] + 4
        return x

    def layout_look(self, p, w, h):
        px0, py0, px1, py1 = box = self.main_box(w, h)
        p.glass(box, 20, tint=PANEL_TINT)
        X, X1 = px0 + 24, px1 - 24
        y = py0 + 20
        if not self.song:
            p.text(X, y, _("Choose a song first."), 10, fill=DIM)
            return self.right_panel(p, w, h)
        # the still
        pw = X1 - X
        ph = pw * 9 / 16
        room = py1 - y - 190
        if ph > room:
            ph = max(120, room)
            pw = ph * 16 / 9
        ix = X + (X1 - X - pw) / 2
        if self.still_img is not None:
            im = self.still_img.resize((p.K(pw), p.K(ph)), Image.BILINEAR).convert("RGBA")
            p.composite(im, p.K(ix), p.K(y))
            if self._overlay is not None:                   # drag the visualizer or the lyrics to place them
                self.drags.append(((ix, y, ix + pw, y + ph), PlaceDrag(self, (ix, y, pw, ph), self._overlay)))
        else:
            p.rect((ix, y, ix + pw, y + ph), (0, 0, 0, 90))
            p.text(ix + pw / 2, y + ph / 2, _("Drawing the preview…"), 10, fill=DIM, anchor="center")
        y += ph + 10
        # preview time
        t = self.preview_t()
        p.text(X, y + 11, self.fit(_("Preview at"), 9, "", 98), 9, fill=DIM, anchor="w")
        tx0, tx1 = X + 104, X1 - 54
        self.energy_graph(p, (tx0, y, tx1, y + 22), 0, self.song.duration)
        p.text(X1, y + 11, fmt_t(t), 9, anchor="e")
        sl = Slider("pt", (tx0, y, tx1, y + 22), t, 0, max(0.1, self.song.duration - 0.1), apply=self.set_preview_t,
                    step=0.1)
        sl.draw(self, p)
        self.drags.append(((tx0 - 8, y, tx1 + 8, y + 22), sl))
        y += 34
        # beat + frame, under the picture
        cw = (X1 - X - 30) / 2
        c2 = X + cw + 30
        p.text(X, y, self.fit(_("BEAT"), 9, "semi", cw), 9, "semi", fill=GOLD_HEX)
        p.text(c2, y, self.fit(_("FRAME"), 9, "semi", cw), 9, "semi", fill=GOLD_HEX)
        y += 20
        self.slider(p, X, y + 2, cw, _("Flash"), "beat.flash", 0, 0.5, 0.01)
        nx = self.toggle(p, c2, y, _("Cinema bars"), "cinema.on")
        p.text(nx + 2, y + 13, self.fit(_("black bands; the lyrics sit in the bottom one"), 8, "", X1 - nx - 2), 8,
               fill=FAINT, anchor="w")
        y += 32
        self.slider(p, X, y, cw, _("Punch"), "beat.punch", 0, 0.06, 0.001, "{:.0f}", 1000)
        p.text(c2, y + 11, self.fit(_("Drag the visualizer or the lyrics on the picture to place them."), 8, "",
                                    X1 - c2), 8, fill=FAINT, anchor="w")
        # right: tabs
        side = self.side_box(w, h)
        sx0, sy0, sx1, sy1 = side
        p.glass(side, 16, tint=(10, 8, 30, 90))
        SX, SX1 = sx0 + 18, sx1 - 18
        yy = sy0 + 14
        tabs = [(_("Visualizer"), "visualizer"), (_("Logo"), "logo"), (_("Lyrics"), "lyrics"), (_("Video"), "video")]
        tw = (SX1 - SX - 3 * 4) / 4
        for i, (label, key) in enumerate(tabs):
            b = (SX + i * (tw + 4), yy, SX + i * (tw + 4) + tw, yy + 28)
            self.pill_button(p, b, label, lambda k=key: self.set_look_tab(k), f"lt:{key}", on=self.look_tab == key,
                             size=8)
        yy += 42
        getattr(self, f"look_{self.look_tab}")(p, SX, SX1, yy, sy1)
        self.big_button(p, w, h, _("Next: Render"), lambda: self.show_page("render"), True, "next")
        self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "watch", lambda: self.watch_here(self.preview_t()), "rb")

    def set_look_tab(self, key):
        self.look_tab = key
        self.redraw_later()

    def section(self, p, x, y, text):
        p.text(x, y, self.fit(text, 9, "semi", 300), 9, "semi", fill=GOLD_HEX)
        return y + 18

    def look_visualizer(self, p, SX, SX1, yy, ybot):
        nx = self.toggle(p, SX, yy, _("Show"), "visualizer.on")
        self.toggle(p, nx, yy, _("Ring"), "visualizer.ring")
        yy += 34
        place = self.get("visualizer.place", "free")
        place = "free" if place not in ("bottom-left", "bottom-right") else place
        self.pills(p, SX, yy, SX1, _("Place"), "visualizer.place",
                   [(_("Free (drag)"), "free"), (_("Bottom left"), "bottom-left"), (_("Bottom right"), "bottom-right")],
                   cur=place)
        yy += 32
        self.pills(p, SX, yy, SX1, _("Shape"), "visualizer.shape",
                   [(_("Bars"), "bars"), (_("Blocks"), "blocks"), (_("Dots"), "dots"), (_("Wave"), "wave")])
        yy += 32
        mode = self.get("visualizer.colors", "one")
        self.pills(p, SX, yy, SX1, _("Colours"), "visualizer.colors",
                   [(_("One"), "one"), (_("Gradient"), "gradient"), (_("By level"), "level"), (_("Rainbow"), "rainbow")])
        yy += 34
        if mode != "rainbow":
            two = mode in ("gradient", "level")
            if two:
                p.text(SX, yy + 11, "1", 8, fill=FAINT, anchor="w")
            self.swatches(p, SX + (14 if two else 0), yy, "visualizer.color")
            yy += 28
            if two:
                p.text(SX, yy + 11, "2", 8, fill=FAINT, anchor="w")
                self.swatches(p, SX + 14, yy, "visualizer.color2")
                yy += 28
            yy += 4
        else:
            p.text(SX, yy + 6, self.fit(_("Every colour around the circle, turning slowly."), 8, "", SX1 - SX), 8, fill=FAINT)
            yy += 26
        for label, path, lo, hi, st, fmt, sc in ((_("Size"), "visualizer.radius", 0.06, 0.3, 0.002, "{:.0f}", 100),
                                                 (_("Bar length"), "visualizer.bar_len", 0.03, 0.25, 0.002, "{:.0f}", 100),
                                                 (_("Bars"), "visualizer.bars", 24, 180, 4, "{:.0f}", 1),
                                                 *(((_("Across"), "visualizer.x", 0.05, 0.95, 0.005, "{:.0f} %", 100),
                                                    (_("Height"), "visualizer.y", 0.08, 0.92, 0.005, "{:.0f} %", 100))
                                                   if place == "free" else ()),
                                                 (_("Glow"), "visualizer.glow", 0, 1, 0.01, "{:.2f}", 1),
                                                 (_("Pulse"), "visualizer.pulse", 0, 0.2, 0.002, "{:.0f}", 100),
                                                 (_("Shade"), "visualizer.backing", 0, 0.9, 0.01, "{:.2f}", 1)):
            if yy + 24 > ybot - 8:
                break
            self.slider(p, SX, yy, SX1 - SX, label, path, lo, hi, st, fmt, sc)
            yy += 27

    def look_logo(self, p, SX, SX1, yy, ybot):
        logo = self.get("logo.path", "")
        p.text(SX, yy + 6, self.fit(Path(logo).name if logo else _("No logo: a plain disc in the circle"), 9, "",
                                    SX1 - SX), 9, fill=DIM)
        yy += 24
        bw = self.bw(p, _("Choose…"), 8)
        self.button(p, (SX, yy, SX + bw, yy + 26), _("Choose…"), self.choose_logo, "logo", size=8)
        bx = SX + bw + 6
        if logo:
            cw2 = self.bw(p, _("None"), 8)
            self.button(p, (bx, yy, bx + cw2, yy + 26), _("None"), lambda: self.put("logo.path", ""), "nologo", size=8)
        yy += 36
        self.pills(p, SX, yy, SX1, _("Spin"), "logo.spin", [(_("off"), 0), ("2/min", 2), ("6/min", 6), ("20/min", 20)])
        yy += 34
        self.slider(p, SX, yy, SX1 - SX, _("Size"), "logo.size", 0.5, 1.2, 0.01, "{:.0f} %", 100)
        yy += 27
        self.slider(p, SX, yy, SX1 - SX, _("Beat bump"), "logo.pulse", 0, 0.4, 0.005, "{:.0f} %", 100)
        yy += 27
        self.slider(p, SX, yy, SX1 - SX, _("Bar kick"), "logo.kick", 0, 0.3, 0.005, "{:.0f} %", 100)
        yy += 36
        yy = self.section(p, SX, yy, _("SHOWN (with the visualizer)"))
        dur = self.song.duration if self.song else 1.0
        start = float(self.get("visualizer.start", 0) or 0)
        end = float(self.get("visualizer.end", 0) or 0)
        end = dur if end <= 0 or end > dur else end
        here = self.preview_t()

        def set_start(v):
            self.put("visualizer.start", round(min(v, end - 0.5) if end > 0.5 else v, 2))

        def set_end(v):
            self.put("visualizer.end", 0 if v >= dur - 0.25 else round(max(v, start + 0.5), 2))
        for label, val, fn, key in ((_("From"), start, set_start, "from"), (_("Until"), end, set_end, "until")):
            hb = self.bw(p, _("Here"), 8)
            self.slider(p, SX, yy, SX1 - SX - hb - 8, label, f"visualizer.{key}", 0, dur, 0.1,
                        lambda v, key=key: ("end" if key == "until" and v >= dur - 0.25 else fmt_t(v)),
                        value=val, apply=fn)
            self.button(p, (SX1 - hb, yy - 2, SX1, yy + 24), _("Here"), lambda fn=fn: fn(here), f"here{key}", size=8)
            yy += 30
        self.slider(p, SX, yy, SX1 - SX, _("Fade"), "visualizer.fade", 0, 3, 0.1, "{:.1f} s")
        yy += 30
        p.text(SX, yy, _("“Here” = the preview’s time ({time}). Drag Preview at under the picture to pick it.").format(time=fmt_t(here)),
               8, fill=FAINT, width=SX1 - SX, lines=3)

    def look_lyrics(self, p, SX, SX1, yy, ybot):
        nx = self.toggle(p, SX, yy, _("Show"), "lyrics.on")
        for label, key in ((_("Text"), "text"), (_("Motion"), "motion")):
            b = (nx, yy, nx + p.tw(label, 8, "semi") + 18, yy + 26)
            self.pill_button(p, b, label, lambda k=key: self.set_lyrics_view(k), f"lv:{key}",
                             on=self.lyrics_view == key, size=8)
            nx = b[2] + 4
        yy += 36
        if self.lyrics_view == "motion":
            return self.look_lyric_motion(p, SX, SX1, yy, ybot)
        p.text(SX, yy, _("Text"), 8, fill=FAINT)
        yy += 16
        self.swatches(p, SX, yy, "lyrics.color")
        yy += 32
        p.text(SX, yy, _("Sung words"), 8, fill=FAINT)
        yy += 16
        self.swatches(p, SX, yy, "lyrics.active")
        yy += 34
        self.slider(p, SX, yy, SX1 - SX, _("Size"), "lyrics.size", 0.025, 0.09, 0.001, "{:.0f}", 1000)
        yy += 30
        free = self.get("lyrics.place", "auto") == "free"
        self.pills(p, SX, yy, SX1, _("Place"), "lyrics.place", [(_("Auto"), "auto"), (_("Free (drag)"), "free")])
        yy += 32
        if free:
            self.slider(p, SX, yy, SX1 - SX, _("Across"), "lyrics.x", 0.05, 0.95, 0.005, "{:.0f} %", 100)
            yy += 27
        if free or not self.get("cinema.on", False):
            self.slider(p, SX, yy, SX1 - SX, _("Height"), "lyrics.y", 0.04 if free else 0.5, 0.96, 0.005, "{:.0f} %",
                        100)
            yy += 27
        elif not free:
            p.text(SX, yy + 4, self.fit(_("Auto: in the bottom cinema bar, beside the visualizer."), 8, "", SX1 - SX), 8, fill=FAINT)
            yy += 22
        yy += 8
        yy = self.section(p, SX, yy, _("WHEN"))
        self.slider(p, SX, yy, SX1 - SX, _("Shown before"), "lyrics.lead", 0, 1.5, 0.05, "{:.2f} s")
        yy += 27
        self.slider(p, SX, yy, SX1 - SX, _("Kept after"), "lyrics.stay", 0, 2, 0.05, "{:.2f} s")
        yy += 27
        self.slider(p, SX, yy, SX1 - SX, _("Fade"), "lyrics.fade", 0.02, 0.6, 0.01, "{:.2f} s")
        yy += 32
        bw = self.bw(p, _("Line times…"), 8)
        self.button(p, (SX, yy, SX + bw, yy + 26), _("Line times…"), lambda: self.show_page("lyrics"), "toly", size=8)
        p.text(SX + bw + 8, yy + 13, self.fit(_("each line: on the Lyrics page"), 8, "", SX1 - SX - bw - 8), 8,
               fill=FAINT, anchor="w")

    def set_lyrics_view(self, key):
        self.lyrics_view = key
        self.redraw_later()

    def set_lyric_style(self, name):
        preset = self.defaults.get("lyric_styles", {}).get(name, {})
        self.put_many({f"lyrics.{k}": v for k, v in {"style": name, **preset}.items()})

    def look_lyric_motion(self, p, SX, SX1, yy, ybot):
        """The lyrics' animation: a ready-made style (styles.json lyric_styles), then its values."""
        yy = self.section(p, SX, yy, _("STYLE"))
        names = [(_("Plain"), "classic")] + [(n.title(), n) for n in self.defaults.get("lyric_styles", {})]
        cur = self.get("lyrics.style", "classic")
        x = SX
        for text, val in names:
            b = (x, yy, x + p.tw(text, 8, "semi") + 16, yy + 26)
            if b[2] > SX1:
                yy += 30
                x = SX
                b = (x, yy, x + p.tw(text, 8, "semi") + 16, yy + 26)
            self.pill_button(p, b, text, lambda v=val: self.set_lyric_style(v), f"ls:{val}", on=cur == val, size=8)
            x = b[2] + 4
        yy += 36
        if cur == "classic":
            p.text(SX, yy, _("Plain: the lines fade in and out and the sung words change colour, with no motion. "
                     "The other styles move with the music."), 8, fill=FAINT, width=SX1 - SX, lines=4)
            return
        if not render.has_libass():
            p.text(SX, yy, _("⚠ This ffmpeg can't draw subtitles (no libass): the lyrics are drawn plainly. An ffmpeg "
                     "“full” build (gyan.dev) has it."), 8, fill=GOLD_HEX, width=SX1 - SX, lines=4)
            yy += 52
        self.pills(p, SX, yy, SX1, _("Enter"), "lyrics.enter",
                   [(_("Fade"), "fade"), (_("Rise"), "rise"), (_("Zoom"), "zoom"), (_("Sung"), "sung")])
        yy += 34
        for label, path, lo, hi, st, fmt, sc in ((_("Word pop"), "lyrics.pop", 0, 0.4, 0.01, "{:.0f} %", 100),
                                                 (_("Beat bump"), "lyrics.bump", 0, 0.15, 0.005, "{:.0f} %", 100),
                                                 (_("Glow"), "lyrics.glow", 0, 1, 0.01, "{:.2f}", 1),
                                                 (_("Shake"), "lyrics.shake", 0, 5, 0.1, "{:.1f}°", 1)):
            self.slider(p, SX, yy, SX1 - SX, label, path, lo, hi, st, fmt, sc)
            yy += 27
        yy += 6
        p.text(SX, yy, _("Enter: how a line comes in (Rise and Zoom: word after word; Sung: each word when it is "
                 "sung). Word pop: a word grows as it is sung. Beat bump: on every beat, more in loud parts. Glow: "
                 "behind the sung words, in their colour. Shake: on each bar's first beat, loud parts only."),
               8, fill=FAINT, width=SX1 - SX, lines=max(1, int((ybot - 10 - yy) // 13)))

    def look_video(self, p, SX, SX1, yy, ybot):
        H = int(self.get("video.height", 1080))
        x = SX + 56
        p.text(SX, yy + 13, self.fit(_("Size"), 8, "", 52), 8, fill=FAINT, anchor="w")
        for label, (vw, vh) in (("1080p", (1920, 1080)), ("1440p", (2560, 1440)), ("4K", (3840, 2160))):
            b2 = (x, yy, x + p.tw(label, 8, "semi") + 18, yy + 26)
            self.pill_button(p, b2, label, lambda vw=vw, vh=vh: (self.put("video.width", vw),
                                                                 self.put("video.height", vh)),
                             f"res{vh}", on=H == vh, size=8)
            x = b2[2] + 4
        yy += 34
        self.pills(p, SX, yy, SX1, _("Frames"), "video.fps", [(_("30 fps"), 30), (_("60 fps"), 60)])
        yy += 34
        self.slider(p, SX, yy, SX1 - SX, _("Quality"), "video.quality", 14, 32, 1, "{:.0f}")
        yy += 26
        p.text(SX, yy, _("Quality: lower = better and bigger files."), 8, fill=FAINT, width=SX1 - SX, lines=2)

    # -- Render
    def layout_render(self, p, w, h):
        px0, py0, px1, py1 = box = self.main_box(w, h)
        p.glass(box, 20, tint=PANEL_TINT)
        X, X1 = px0 + 24, px1 - 24
        y = py0 + 20
        p.text(X, y, _("Render"), 13, "semi")
        y += 40
        if not self.song:
            p.text(X, y, _("Choose a song first."), 10, fill=DIM)
            return self.right_panel(p, w, h)
        st = self.style()
        vs = st.get("video", {})
        pace = self.state.get("pace", "Normal")
        rows = [(_("Song"), Path(self.song.path).name),
                (_("Videos"), ", ".join(Path(s.path).name for s in self.ready_studies()) or _("none")),
                (_("Cuts"), _("{n}  ·  pace {pace}").format(n=len(self.pieces), pace=_(PACE_NAMES.get(pace, pace)))),
                (_("Lyrics"), self.lyric_label()),
                (_("Logo"), Path(st.get("logo", {}).get("path") or "").name or _("none")),
                (_("Picture"), _("{w}×{h}, {fps} fps").format(w=vs.get("width"), h=vs.get("height"), fps=vs.get("fps")))]
        for k, v in rows:
            p.text(X, y, self.fit(k, 9, "", 84), 9, fill=FAINT)
            p.text(X + 90, y, self.fit(v, 10, "semi", X1 - X - 90), 10, "semi")
            y += 26
        y += 10
        p.text(X, y + 15, self.fit(_("Name"), 9, "", 84), 9, fill=FAINT, anchor="w")
        self.entry("outname", (X + 90, y, X1, y + 30), self.out_name(), self.set_out_name)
        y += 38
        p.text(X + 90, y, self.fit(str(self.out_path()), 8, "", X1 - X - 90), 8, fill=FAINT)
        y += 30
        r = self.rendering
        if r:
            f = r["progress"]
            p.pill((X, y, X1, y + 12), (255, 255, 255, 30))
            if f > 0.005:
                p.pill((X, y, X + max(12, (X1 - X) * f), y + 12), YELLOW + (255,))
            el = time.time() - r["t0"]
            left = el / f - el if f > 0.02 else None
            line = _("{pct} %").format(pct=f"{f * 100:.0f}") + "   ·   " + r["text"]
            if left:
                line += "   ·   " + _("about {time} left").format(time=fmt_t(left))
            p.text(X, y + 22, self.fit(line, 9, "", X1 - X), 9, fill=DIM)
        elif self.rendered and Path(self.rendered).exists():
            p.text(X, y, self.fit(_("Finished: {name}").format(name=Path(self.rendered).name), 11, "semi", X1 - X), 11, "semi", fill=GOLD_HEX)
            ax = X
            for label, fn, key in ((_("Watch"), lambda: os.startfile(self.rendered), "watchout"),
                                   (_("Open folder"), lambda: os.startfile(str(Path(self.rendered).parent)), "openout")):
                bw = self.bw(p, label)
                self.button(p, (ax, y + 28, ax + bw, y + 60), label, fn, key, main=key == "watchout")
                ax += bw + 8
        self.right_panel(p, w, h, ["" if self.ready_to_render() else self.not_ready_text(),
                                   _("Each cut lands on its beat's frame; the GPU encodes when there is one.")])
        if r:
            self.big_button(p, w, h, _("Stop"), self.cancel_render, True, "stop")
        else:
            self.big_button(p, w, h, _("Make the video"), self.start_render, self.ready_to_render(), "make")
        self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "watch",
                          lambda: self.watch_here(self.preview_t(), 20.0), "rb")


class LineDrag:
    """The Lyrics timeline (self.drags): a line's block dragged by its middle (moved) or an end (its start or
    stop); a click chooses a line, or on empty space sets where Play starts. A dashed box follows the mouse
    (no repaint); the change is applied on release."""
    reset = None
    EDGE = 7

    def __init__(self, page, box, t0, span, blocks):
        self.page, self.box, self.t0, self.span, self.blocks = page, box, t0, span, blocks
        self.got = None

    def t_at(self, x):
        x0, _, x1, _ = self.box
        return self.t0 + (x - x0) / max(1, x1 - x0) * self.span

    def x_at(self, t):
        x0, _, x1, _ = self.box
        return x0 + (t - self.t0) / self.span * (x1 - x0)

    def press_xy(self, page, x, y):
        self.got = None
        for i, (bx0, by0, bx1, by1) in reversed(self.blocks):
            if by0 <= y <= by1 and bx0 - 4 <= x <= bx1 + 4:
                wide = bx1 - bx0 > 3 * self.EDGE
                mode = ("start" if wide and x - bx0 < self.EDGE else "end" if wide and bx1 - x < self.EDGE else
                        "start" if not wide and x < bx0 else "end" if not wide and x > bx1 else "move")
                l = page.lines[i]
                self.got = {"i": i, "mode": mode, "x": x, "y": (by0, by1), "t": l.t, "end": l.end, "moved": False}
                return
        self.got = {"i": -1, "x": x, "moved": False}

    def span_now(self, x):
        g = self.got
        d = round((self.t_at(x) - self.t_at(g["x"])) / 0.05) * 0.05
        a, b = g["t"], g["end"]
        if g["mode"] == "move":
            a, b = a + d, b + d
        elif g["mode"] == "start":
            a = min(b - 0.2, a + d)
        else:
            b = max(a + 0.2, b + d)
        return a, b

    def drag_xy(self, page, x, y):
        g = self.got
        if not g or g["i"] < 0:
            return
        if abs(x - g["x"]) >= 3:
            g["moved"] = True
        if not g["moved"]:
            return
        a, b = self.span_now(x)
        k = page.k
        y0, y1 = g["y"]
        page.cv.delete("linedrag")
        page.cv.create_rectangle(self.x_at(a) * k, y0 * k, self.x_at(b) * k, y1 * k, outline="#ffd84a",
                                 width=max(2, round(2 * k)), dash=(6, 4), tags=("t", "linedrag"))
        page.cv.create_text(self.x_at(a) * k, (y0 - 2) * k, text=f"{fmt_t(a)} → {fmt_t(b)}", anchor="sw",
                            fill="#ffd84a", font=("Segoe UI Semibold", 8), tags=("t", "linedrag"))

    def drag(self, page, x):                        # (Slider interface, unused)
        pass

    def release(self, page):
        page.cv.delete("linedrag")
        g, self.got = self.got, None
        if not g:
            return
        if g["i"] < 0:
            page.lcursor = max(0.0, self.t_at(g["x"]))
            page.sel_line = -1
            page.select_line(-1)
            if page.play:
                page.play_from(page.lcursor)
            return
        if not g["moved"]:
            page.select_line(g["i"])
            return
        x = page.cv.winfo_pointerx() - page.cv.winfo_rootx()
        a, b = self.span_now(x / page.k)
        page.sel_line = g["i"]
        page.retime_line(g["i"], a, b, g["mode"])


class OverviewDrag:
    """The whole-song bar over the Lyrics timeline: press or drag to move the close-up there."""
    reset = None

    def __init__(self, page, box):
        self.page, self.box = page, box

    def add(self):
        self.page.drags.append((self.box, self))
        return self

    def press_xy(self, page, x, y):
        self.drag_xy(page, x, y)

    def drag_xy(self, page, x, y):
        x0, _, x1, _ = self.box
        t = (x - x0) / max(1, x1 - x0) * page.song.duration
        page.lt0 = max(0.0, min(max(0.0, page.song.duration - page.lspan), t - page.lspan / 2))
        if not getattr(page, "_sd_job", None):
            def run():
                page._sd_job = None
                page.redraw()
            page._sd_job = page.after(1, run)

    def drag(self, page, x):
        pass

    def release(self, page):
        pass


class PlaceDrag:
    """The Look preview (self.drags): press on the visualizer or the lyrics and drag them somewhere else. A
    dashed outline follows the mouse (no repaint); on release the place is saved as "free" (x, y fractions of the
    picture). Near the middle it snaps to it. A click without a drag opens that thing's tab."""
    reset = None
    SNAP = 6

    def __init__(self, page, pic, ov):
        self.page, self.pic, self.ov = page, pic, ov
        ix, iy, pw, ph = pic
        self.s = pw / ov.W
        self.what = None
        self.targets = []
        if ov.vis_on:
            self.targets.append(("visualizer", "circle", ix + ov.cx * self.s, iy + ov.cy * self.s, ov.outer * self.s))
        if ov.ly_on and ov.lines:
            if ov.ly_box:
                x, y, w, h = ov.ly_box
            else:                                           # no line at this moment: where one would go
                w, h = ov.ly_maxw * 0.5, ov.ly_size * 1.4
                x, y = (ov.ly_x0 + ov.ly_x1) / 2 - w / 2, ov.ly_y - h / 2
            self.targets.append(("lyrics", "box", ix + (x + w / 2) * self.s, iy + (y + h / 2) * self.s,
                                 (w * self.s / 2, h * self.s / 2)))

    def press_xy(self, page, x, y):
        self.what = None
        for name, kind, cx, cy, r in reversed(self.targets):     # the lyrics win where both are
            hit = (math.hypot(x - cx, y - cy) <= r) if kind == "circle" else (
                abs(x - cx) <= r[0] + 6 and abs(y - cy) <= r[1] + 6)
            if hit:
                self.what = {"name": name, "kind": kind, "c": (cx, cy), "r": r, "p0": (x, y), "moved": False,
                             "at": (cx, cy)}
                return

    def drag_xy(self, page, x, y):
        w = self.what
        if not w:
            return
        if abs(x - w["p0"][0]) + abs(y - w["p0"][1]) >= 3:
            w["moved"] = True
        if not w["moved"]:
            return
        ix, iy, pw, ph = self.pic
        cx = w["c"][0] + x - w["p0"][0]
        cy = w["c"][1] + y - w["p0"][1]
        snap = abs(cx - (ix + pw / 2)) < self.SNAP
        if snap:
            cx = ix + pw / 2
        cx, cy = min(ix + pw, max(ix, cx)), min(iy + ph, max(iy, cy))
        w["at"] = (cx, cy)
        k = page.k
        cv = page.cv
        cv.delete("placedrag")
        if w["kind"] == "circle":
            r = w["r"]
            cv.create_oval((cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k, outline="#ffd84a",
                           width=max(2, round(2 * k)), dash=(6, 4), tags=("t", "placedrag"))
        else:
            rx, ry = w["r"]
            cv.create_rectangle((cx - rx) * k, (cy - ry) * k, (cx + rx) * k, (cy + ry) * k, outline="#ffd84a",
                                width=max(2, round(2 * k)), dash=(6, 4), tags=("t", "placedrag"))
        if snap:
            cv.create_line((ix + pw / 2) * k, iy * k, (ix + pw / 2) * k, (iy + ph) * k, fill="#ffd84a",
                           dash=(2, 4), tags=("t", "placedrag"))

    def drag(self, page, x):                        # (Slider interface, unused)
        pass

    def release(self, page):
        page.cv.delete("placedrag")
        w, self.what = self.what, None
        if not w:
            return
        if not w["moved"]:
            page.set_look_tab(w["name"])
            return
        ix, iy, pw, ph = self.pic
        fx, fy = round((w["at"][0] - ix) / pw, 4), round((w["at"][1] - iy) / ph, 4)
        if w["name"] == "visualizer":
            page.put_many({"visualizer.place": "free", "visualizer.x": fx, "visualizer.y": fy})
        else:
            page.put_many({"lyrics.place": "free", "lyrics.x": fx, "lyrics.y": fy})
        page.look_tab = w["name"]
