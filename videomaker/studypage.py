"""Phase Study mode: tag the phases of a recording, save it to the library, auto-detect the next ones.

A page of Honkai Studio (launcher look). Left: the toolbar, the frame under the playhead, the transport row and
the timeline (filmstrip, your phases, what detection found, HUD / boss bar curves). Right: the phase keys, the
parts, the notices and the yellow Save to library button. The Library button swaps the left panel for the
videos saved for the preset (open, remove, check accuracy).

The page itself is one Paint (CanvasPage). What moves all the time (the frame, the timeline, the playhead) is a
"live" layer of canvas items over it, redrawn on its own: playing, scrubbing and dragging a cut never repaint
the page. The page repaints only when the part under the playhead changes (the Parts list follows it).
"""
from __future__ import annotations

import math
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageTk

from studio import appearance as ap
from studio.canvaspage import CanvasPage, ScrollDrag
from studio.i18n import _, N_, ngettext
from studio.switcher import draw_switch, mode_name
from studio.watch import watch

from . import cleanup
from . import phases as P
from .engine import VIDEO_EXT, PresetBook, default_rules_path
from studio.look import (DIM, FAINT, GOLD, GOLD_HEX, SIDE_W, SIDEBAR, UI, UI_SEMI, WHITE, YELLOW, YELLOW_HI,
                          YELLOW_HEX, YELLOW_INK, Paint, backdrop, fit_text, font_of, ribbon_band)
from .pages.common import SIDE_COL
from .launcher import Recordings
from .tgpage import PANEL_TINT

VIDEO_PATTERN = " ".join(f"*{e}" for e in sorted(VIDEO_EXT))
SS = 3

# timeline rows, in units from the top of the timeline box: (y, height)
RULER = (0, 18)
STRIP = (20, 54)
CAP1 = 88               # caption baseline above the band
BAND = (92, 30)
DET = (126, 10)
CAP2 = 152              # caption baseline above the curves
HUD = (156, 30)
SB = (192, 7)           # scroll bar (when zoomed in)
TL_H = 202
PAD = 8                 # left/right margin inside the timeline
THUMB_W = 96            # filmstrip picture width (height = STRIP[1])
GRAB = 6                # how close (units) to a cut the mouse must be to drag it
PLAYHEAD = "#ff5a7a"
SPEEDS = (1, 2, 4, 8)
ROW_H = 26              # a line of the Parts list
LIB_ROW = 40            # a line of the library list

HELP = [(N_("Click / drag the timeline"), N_("move the playhead")),
        (N_("← / →"), N_("one step (Shift: 5 s) · Home / End")),
        (N_("Space"), N_("play / pause")),
        (N_("1 – 9 · 0"), N_("phase of the part under the playhead · 0 = ?")),
        (N_("Ctrl + 1 – 9"), N_("a new part with that phase, from here")),
        (N_("S · Del"), N_("split here · merge with the previous part")),
        (N_("PgUp / PgDn"), N_("previous / next cut")),
        (N_("Drag a cut"), N_("on the coloured band, to move it")),
        (N_("Right-click"), N_("a part (timeline or list): more")),
        (N_("Wheel · Ctrl + wheel"), N_("scroll · zoom the timeline")),
        (N_("Ctrl + Z · Ctrl + S"), N_("undo · save to library"))]

G_OPEN, G_SEARCH, G_USE, G_COPY, G_LIB, G_KEYS = "", "", "", "", "", ""
G_PLAY, G_PAUSE, G_SAVE, G_BACK, G_DEL = "", "", "", "", ""


def _rgb(color: str) -> tuple:
    return ImageColor.getrgb(color)


_chips: dict = {}


def _chip(w: int, h: int, r: int, color: tuple) -> Image.Image:
    key = (w, h, r, color)
    im = _chips.get(key)
    if im is None:
        big = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
        ImageDraw.Draw(big).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r * SS, fill=color)
        im = big.resize((w, h), Image.LANCZOS)
        if len(_chips) > 200:
            _chips.clear()
        _chips[key] = im
    return im


_masks: dict = {}


def _round_mask(w: int, h: int, r: int) -> Image.Image:
    key = (w, h, r)
    m = _masks.get(key)
    if m is None:
        big = Image.new("L", (w * SS, h * SS), 0)
        ImageDraw.Draw(big).rounded_rectangle((0, 0, w * SS - 1, h * SS - 1), r * SS, fill=255)
        m = _masks[key] = big.resize((w, h), Image.LANCZOS)
        if len(_masks) > 20:
            _masks.clear()
            _masks[key] = m
    return m


class StudyPage(CanvasPage, tk.Frame):
    round_button = Recordings.round_button
    fit = Recordings.fit
    notices = Recordings.notices

    def __init__(self, master, video: str | None = None, preset: str | None = None, back: bool = False):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.hits: list = []
        self.hover_key = None
        self.message = _("Open a recording to study, or open one from the Library.")
        self._base = None
        self._job = None
        self.book: PresetBook | None = None
        self.presets: list[str] = []
        self.preset = preset or ""
        self.back = back                   # opened from Video Maker: a back button in the side bar
        # the video being studied
        self.scan: P.Scan | None = None
        self.segs: list[P.Segment] = []
        self.det: P.Detection | None = None
        self.hud = None
        self.boss = None
        self._dot_total = None
        self.saved_entry: P.Entry | None = None
        self.pos = 0
        self.undo: list[list[P.Segment]] = []
        self.dirty = False
        # timeline view
        self.pps = 10.0                    # units per second
        self.t0 = 0.0                      # time at the left edge
        self.fitted = True
        self._tl_drag = None
        # play
        self.playing = False
        self.speed = 2
        self._play_job = None
        # work in the background
        self.busy = False
        self.prog = 0.0
        self.q: queue.Queue = queue.Queue()
        self._prog_job = None
        self._painted = 0.0
        # page state
        self.view = "study"                # or "library"
        self.show_help = False
        self.parts_scroll = 0
        self.parts_max = 0
        self._shown_seg = -1
        self.part_rows: list = []
        self.lib_entries: list[P.Entry] = []
        self.lib_scroll = 0
        self.lib_max = 0
        self.scores: dict[str, float] = {}
        self.checking = False
        self.check_note = ""
        self.pv_area = None                # units: where the frame is shown
        self.tl_box = None                 # units: the timeline
        self.parts_box = None
        self._page_img = None
        self._thumbs: dict = {}
        self._pv_photo = None
        self._tl_photo = None

        self.keys = [("<Key>", self.on_key)]
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_press)
        self.cv.bind("<B1-Motion>", self.on_drag)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.cv.bind("<Button-3>", self.on_right)
        self.init_canvas_page()
        self.load_book(preset)
        watch(self, default_rules_path(), lambda: self.load_book(self.preset, said=_("rules.json changed: read again.")))
        self.after(80, self.poll)
        if video:
            self.after(150, lambda: self.open_video(video))

    # ================================================================== shell hooks
    def reopen(self, video: str | None = None, preset: str | None = None, back: bool = False):
        self.back = back
        if preset in self.presets:
            self.set_preset(preset)
        if video and not (self.scan and Path(self.scan.video) == Path(video)) and self.confirm_discard():
            self.view = "study"
            self.open_video(video)
        self.redraw_later()

    def on_hide(self):
        self.stop_play()

    def on_show(self):
        self.redraw_later()

    def can_close(self) -> bool:
        return self.confirm_discard()

    def go_back(self):
        self.stop_play()
        self.shell.switch("video")

    # ================================================================== rules / presets
    def load_book(self, preset: str | None = None, said: str = ""):
        try:
            self.book = PresetBook(default_rules_path())
        except Exception as e:  # noqa: BLE001 - shown on the page
            self.message = _("⚠ rules.json can't be read ({error}); fix it and it is read again.").format(error=e)
            return self.redraw_later()
        self.presets = [n for n in self.book.names if P.phase_list(self.book.presets[n])] or list(self.book.names)
        if preset in self.presets:
            self.preset = preset
        elif self.preset not in self.presets:
            self.preset = self.presets[0] if self.presets else ""
        if said:
            self.message = said
        self.redraw_later()

    def set_preset(self, name: str):
        if name == self.preset:
            return
        self.preset = name
        self.lib_entries = P.Library(name).entries() if self.view == "library" else []
        self.scores = {}
        self.redraw_later()
        if self.scan and self.view == "study":
            self.run_detect()

    @property
    def phase_defs(self) -> list[tuple[str, str]]:
        if not self.book or self.preset not in self.book.presets:
            return []
        return P.phase_list(self.book.presets[self.preset])

    def color(self, label: str) -> str:
        if label == P.UNKNOWN:
            return P.UNKNOWN_COLOR
        for name, col in self.phase_defs:
            if name == label:
                return col
        return P.PALETTE[-1]

    # ================================================================== open / scan
    def pick_video(self):
        if self.busy or not self.confirm_discard():
            return
        start = str(Path(self.scan.video).parent) if self.scan else str(Path.home() / "Videos")
        path = filedialog.askopenfilename(parent=self, filetypes=[(_("Videos"), VIDEO_PATTERN), (_("All files"), "*.*")], initialdir=start,
                                          title=_("Recording to study"))
        if path:
            self.view = "study"
            self.open_video(path)

    def open_video(self, path: str):
        if self.busy:
            return
        if not Path(path).exists():
            self.message = _("⚠ File not found: {path}").format(path=path)
            return self.redraw_later()
        self.stop_play()
        self.busy = True
        self.prog = 0.0
        self.message = _("Opening {name}…").format(name=Path(path).name)
        self.redraw_later()

        def work():
            try:
                s = P.scan(path, progress=lambda f, m: self.q.put(("p", f, m)))
                self.q.put(("scanned", s))
            except Exception as e:  # noqa: BLE001 - shown to the user
                self.q.put(("error", _("Could not scan {name}: {error}").format(name=Path(path).name, error=e)))
        threading.Thread(target=work, daemon=True).start()

    def open_entry(self, e: P.Entry):
        """A library video (works even if the video file was moved: no pictures then)."""
        if self.busy or not self.confirm_discard():
            return
        self.view = "study"
        self.slide(-1)
        if Path(e.video).exists():
            return self.open_video(e.video)
        try:
            s = P.Scan.load_npz(e.npz_path)
        except (OSError, ValueError, KeyError) as ex:
            self.message = _("⚠ Can't read the library copy of {name}: {error}").format(name=Path(e.video).name, error=ex)
            return self.redraw_later()
        self._scanned(s)

    def _scanned(self, s: P.Scan):
        self.scan = s
        self._thumbs.clear()
        r, self.hud = P.hud_scores(s)
        self.boss = r[:, 0]
        self._dot_total = P.dot_phases(s.dots)[0] if s.dots is not None else None
        self.pos = 0
        self.undo.clear()
        self.det = None
        self.fitted, self.t0 = True, 0.0
        self.parts_scroll, self._shown_seg = 0, -1
        entry = P.Library(self.preset).get(s.vid)
        if entry is None:   # saved under another preset?
            for name in self.presets:
                entry = P.Library(name).get(s.vid)
                if entry:
                    self.preset = name
                    break
        self.saved_entry = entry
        self.segs = [P.Segment(x.start, x.end, x.label) for x in entry.segments] if entry else \
            [P.Segment(0, s.duration, P.UNKNOWN)]
        self.dirty = False
        self.prog = 0.0
        name = Path(s.video).name
        self.message = (_("{name}: {time}, labels loaded from the library.") if entry
                        else _("{name}: {time}. Detecting…")).format(name=name, time=P.fmt_time(s.duration))
        self.redraw_later()
        self.run_detect(auto_apply=entry is None)

    # ================================================================== detection
    def run_detect(self, auto_apply=False):
        if not self.scan or (self.busy and not auto_apply):
            return
        self.busy = True
        s, preset, order = self.scan, self.preset, [n for n, _c in self.phase_defs]
        self.message = _("Detecting phases…")
        self.redraw_later()

        def work():
            try:
                self.q.put(("detected", P.detect(s, preset, order), auto_apply))
            except Exception as e:  # noqa: BLE001
                self.q.put(("error", _("Detection failed: {error}").format(error=e)))
        threading.Thread(target=work, daemon=True).start()

    def _detected(self, d: P.Detection, auto_apply: bool):
        self.det = d
        fresh = all(x.label == P.UNKNOWN for x in self.segs)
        msg = P.tr_note(d.note, _, ngettext)
        if auto_apply and fresh:
            self.segs = [P.Segment(x.start, x.end, x.label) for x in d.segments]
            self.dirty = d.probs is not None
            if d.probs is not None:
                msg += "  " + _("Check the parts, fix them, then Save to library.")
        elif not fresh and d.probs is not None:
            pct = P.agreement(self.segs, d.segments, self.scan.n, self.scan.fps) * 100
            msg += "  " + _("It matches your labels on {pct}% of the video.").format(pct=f"{pct:.0f}")
        self.message = msg
        self.redraw_later()

    def use_detected(self):
        if not self.det or self.busy:
            return
        self.push_undo()
        self.segs = [P.Segment(x.start, x.end, x.label) for x in self.det.segments]
        self.changed()

    # ================================================================== segment editing
    def push_undo(self):
        self.undo.append([P.Segment(x.start, x.end, x.label) for x in self.segs])
        del self.undo[:-100]

    def do_undo(self):
        if self.undo:
            self.segs = self.undo.pop()
            self.changed()

    def changed(self):
        self.normalize()
        self.dirty = True
        self.redraw_later()

    def normalize(self):
        out: list[P.Segment] = []
        for s in self.segs:
            if s.end - s.start <= 1e-6:
                continue
            if out and out[-1].label == s.label and s.label != P.UNKNOWN:   # '?' parts keep their cuts
                out[-1].end = s.end
            else:
                out.append(s)
        if out:
            out[0].start = 0.0
            out[-1].end = self.scan.duration
        self.segs = out

    @property
    def t(self) -> float:
        return self.pos / self.scan.fps if self.scan else 0.0

    def seg_at(self, t: float) -> int:
        for i, s in enumerate(self.segs):
            if t < s.end:
                return i
        return len(self.segs) - 1

    def label_here(self, label: str, split=False):
        if not self.scan:
            return
        self.push_undo()
        if split:
            self._split(self.t)
        self.segs[self.seg_at(self.t)].label = label
        self.changed()

    def label_seg(self, i: int, label: str):
        self.push_undo()
        self.segs[i].label = label
        self.changed()

    def _split(self, t: float) -> bool:
        i = self.seg_at(t)
        s = self.segs[i]
        step = 1 / self.scan.fps
        if t - s.start < step / 2 or s.end - t < step / 2:
            return False
        self.segs[i:i + 1] = [P.Segment(s.start, t, s.label), P.Segment(t, s.end, s.label)]
        return True

    def split_here(self, t: float | None = None):
        if not self.scan:
            return
        self.push_undo()
        if self._split(self.t if t is None else t):
            # both halves stay even with the same label: normalised only on the next change
            self.dirty = True
            self.redraw_later()
        else:
            self.undo.pop()

    def merge_prev(self, i: int):
        if i <= 0:
            return
        self.push_undo()
        self.segs[i - 1].end = self.segs[i].end
        del self.segs[i]
        self.changed()

    def merge_next(self, i: int):
        if i >= len(self.segs) - 1:
            return
        self.push_undo()
        self.segs[i].end = self.segs[i + 1].end
        del self.segs[i + 1]
        self.changed()

    # ================================================================== save / export
    def save(self):
        """Ctrl+S / the yellow button. (The shell's save() on closing is can_close's job here.)"""
        if not self.scan or self.busy:
            return
        known = [x for x in self.segs if x.label != P.UNKNOWN]
        if not known:
            self.message = _("Give at least one part a phase first (keys 1-9).")
            return self.redraw_later()
        unk = [x for x in self.segs if x.label == P.UNKNOWN]
        if unk and not messagebox.askyesno(
                _("Save to library"), ngettext(
                    "{n} part is still '?' ({time}). It won't be learned from.\n\nSave anyway?",
                    "{n} parts are still '?' ({time}). They won't be learned from.\n\nSave anyway?",
                    len(unk)).format(n=len(unk), time=P.fmt_time(sum(x.length for x in unk))), parent=self):
            return
        try:
            self.saved_entry = P.Library(self.preset).save(self.scan, self.segs)
        except OSError as e:
            self.message = _("⚠ Not saved: {error}").format(error=e)
            return self.redraw_later()
        self.dirty = False
        self.message = _("Saved to the {preset} library. Next videos are detected from it.").format(preset=self.preset)
        self.redraw_later()

    def copy_timecodes(self):
        if not self.scan:
            return
        txt = P.timecodes(self.segs)
        self.clipboard_clear()
        self.clipboard_append(txt)
        self.message = _("Copied (times in the recording): {times}").format(times=txt.replace("\n", " · "))
        self.redraw_later()

    def confirm_discard(self) -> bool:
        if not self.dirty or not self.scan:
            return True
        r = messagebox.askyesnocancel(mode_name("study"), _("Save the phases of {name} to the library first?").format(
            name=Path(self.scan.video).name), parent=self)
        if r is None:
            return False
        if r:
            self.save()
            return not self.dirty
        self.dirty = False
        return True

    # ================================================================== library view
    def open_library(self):
        if self.view == "library":
            return self.close_library()
        self.stop_play()
        self.view = "library"
        self.lib_entries = P.Library(self.preset).entries()
        self.lib_scroll = 0
        self.slide(1)
        self.redraw_later()

    def close_library(self):
        if self.view != "study":
            self.view = "study"
            self.slide(-1)
            self.redraw_later()

    def remove_entry(self, e: P.Entry):
        if not messagebox.askyesno(_("Study library"), _(
                "Remove {name} from the {preset} library? Detection stops learning from it.\n\nIts labels go to the "
                "Recycle Bin; the video itself is not touched.").format(name=Path(e.video).name, preset=self.preset),
                parent=self):
            return
        done, failed = cleanup.recycle([e.json_path, e.npz_path])
        self.message = (_("⚠ Couldn't move {files} to the Recycle Bin.").format(files=", ".join(f.name for f in failed))
                        if failed else _("{name} removed from the library (Recycle Bin).").format(
                            name=Path(e.video).name))
        self.lib_entries = P.Library(self.preset).entries()
        if self.saved_entry and self.saved_entry.id == e.id:
            self.saved_entry = None
        self.redraw_later()

    def check_accuracy(self):
        if self.checking or len(self.lib_entries) < 2:
            return
        self.checking = True
        self.prog = 0.0
        preset, order = self.preset, [n for n, _c in self.phase_defs]
        self.redraw_later()

        def work():
            try:
                res = P.leave_one_out(preset, order, lambda f, m: self.q.put(("p", f, m)))
            except Exception as e:  # noqa: BLE001
                res = e
            self.q.put(("call", lambda: self._checked(res)))
        threading.Thread(target=work, daemon=True).start()

    def _checked(self, res):
        self.checking = False
        self.prog = 0.0
        if isinstance(res, Exception):
            self.message = _("⚠ Accuracy check failed: {error}").format(error=res)
        else:
            self.scores = {e.id: s for e, s in res}
            if res:
                avg = sum(sc for _e, sc in res) / len(res)
                self.check_note = _("Average: {pct}% of each video detected right.").format(pct=f"{avg * 100:.0f}")
            self.message = _("Accuracy check done.")
        self.redraw_later()

    # ================================================================== playhead / play
    def frame_at(self, t: float) -> int:
        return int(round(t * self.scan.fps))

    def seek(self, frame: int):
        if not self.scan:
            return
        self.pos = max(0, min(self.scan.n - 1, frame))
        if self.tl_box and not self.fitted:                 # keep the playhead in view
            vis = self.visible()
            if self.t < self.t0 + 0.3 or self.t > self.t0 + vis - 0.3:
                self.t0 = self.t - vis / 2
                self.clamp_t0()
                self.draw_timeline()
        self.draw_preview()
        self.draw_playhead()
        if self.seg_at(self.t) != self._shown_seg:          # the Parts list follows the playhead
            self.redraw_later()

    def toggle_play(self):
        if self.playing:
            self.stop_play()
        elif self.scan:
            if self.pos >= self.scan.n - 1:
                self.pos = 0
            self.playing = True
            self.redraw_later()
            self._tick()

    def stop_play(self):
        if self._play_job:
            self.after_cancel(self._play_job)
            self._play_job = None
        if self.playing:
            self.playing = False
            self.redraw_later()

    def _tick(self):
        self._play_job = None
        if not self.playing or not self.scan:
            return
        if self.pos >= self.scan.n - 1:
            return self.stop_play()
        self.seek(self.pos + 1)
        self._play_job = self.after(max(15, int(1000 / self.scan.fps / self.speed)), self._tick)

    def set_speed(self, s: int):
        self.speed = s
        self.redraw_later()

    # ================================================================== timeline geometry
    def tl_w(self) -> float:
        return self.tl_box[2] - self.tl_box[0]

    def visible(self) -> float:
        return (self.tl_w() - 2 * PAD) / self.pps

    def clamp_t0(self):
        dur = self.scan.duration if self.scan else 0
        self.t0 = max(0.0, min(max(0.0, dur - self.visible()), self.t0))

    def lx(self, t: float) -> float:
        """Timeline-local x (units) of time t."""
        return PAD + (t - self.t0) * self.pps

    def t_of(self, lx: float) -> float:
        return min(self.scan.duration, max(0.0, self.t0 + (lx - PAD) / self.pps))

    def tl_local(self, e):
        if self.view != "study" or not self.scan or not self.tl_box:
            return None
        x, y = e.x / self.k, e.y / self.k
        x0, y0, x1, y1 = self.tl_box
        if x0 <= x <= x1 and y0 - 4 <= y <= y1:
            return x - x0, y - y0
        return None

    def zoom(self, f: float, around: float | None = None):
        if not self.scan or not self.tl_box:
            return
        w = self.tl_w()
        ax = w / 2 if around is None else around
        t = self.t_of(ax)
        lo = (w - 2 * PAD) / max(1.0, self.scan.duration)
        self.pps = min(200.0, max(lo, self.pps * f))
        self.fitted = self.pps <= lo * 1.0001
        self.t0 = t - (ax - PAD) / self.pps
        self.clamp_t0()
        self.draw_timeline()
        self.draw_playhead()

    def zoom_fit(self):
        self.fitted, self.t0 = True, 0.0
        self.draw_timeline()
        self.draw_playhead()

    def _cut_near(self, lx: float, ly: float) -> int | None:
        if not (BAND[0] - 4 <= ly <= BAND[0] + BAND[1] + 4):
            return None
        best, bd = None, GRAB + 1
        for k in range(1, len(self.segs)):
            d = abs(self.lx(self.segs[k].start) - lx)
            if d < bd:
                best, bd = k, d
        return best

    # ================================================================== mouse
    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key
        return None, None

    def on_press(self, e):
        self.cv.focus_set()
        loc = self.tl_local(e)
        if loc is not None:
            lx, ly = loc
            if not self.fitted and ly >= SB[0] - 3:
                self._tl_drag = ("sb", lx, self.t0)
                return
            k = self._cut_near(lx, ly)
            if k is not None:
                self.push_undo()
                self._tl_drag = ("cut", k)
            else:
                self._tl_drag = ("seek",)
                self.seek(self.frame_at(self.t_of(lx)))
            return
        fn, _key = self.hit(e)
        if fn:
            fn()

    on_click = on_press

    def on_double(self, e):
        self.on_press(e)
        return True

    def on_drag(self, e):
        d = self._tl_drag
        if not d or not self.scan:
            return
        lx = e.x / self.k - self.tl_box[0]
        if d[0] == "sb":
            span = self.tl_w() - 2 * PAD
            self.t0 = d[2] + (lx - d[1]) / span * self.scan.duration
            self.clamp_t0()
            self.draw_timeline()
            self.draw_playhead()
        elif d[0] == "cut":
            k = d[1]
            step = 1 / self.scan.fps
            t = round(self.t_of(lx) * self.scan.fps) / self.scan.fps
            t = min(self.segs[k].end - step, max(self.segs[k - 1].start + step, t))
            self.segs[k - 1].end = self.segs[k].start = t
            self.draw_timeline()
            self.seek(self.frame_at(t))
        else:
            self.seek(self.frame_at(self.t_of(lx)))

    def on_release(self, e):
        d, self._tl_drag = self._tl_drag, None
        if d and d[0] == "cut":
            self.changed()

    def on_motion(self, e):
        if self._tl_drag:
            return
        loc = self.tl_local(e)
        if loc is not None:
            near = self._cut_near(*loc) is not None
            cursor = "sb_h_double_arrow" if near else ""
            if self.cv.cget("cursor") != cursor:
                self.cv.configure(cursor=cursor)
            return self.set_hover(None, None)
        fn, key = self.hit(e)
        cursor = "hand2" if fn and key else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, self.box_of(key))

    def _inside(self, e, box) -> bool:
        if not box:
            return False
        x, y = e.x / self.k, e.y / self.k
        return box[0] <= x <= box[2] and box[1] <= y <= box[3]

    def on_wheel(self, e):
        up = e.delta > 0
        loc = self.tl_local(e)
        if loc is not None:
            if e.state & 0x4:
                self.zoom(1.25 if up else 0.8, loc[0])
            elif not self.fitted:
                self.t0 += (-0.15 if up else 0.15) * self.visible()
                self.clamp_t0()
                self.draw_timeline()
                self.draw_playhead()
        elif self.view == "library":
            self.lib_scroll = max(0, min(self.lib_max, self.lib_scroll + (-1 if up else 1)))
            self.redraw_later()
        elif self._inside(e, self.parts_box):
            self.parts_scroll = max(0, min(self.parts_max, self.parts_scroll + (-1 if up else 1)))
            self.redraw_later()

    def on_right(self, e):
        if not self.scan or not self.segs:
            return
        loc = self.tl_local(e)
        if loc is not None:
            t = self.t_of(loc[0])
            self.seek(self.frame_at(t))
            return self._seg_menu(self.seg_at(t), t, e.x_root, e.y_root)
        if self.view == "study":
            x, y = e.x / self.k, e.y / self.k
            for (x0, y0, x1, y1), i in self.part_rows:
                if x0 <= x <= x1 and y0 <= y <= y1 and i < len(self.segs):
                    self.seek(self.frame_at(self.segs[i].start))
                    return self._seg_menu(i, self.t, e.x_root, e.y_root)

    def _seg_menu(self, i: int, t: float, x_root: int, y_root: int):
        m = tk.Menu(self, tearoff=0, bg="#231d4e", fg=WHITE, activebackground="#5a4ea0", activeforeground=WHITE,
                    bd=0, relief="flat", font=(UI, 10))
        for n, (name, _c) in enumerate(self.phase_defs[:9]):
            m.add_command(label=f"{n + 1}   {name}", command=lambda nm=name: self.label_seg(i, nm))
        m.add_command(label=f"0   {P.UNKNOWN}  " + _("(not sure / don't learn)"), command=lambda: self.label_seg(i, P.UNKNOWN))
        m.add_separator()
        m.add_command(label=_("Split here") + "   S", command=lambda: self.split_here(t))
        m.add_command(label=_("Merge with previous") + "   Del", command=lambda: self.merge_prev(i),
                      state="normal" if i > 0 else "disabled")
        m.add_command(label=_("Merge with next"), command=lambda: self.merge_next(i),
                      state="normal" if i < len(self.segs) - 1 else "disabled")
        m.tk_popup(x_root, y_root)

    # ================================================================== keys
    def on_key(self, e):
        if isinstance(self.focus_get(), tk.Entry):
            return
        ks = e.keysym
        if ks == "Escape":
            if self.show_help:
                self.show_help = False
                self.draw_preview()
            elif self.view == "library":
                self.close_library()
            return
        if not self.scan or self.view != "study":
            return
        shift = bool(e.state & 0x1)
        ctrl = bool(e.state & 0x4)
        # digits by physical key (Windows key codes): AZERTY's &é"'( row works with or without Shift
        digit = None
        if 48 <= e.keycode <= 57:
            digit = e.keycode - 48
        elif 96 <= e.keycode <= 105:
            digit = e.keycode - 96
        if digit is not None:
            if digit == 0:
                self.label_here(P.UNKNOWN, split=ctrl)
            elif digit <= len(self.phase_defs):
                self.label_here(self.phase_defs[digit - 1][0], split=ctrl)
        elif ctrl and ks.lower() == "z":
            self.do_undo()
        elif ctrl and ks.lower() == "s":
            self.save()
        elif ctrl:
            return
        elif ks == "Left":
            self.seek(self.pos - (int(5 * self.scan.fps) if shift else 1))
        elif ks == "Right":
            self.seek(self.pos + (int(5 * self.scan.fps) if shift else 1))
        elif ks == "Home":
            self.seek(0)
        elif ks == "End":
            self.seek(self.scan.n - 1)
        elif ks == "space":
            self.toggle_play()
            return "break"
        elif ks.lower() == "s":
            self.split_here()
        elif ks in ("Delete", "BackSpace"):
            self.merge_prev(self.seg_at(self.t))
        elif ks in ("bracketleft", "Prior"):
            cuts = [s.start for s in self.segs if s.start < self.t - 1e-6]
            self.seek(self.frame_at(cuts[-1] if cuts else 0))
        elif ks in ("bracketright", "Next"):
            cuts = [s.start for s in self.segs if s.start > self.t + 1e-6]
            if cuts:
                self.seek(self.frame_at(cuts[0]))

    # ================================================================== worker messages
    def poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "p":
                    self.prog, self.message = msg[1], msg[2]
                    self._progress_paint()
                elif msg[0] == "scanned":
                    self.busy = False
                    self._scanned(msg[1])
                elif msg[0] == "detected":
                    self.busy = False
                    self._detected(msg[1], msg[2])
                elif msg[0] == "error":
                    self.busy = False
                    self.prog = 0.0
                    self.message = "⚠ " + msg[1]
                    self.redraw_later()
                elif msg[0] == "call":
                    msg[1]()
        except queue.Empty:
            pass
        self.after(80, self.poll)

    def _progress_paint(self):
        """Progress repaints at most ~6 times a second."""
        if self._prog_job:
            return
        wait = max(0, int(160 - (time.perf_counter() - self._painted) * 1000))

        def run():
            self._prog_job = None
            self.redraw()
        self._prog_job = self.after(wait, run)

    # ================================================================== painting the page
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
        if self._job:
            self.after_cancel(self._job)
        self._job = None
        if self.defer_paint():
            return
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        self.pv_area = self.tl_box = self.parts_box = None
        self.part_rows = []
        p = Paint(self.base(W, H), self.k, self._base[0])
        self.layout(p, W / self.k, H / self.k)
        self.present(p, self._base[1])
        self._page_img = p.img
        self._painted = time.perf_counter()
        self.draw_live()

    def button(self, p, box, label, fn, key, ready=True, icon=None, size=9):
        hot = self.hover_key == key and ready
        p.pill(box, (255, 255, 255, (62 if hot else 30) if ready else 14), False)
        ink = WHITE if ready else FAINT
        cx = (box[0] + box[2]) / 2
        if icon:
            p.icon(box[0] + 18, (box[1] + box[3]) / 2, icon, 10, ink)
            cx += 9
        p.text(cx, (box[1] + box[3]) / 2, label, size, "semi", fill=ink, anchor="center")
        if ready:
            self.hits.append((box, fn, key))

    def bw(self, p, label, size=9, icon=False) -> float:
        return p.tw(label, size, "semi") + 32 + (18 if icon else 0)

    def layout(self, p: Paint, w: float, h: float):
        draw_switch(self, p, "study")
        if self.back:                                   # opened from Video Maker's Done step
            cx, cy = SIDE_W / 2, 124
            hot = self.hover_key == "back"
            p.circle(cx, cy, 48, (255, 255, 255, 40 if hot else 18))
            p.icon(cx, cy, G_BACK, 14, WHITE if hot else DIM)
            p.text(cx, cy + 34, mode_name("video").replace(" ", "\n", 1), 7, fill=FAINT, anchor="n")
            self.hits.append(((cx - 30, cy - 30, cx + 30, cy + 52), self.go_back, "back"))
        x0 = 128
        ttl = self.fit(mode_name("study"), 30, "semi", max(120, w - 36 - x0 - 330))
        p.text(x0 + 2, 34, ttl, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, ttl, 30, "semi")
        # presets, top right
        gx = w - 36
        for name in reversed(self.presets):
            bw = p.tw(name, 10, "semi") + 36
            box = (gx - bw, 34, gx, 68)
            on = name == self.preset
            p.pill(box, (255, 255, 255, 235) if on else (255, 255, 255, 60 if self.hover_key == f"pre:{name}" else 26))
            p.text((box[0] + box[2]) / 2, 51, name, 10, "semi", fill="#1c1838" if on else WHITE, anchor="center")
            if not on:
                self.hits.append((box, lambda n=name: self.set_preset(n), f"pre:{name}"))
            gx = box[0] - 8
            if gx < x0 + 300:
                break
        # ribbon: the video, its length, the library
        rx0 = w - 36 - SIDE_COL
        band_w, band_h, by = min(760, rx0 - 20 - (x0 - 10)), 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        parts = ([Path(self.scan.video).name, P.fmt_time(self.scan.duration)] if self.scan else [_("No recording")])
        parts.append(P.tr_note(P.Library(self.preset).summary(), _, ngettext) if self.preset else _("no preset with phases"))
        text = "    ✦    ".join(parts)
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, self.fit(text, 11, "semi", band_w - 60), 11, "semi",
               anchor="center")
        main = (120, 160, rx0 - 20, h - 24)
        if self.view == "library":
            self.layout_library(p, main)
        else:
            self.layout_main(p, main)
        self.layout_side(p, (rx0, 160, w - 36, h - 24), w, h)

    # -- left: toolbar, frame, transport, timeline
    def layout_main(self, p: Paint, box):
        px0, py0, px1, py1 = box
        p.glass(box, 20, tint=PANEL_TINT)
        X, X1 = px0 + 20, px1 - 20
        y = py0 + 18
        has = self.scan is not None and not self.busy
        tx = X
        for label, icon, fn, key, ready in (
                (_("Open video"), G_OPEN, self.pick_video, "open", not self.busy),
                (_("Auto-detect"), G_SEARCH, self.run_detect, "detect", has),
                (_("Use detected"), G_USE, self.use_detected, "use", has and self.det is not None),
                (_("Copy timecodes"), G_COPY, self.copy_timecodes, "copy", self.scan is not None)):
            bw = self.bw(p, label, icon=True)
            if tx + bw > X1 - 230:
                break
            self.button(p, (tx, y, tx + bw, y + 32), label, fn, key, ready, icon)
            tx += bw + 8
        lib_l, keys_l = _("Library"), _("Keys")
        lw = self.bw(p, lib_l, icon=True)
        self.button(p, (X1 - lw, y, X1, y + 32), lib_l, self.open_library, "library", True, G_LIB)
        kw = self.bw(p, keys_l, icon=True)
        self.button(p, (X1 - lw - 8 - kw, y, X1 - lw - 8, y + 32), keys_l, self.toggle_help, "keys",
                    self.scan is not None, G_KEYS)
        tl_y1 = py1 - 16
        tl_y0 = tl_y1 - TL_H
        tr_y = tl_y0 - 12 - 32
        pv = (X, y + 32 + 14, X1, tr_y - 12)
        if not self.scan:
            cx, cy = (pv[0] + pv[2]) / 2, (pv[1] + tl_y1) / 2
            busy = self.busy
            p.icon(cx, cy - 30, G_OPEN, 30, FAINT)
            p.text(cx, cy + 14, self.fit(_("Opening the recording…") if busy else _("Open a recording"), 14, "semi",
                                         pv[2] - pv[0] - 20), 14, "semi", fill=DIM, anchor="center")
            if not busy:
                p.text(cx, cy + 40, self.fit(_("or open a labelled one from the Library"), 10, "", pv[2] - pv[0] - 20),
                       10, fill=FAINT, anchor="center")
                self.hits.append(((cx - 160, cy - 60, cx + 160, cy + 30), self.pick_video, "open-big"))
            return
        self.pv_area = pv
        # transport: play, speed, zoom
        pl = _("Pause") if self.playing else _("Play")
        pw = self.bw(p, pl, 10, icon=True)
        hot = self.hover_key == "play"
        p.pill((X, tr_y, X + pw, tr_y + 32), (YELLOW_HI if hot else YELLOW) + (255,), False)
        p.icon(X + 18, tr_y + 16, G_PAUSE if self.playing else G_PLAY, 10, YELLOW_INK)
        p.text(X + pw / 2 + 9, tr_y + 16, pl, 10, "semi", fill=YELLOW_INK, anchor="center")
        self.hits.append(((X, tr_y, X + pw, tr_y + 32), self.toggle_play, "play"))
        sx = X + pw + 16
        speed_l = _("Speed")
        p.text(sx, tr_y + 16, speed_l, 9, fill=DIM, anchor="w")
        sx += p.tw(speed_l, 9) + 8
        for s in SPEEDS:
            label = f"{s}×"
            bw = p.tw(label, 9, "semi") + 20
            b = (sx, tr_y + 3, sx + bw, tr_y + 29)
            on = s == self.speed
            p.pill(b, (255, 255, 255, 235) if on else (255, 255, 255, 56 if self.hover_key == f"sp:{s}" else 22))
            p.text((b[0] + b[2]) / 2, tr_y + 16, label, 9, "semi", fill="#1c1838" if on else WHITE, anchor="center")
            if not on:
                self.hits.append((b, lambda s=s: self.set_speed(s), f"sp:{s}"))
            sx += bw + 4
        zx = X1
        for label, fn, key in ((_("Fit"), self.zoom_fit, "zfit"), ("+", lambda: self.zoom(1.6), "zin"),
                               ("−", lambda: self.zoom(1 / 1.6), "zout")):
            bw = max(32, p.tw(label, 10, "semi") + 22)
            self.button(p, (zx - bw, tr_y, zx, tr_y + 32), label, fn, key, True, size=10)
            zx -= bw + 6
        zoom_l = _("Zoom")
        if zx - p.tw(zoom_l, 9) > sx + 10:
            p.text(zx - 2, tr_y + 16, zoom_l, 9, fill=DIM, anchor="e")
        # timeline: a darker well
        self.tl_box = (X, tl_y0, X1, tl_y1)
        p.glass((X - 8, tl_y0 - 8, X1 + 8, tl_y1 + 6), 14, tint=(10, 8, 30, 110))

    def toggle_help(self):
        self.show_help = not self.show_help
        self.draw_preview()

    # -- left, Library view
    def layout_library(self, p: Paint, box):
        px0, py0, px1, py1 = box
        p.glass(box, 20, tint=PANEL_TINT)
        X, X1 = px0 + 24, px1 - 24
        y = py0 + 20
        back_l = _("Back")
        bw = self.bw(p, back_l, icon=True)
        self.button(p, (X1 - bw, y, X1, y + 32), back_l, self.close_library, "lib-back", True, G_BACK)
        check_l = _("Checking…") if self.checking else _("Check accuracy")
        cw = max(self.bw(p, _("Check accuracy"), icon=True), self.bw(p, check_l, icon=True))
        ready = len(self.lib_entries) >= 2 and not self.checking
        self.button(p, (X1 - bw - 8 - cw, y, X1 - bw - 8, y + 32), check_l,
                    self.check_accuracy, "check", ready, G_SEARCH)
        p.text(X, y + 16, self.fit(_("{preset} library").format(preset=self.preset), 14, "semi", X1 - bw - cw - 30 - X), 14, "semi",
               anchor="w")
        y += 44
        note = self.check_note or (_("Check accuracy: each video is detected from the others and compared with its "
                                     "labels.") if len(self.lib_entries) >= 2 else
                                   _("Accuracy can be checked once 2 videos are labelled."))
        p.text(X, y, note, 9, fill=DIM, width=X1 - X, lines=1)
        y += 26
        cols = [(_("Video"), 0.0), (_("Length"), 0.36), (_("Phases"), 0.45), (_("Saved"), 0.75), (_("Correct"), 0.89)]
        span = X1 - X - 40
        cx = [X + 12 + f * span for _n, f in cols] + [X1 - 40]
        for j, ((name, _f), x) in enumerate(zip(cols, cx)):
            p.text(x, y, self.fit(name, 9, "semi", cx[j + 1] - x - 8), 9, "semi", fill=FAINT)
        y += 22
        p.rect((X, y - 4, X1, y - 3), (255, 255, 255, 30))
        rows_vis = max(1, int((py1 - 16 - y) // LIB_ROW))
        es = self.lib_entries
        self.lib_max = max(0, len(es) - rows_vis)
        self.lib_scroll = min(self.lib_scroll, self.lib_max)
        if not es:
            p.text(X + 12, y + 10, _("Nothing saved yet: open a recording, label its phases (keys 1-9) and Save to "
                                     "library."), 10, fill=FAINT, width=X1 - X - 24, lines=2)
        cur = self.scan.vid if self.scan else None
        for i, e in enumerate(es[self.lib_scroll:self.lib_scroll + rows_vis]):
            ry = y + i * LIB_ROW
            row = (X, ry, X1 - 44, ry + LIB_ROW - 6)
            key = f"lib:{e.id}"
            if e.id == cur:
                p.pill(row, (255, 255, 255, 40))
            names: list[str] = []
            for s in e.segments:
                if s.label != P.UNKNOWN and (not names or names[-1] != s.label):
                    names.append(s.label)
            moved = not Path(e.video).exists()
            cells = [(Path(e.video).name + ("  " + _("(moved)") if moved else ""), "semi", WHITE),
                     (P.fmt_time(e.duration), "", DIM), (" → ".join(names), "", DIM), (str(e.saved), "", FAINT)]
            sc = self.scores.get(e.id)
            cells.append((f"{sc * 100:.0f}%" if sc is not None else "", "semi", GOLD_HEX))
            cy = ry + (LIB_ROW - 6) / 2
            for j, (txt, wt, col) in enumerate(cells):
                cw_ = cx[j + 1] - cx[j] - 10
                p.text(cx[j], cy, self.fit(txt, 9, wt, cw_), 9, wt, fill=col, anchor="w")
            self.hits.append((row, lambda e=e: self.open_entry(e), key))
            rb = (X1 - 36, ry + 1, X1 - 2, ry + LIB_ROW - 7)
            hot = self.hover_key == f"rm:{e.id}"
            p.circle((rb[0] + rb[2]) / 2, (rb[1] + rb[3]) / 2, 30, (255, 255, 255, 50 if hot else 16))
            p.icon((rb[0] + rb[2]) / 2, (rb[1] + rb[3]) / 2, G_DEL, 10, WHITE if hot else FAINT)
            self.hits.append((rb, lambda e=e: self.remove_entry(e), f"rm:{e.id}"))
        if self.lib_max:
            top, bot = y, py1 - 16
            th = max(30, (bot - top) * rows_vis / len(es))
            t = top + (bot - top - th) * self.lib_scroll / self.lib_max
            p.rect((px1 - 12, t, px1 - 8, t + th), (255, 255, 255, 70))
            ScrollDrag((px1 - 12, top, px1 - 8, bot), (t, t + th), self.lib_max,
                       lambda v: setattr(self, "lib_scroll", max(0, min(self.lib_max, round(v))))).add(self)

    # -- right column: phase keys, parts, notices, save
    def layout_side(self, p: Paint, box, w, h):
        sx0, sy0, sx1, sy1 = box
        sb = (sx0, sy1 - 62, sx1, sy1)
        nb = (sx0, sb[1] - 12 - 112, sx1, sb[1] - 12)
        defs = self.phase_defs[:9]
        rows = len(defs) + 1
        ph = (sx0, sy0, sx1, sy0 + 52 + rows * 30 + 8)
        p.glass(ph, 16, tint=PANEL_TINT)
        p.text(sx0 + 22, sy0 + 12, _("Phases"), 12, "semi")
        p.rect((sx0 + 23, sy0 + 39, sx0 + 41, sy0 + 42), YELLOW + (255,))
        p.text(sx1 - 20, sy0 + 22, self.fit(_("key = phase here"), 8, "", (sx1 - sx0) - 110), 8, fill=FAINT, anchor="e")
        if not defs:
            p.text(sx0 + 22, sy0 + 52, _('This preset has no "phases" in rules.json.'), 9, fill=DIM,
                   width=sx1 - sx0 - 44, lines=2)
        cur = self.segs[self.seg_at(self.t)].label if self.scan and self.segs else None
        ry = sy0 + 50
        for n, (name, col) in enumerate(list(defs) + [(P.UNKNOWN, P.UNKNOWN_COLOR)]):
            key_txt = str(n + 1) if name != P.UNKNOWN else "0"
            label = name if name != P.UNKNOWN else "?   " + _("not sure / don't learn")
            row = (sx0 + 12, ry, sx1 - 12, ry + 28)
            if name == cur:
                p.pill(row, (255, 255, 255, 34))
            p.paste(_chip(p.K(24), p.K(22), p.K(6), _rgb(col) + (255,)), sx0 + 18, ry + 3)
            p.text(sx0 + 30, ry + 14, key_txt, 9, "semi", fill="#111111" if name != P.UNKNOWN else WHITE,
                   anchor="center")
            p.text(sx0 + 52, ry + 14, self.fit(label, 10, "semi" if name == cur else "", sx1 - sx0 - 80), 10,
                   "semi" if name == cur else "", fill=WHITE if name != P.UNKNOWN else DIM, anchor="w")
            if self.scan:
                self.hits.append((row, lambda nm=name: self.label_here(nm), f"ph:{n}"))
            ry += 30
        # parts
        pb = (sx0, ph[3] + 12, sx1, nb[1] - 12)
        if pb[3] - pb[1] > 90:
            self.layout_parts(p, pb)
        # notices + progress
        self.notices(p, w, h, box=nb)
        if (self.busy or self.checking) and self.prog > 0:
            bx0, bx1, by_ = nb[0] + 22, nb[2] - 22, nb[3] - 14
            p.rect((bx0, by_, bx1, by_ + 4), (255, 255, 255, 30))
            p.rect((bx0, by_, bx0 + (bx1 - bx0) * max(0.0, min(1.0, self.prog)), by_ + 4), YELLOW + (255,))
        # save
        ready = self.scan is not None and not self.busy
        hot = self.hover_key == "save" and ready
        color = ((YELLOW_HI if hot else YELLOW) + (255,)) if ready else (120, 112, 150, 255)
        p.pill(sb, color, ink_circle=True)
        bh = sb[3] - sb[1]
        p.icon(sb[0] + bh / 2 + bh * 0.12, sb[1] + bh / 2, G_SAVE, 13, YELLOW_HEX if ready else "#8a84a8")
        label = self.fit(_("Save to library") + ("  •" if self.dirty else ""), 15, "semi", sb[2] - sb[0] - bh - 20)
        p.text(sb[0] + bh + (sb[2] - sb[0] - bh) / 2 - 6, sb[1] + bh / 2, label, 15, "semi",
               fill=YELLOW_INK if ready else "#3b3656", anchor="center")
        if ready:
            self.hits.append((sb, self.save, "save"))

    def layout_parts(self, p: Paint, box):
        x0, y0, x1, y1 = box
        self.parts_box = box
        p.glass(box, 16, tint=PANEL_TINT)
        p.text(x0 + 22, y0 + 12, _("Parts"), 12, "semi")
        p.rect((x0 + 23, y0 + 39, x0 + 41, y0 + 42), YELLOW + (255,))
        if self.scan:
            p.text(x1 - 20, y0 + 22, self.fit(_("{n} · right-click: more").format(n=len(self.segs)), 8, "", x1 - x0 - 110), 8,
                   fill=FAINT, anchor="e")
        X, X1 = x0 + 14, x1 - 16
        cols = [X + 14, X + 78, X + 142, X + 200]
        y = y0 + 50
        for j, (cx, name) in enumerate(zip(cols, (_("From"), _("To"), _("Length"), _("Phase")))):
            wj = (cols[j + 1] - cx - 4) if j < 3 else (X1 - cx)
            p.text(cx, y, self.fit(name, 8, "semi", wj), 8, "semi", fill=FAINT)
        y += 18
        rows_vis = max(1, int((y1 - 10 - y) // ROW_H))
        n = len(self.segs) if self.scan else 0
        self.parts_max = max(0, n - rows_vis)
        cur = self.seg_at(self.t) if self.scan and self.segs else -1
        if cur != self._shown_seg and cur >= 0:            # keep the current part in view
            if cur < self.parts_scroll:
                self.parts_scroll = cur
            elif cur >= self.parts_scroll + rows_vis:
                self.parts_scroll = cur - rows_vis + 1
        self._shown_seg = cur
        self.parts_scroll = max(0, min(self.parts_max, self.parts_scroll))
        if not n:
            p.text(X + 8, y + 4, _("Open a recording: its parts show here."), 9, fill=FAINT, width=X1 - X - 16, lines=2)
        for r, i in enumerate(range(self.parts_scroll, min(n, self.parts_scroll + rows_vis))):
            s = self.segs[i]
            ry = y + r * ROW_H
            row = (X, ry, X1, ry + ROW_H - 2)
            if i == cur:
                p.pill(row, (255, 255, 255, 46))
            col = self.color(s.label)
            p.paste(_chip(p.K(4), p.K(16), p.K(2), _rgb(col) + (255,)), X + 5, ry + 5)
            cy = ry + (ROW_H - 2) / 2
            wt = "semi" if i == cur else ""
            p.text(cols[0], cy, P.fmt_time(s.start, True), 9, wt, fill=WHITE, anchor="w")
            p.text(cols[1], cy, P.fmt_time(s.end, True), 9, wt, fill=DIM, anchor="w")
            p.text(cols[2], cy, f"{s.length:.1f}s", 9, wt, fill=DIM, anchor="w")
            p.text(cols[3], cy, self.fit(s.label, 9, "semi", X1 - cols[3] - 6), 9, "semi",
                   fill=col if s.label != P.UNKNOWN else FAINT, anchor="w")
            self.hits.append((row, lambda i=i: self.seek(self.frame_at(self.segs[i].start + 1e-6)), f"part:{i}"))
            self.part_rows.append((row, i))
        if self.parts_max:
            top, bot = y, y1 - 10
            th = max(24, (bot - top) * rows_vis / n)
            t = top + (bot - top - th) * self.parts_scroll / self.parts_max
            p.rect((x1 - 9, t, x1 - 6, t + th), (255, 255, 255, 70))
            ScrollDrag((x1 - 9, top, x1 - 6, bot), (t, t + th), self.parts_max,
                       lambda v: setattr(self, "parts_scroll", max(0, min(self.parts_max, round(v))))).add(self)

    # ================================================================== the live layer
    def draw_live(self):
        self.cv.delete("live")
        if self.view != "study" or not self.scan or self._page_img is None:
            return
        if self._anim is not None:                    # a slide is running: after it
            return self.after(230, self.draw_live)
        self.draw_preview()
        self.draw_timeline()
        self.draw_playhead()

    def _px(self, box) -> tuple:
        k = self.k
        return tuple(int(round(v * k)) for v in box)

    def thumb_img(self, i: int, w: int, h: int) -> Image.Image | None:
        key = (i, w, h)
        im = self._thumbs.get(key)
        if im is None:
            p = self.scan.thumb(i)
            if not p.exists():
                return None
            try:
                src = Image.open(p)
                src.draft("RGB", (w, h))
                im = src.convert("RGB").resize((w, h), Image.BILINEAR)
            except OSError:
                return None
            if len(self._thumbs) > 800:
                self._thumbs.clear()
            self._thumbs[key] = im
        return im

    def draw_preview(self):
        cv = self.cv
        cv.delete("pv")
        if self.view != "study" or not self.scan or not self.pv_area or self._page_img is None:
            return
        k = self.k
        x0, y0, x1, y1 = self._px(self.pv_area)
        W, H = x1 - x0, y1 - y0
        if W < 20 or H < 20:
            return
        img = self._page_img.crop((x0, y0, x1, y1))
        s = self.scan
        path = s.thumb(self.pos)
        texts = []                                    # (x, y, text, font, fill, anchor)
        fx0, fy0, fw, fh = 0, 0, W, H
        frame = None
        if path.exists():
            try:
                frame = Image.open(path).convert("RGB")
            except OSError:
                frame = None
        if frame is not None:
            sc = min(W / frame.width, H / frame.height)
            fw, fh = max(1, int(frame.width * sc)), max(1, int(frame.height * sc))
            frame = frame.resize((fw, fh), Image.BILINEAR)
            fx0, fy0 = (W - fw) // 2, (H - fh) // 2
            img.paste(frame, (fx0, fy0), _round_mask(fw, fh, round(12 * k)))
        else:
            fx0, fy0, fw, fh = 0, 0, W, H
            img.alpha_composite(_chip(W, H, round(12 * k), (0, 0, 0, 120)))
            texts.append((W / 2, H / 2, fit_text(_("(no picture: the video moved or was not scanned)"), 10, "", W - 20),
                          (UI, 10), DIM, "center"))
        pad, gap = round(10 * k), round(6 * k)

        def chip(x, y, text, size, weight, fill, bg, anchor_bottom=False):
            f = font_of(size, weight)
            tw, th = f.measure(text), f.metrics("linespace")
            cw, ch = tw + 2 * pad, th + round(8 * k)
            cw = min(cw, fw - 2 * gap)
            if tw + 2 * pad > cw:
                text = fit_text(text, size, weight, cw - 2 * pad)
            yy = y - ch if anchor_bottom else y
            img.alpha_composite(_chip(max(4, cw), ch, round(8 * k), bg), (x, yy))
            texts.append((x + pad, yy + ch / 2, text, (UI_SEMI if weight == "semi" else UI, size), fill, "w"))
            return yy + ch

        cx, cy = fx0 + gap + round(4 * k), fy0 + gap + round(4 * k)
        dark = (12, 10, 32, 200)
        if not self.show_help:
            self._chips(chip, cx, cy, gap, fy0 + fh, dark)
        else:
            self._help(img, texts, fx0, fy0, fw, fh)
        self._show_preview(img, texts, x0, y0)

    def _chips(self, chip, cx, cy, gap, bottom, dark):
        """Time, phase here, boss dots, stage, detection's guess: over the frame."""
        k, s = self.k, self.scan
        cy = chip(cx, cy, f"{P.fmt_time(self.t, True)} / {P.fmt_time(s.duration, True)}", 11, "semi", WHITE, dark) + gap
        seg = self.segs[self.seg_at(self.t)] if self.segs else None
        if seg:
            known = seg.label != P.UNKNOWN
            cy = chip(cx, cy, seg.label, 10, "semi", "#111111" if known else WHITE,
                      _rgb(self.color(seg.label)) + (240,)) + gap
        dots = s.dots[self.pos] if s.dots is not None else None
        if dots is not None and dots[0] > 0:
            red, allk = int(dots[0]), int(dots[1])
            dots_txt = "●" * red + "○" * max(0, allk - red)
            if self._dot_total and allk == self._dot_total:
                txt = _("Boss dots {dots}  → Phase {n} of {total}").format(
                    dots=dots_txt, n=self._dot_total - red + 1, total=self._dot_total)
            else:
                txt = _("Boss dots {dots}").format(dots=dots_txt)
            cy = chip(cx, cy, txt, 9, "semi", "#ff8b8b", dark) + gap
        stage = s.stage[self.pos] if s.stage is not None else None
        if stage is not None and stage[1] > 0:
            cur, tot = int(stage[0]), int(stage[1])
            txt = (_("Stage {cur}/{tot}  → Mobs") if cur < tot else _("Stage {cur}/{tot}  → boss") if tot > 1
                   else _("Stage {cur}/{tot}")).format(cur=cur, tot=tot)
            cy = chip(cx, cy, txt, 9, "semi", "#3fd0d4", dark) + gap
        if self.det and self.det.probs is not None:
            i = min(self.pos, len(self.det.probs) - 1)
            pr = sorted(zip(self.det.probs[i], self.det.labels), reverse=True)[:3]
            guess = "   ".join(f"{lab} {pv * 100:.0f}%" for pv, lab in pr if pv > 0.05)
            if guess:
                chip(cx, bottom - gap - round(4 * k), _("Looks like:  {guess}").format(guess=guess), 9, "", DIM, dark, anchor_bottom=True)

    def _help(self, img, texts, fx0, fy0, fw, fh):
        k = self.k
        img.alpha_composite(_chip(fw, fh, round(12 * k), (8, 6, 26, 225)), (fx0, fy0))
        lh = font_of(10).metrics("linespace") + round(5 * k)
        help_rows = [(_(a), _(b)) for a, b in HELP]
        room = fw - 2 * round(16 * k)
        kw = min(max(font_of(10, "semi").measure(a) for a, _b in help_rows) + round(18 * k), room // 2)
        total = kw + max(font_of(10).measure(b) for _a, b in help_rows)
        hx = fx0 + max(round(16 * k), (fw - total) // 2)
        hy = fy0 + max(round(12 * k), (fh - lh * (len(help_rows) + 2)) // 2)
        texts.append((hx, hy, fit_text(_("Keys"), 13, "semi", room - round(150 * k)), (UI_SEMI, 13), WHITE, "nw"))
        hy += lh * 2
        for a, b in help_rows:
            if hy + lh > fy0 + fh:
                break
            texts.append((hx, hy, fit_text(a, 10, "semi", kw - round(8 * k)), (UI_SEMI, 10), GOLD_HEX, "nw"))
            texts.append((hx + kw, hy, fit_text(b, 10, "", max(round(40 * k), fx0 + fw - round(16 * k) - hx - kw)),
                          (UI, 10), DIM, "nw"))
            hy += lh
        texts.append((fx0 + fw - round(14 * k), fy0 + round(12 * k),
                      fit_text(_("Esc / Keys: close"), 8, "", round(140 * k)), (UI, 8), FAINT, "ne"))

    def _show_preview(self, img, texts, x0, y0):
        cv = self.cv
        rgb = img.convert("RGB")
        ph = self._pv_photo
        if ph is not None and (ph.width(), ph.height()) == rgb.size:
            ph.paste(rgb)
        else:
            ph = self._pv_photo = ImageTk.PhotoImage(rgb)
        cv.create_image(x0, y0, image=ph, anchor="nw", tags=("live", "pv"))
        for x, y, t, font, fill, anchor in texts:
            cv.create_text(x0 + x, y0 + y, text=t, font=font, fill=fill, anchor=anchor, tags=("live", "pv"))
        cv.tag_raise("ph")

    def draw_timeline(self):
        cv = self.cv
        cv.delete("tl")
        if self.view != "study" or not self.scan or not self.tl_box or self._page_img is None:
            return
        k = self.k
        s = self.scan
        dur = s.duration
        wu = self.tl_w()
        if self.fitted:
            self.pps = (wu - 2 * PAD) / max(1.0, dur)
            self.t0 = 0.0
        self.clamp_t0()
        X0, Y0, X1, Y1 = self._px(self.tl_box)
        W, H = X1 - X0, Y1 - Y0
        img = self._page_img.crop((X0, Y0, X1, Y1))
        d = ImageDraw.Draw(img)
        K = lambda v: int(round(v * k))            # noqa: E731
        px = lambda t: (PAD + (t - self.t0) * self.pps) * k   # noqa: E731
        texts = []
        t_end = min(dur, self.t0 + self.visible())
        # ruler: a tick every ~70 units
        step = next((st for st in (1, 2, 5, 10, 15, 30, 60, 120, 300) if st * self.pps >= 70), 600)
        t = math.floor(self.t0 / step) * step
        f8 = font_of(8)
        faint = _rgb(FAINT)
        while t <= t_end + 1e-6:
            x = px(t)
            if x >= 0:
                d.line((x, K(10), x, K(RULER[1])), fill=faint, width=max(1, K(1)))
                lab = P.fmt_time(t)
                if x + K(3) + f8.measure(lab) < W:
                    texts.append((x + K(3), K(0), lab, (UI, 8), FAINT, "nw"))
            t += step
        # filmstrip: pictures on a fixed grid, so they don't change while scrolling
        y, h = STRIP
        tw, th = K(THUMB_W), K(h)
        full = dur * self.pps
        kk = max(0, int(self.t0 * self.pps // THUMB_W))
        while True:
            ax = kk * THUMB_W
            if ax >= full:
                break
            lx = PAD + ax - self.t0 * self.pps
            if lx > wu - PAD:
                break
            i = min(s.n - 1, int((ax + THUMB_W / 2) / self.pps * s.fps))
            im = self.thumb_img(i, tw, th)
            x = K(lx)
            right = min(K(PAD + full - self.t0 * self.pps), W - K(PAD))      # end of the video / of the box
            left = K(PAD)
            if im is not None:
                c0, c1 = max(0, left - x), min(tw, right - x)
                if c1 > c0:
                    img.paste(im.crop((c0, 0, c1, th)), (x + c0, K(y)))
            else:
                d.rectangle((max(x, left), K(y), min(x + tw, right) - 1, K(y + h)), fill=(34, 29, 78))
            kk += 1
        # your phases
        y, h = BAND
        bl, br = K(PAD) - 1, W - K(PAD) + 1
        for sg in self.segs:
            a, b = px(sg.start), px(sg.end)
            if b < bl or a > br:
                continue
            a, b = max(a, bl), min(b, br)
            d.rectangle((a, K(y), b - 1, K(y + h)), fill=_rgb(self.color(sg.label)))
            if b - a > K(30):
                lab = self.fit(sg.label, 9, "semi", (b - a) / k - 8)
                texts.append(((a + b) / 2, K(y + h / 2), lab, (UI_SEMI, 9),
                              "#111111" if sg.label != P.UNKNOWN else WHITE, "center"))
        for sg in self.segs[1:]:                     # cuts
            x = px(sg.start)
            if bl <= x <= br:
                d.rectangle((x - K(1), K(y - 3), x + K(1), K(y + h + 3)), fill=(255, 255, 255))
        # what detection found
        if self.det:
            y, h = DET
            for sg in self.det.segments:
                a, b = max(px(sg.start), bl), min(px(sg.end), br)
                if b <= a:
                    continue
                col = _rgb(self.color(sg.label))
                if sg.label == P.UNKNOWN:
                    col = tuple(c // 2 for c in col)
                d.rectangle((a, K(y), b - 1, K(y + h)), fill=col)
        # HUD and boss bar curves, one point per pixel column
        if self.hud is not None:
            y, h = HUD
            cols = np.arange(K(PAD), W - K(PAD))
            ts = self.t0 + (cols / k - PAD) / self.pps
            ok = ts <= dur
            cols, ts = cols[ok], ts[ok]
            if len(cols) > 1:
                idx = np.minimum(len(self.hud) - 1, (ts * s.fps).astype(int))
                for vals, col in ((self.boss, GOLD), (self.hud, (255, 255, 255))):
                    ys = K(y + h) - np.asarray(vals, float)[idx] * K(h)
                    d.line(list(zip(cols.tolist(), ys.tolist())), fill=col, width=max(1, K(1)))
        # captions (left edge)
        texts.append((K(4), K(CAP1), fit_text(_("Your phases  ·  what detection found under them"), 8, "semi", W - K(8)),
                      (UI_SEMI, 8), GOLD_HEX, "sw"))
        texts.append((K(4), K(CAP2), fit_text(_("HUD on screen (white)  ·  boss bar (gold)"), 8, "", W - K(8)),
                      (UI, 8), FAINT, "sw"))
        # scroll bar when zoomed in
        if not self.fitted and dur > 0:
            y, h = SB
            a, b = K(PAD), W - K(PAD)
            f0, f1 = self.t0 / dur, min(1.0, (self.t0 + self.visible()) / dur)
            ta, tb = int(a + (b - a) * f0), int(a + (b - a) * f1)
            img.alpha_composite(_chip(b - a, K(h), K(h) // 2, (255, 255, 255, 26)), (a, K(y)))
            img.alpha_composite(_chip(max(K(h), tb - ta), K(h), K(h) // 2, (255, 255, 255, 120)), (ta, K(y)))
        rgb = img.convert("RGB")
        ph = self._tl_photo
        if ph is not None and (ph.width(), ph.height()) == rgb.size:
            ph.paste(rgb)
        else:
            ph = self._tl_photo = ImageTk.PhotoImage(rgb)
        cv.create_image(X0, Y0, image=ph, anchor="nw", tags=("live", "tl"))
        for x, y, t, font, fill, anchor in texts:
            cv.create_text(X0 + x, Y0 + y, text=t, font=font, fill=fill, anchor=anchor, tags=("live", "tl"))
        cv.tag_raise("ph")

    def draw_playhead(self):
        cv = self.cv
        cv.delete("ph")
        if self.view != "study" or not self.scan or not self.tl_box:
            return
        k = self.k
        lx = self.lx(self.t)
        if not (0 <= lx <= self.tl_w()):
            return
        x = (self.tl_box[0] + lx) * k
        y0, y1 = self.tl_box[1] * k, (self.tl_box[1] + HUD[0] + HUD[1]) * k
        r = 5 * k
        cv.create_line(x, y0, x, y1, fill=PLAYHEAD, width=max(2, round(2 * k)), tags=("live", "ph"))
        cv.create_polygon(x - r, y0 - 2 * k, x + r, y0 - 2 * k, x, y0 + 5 * k, fill=PLAYHEAD, outline="",
                          tags=("live", "ph"))
