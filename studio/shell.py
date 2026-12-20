"""Honkai Studio's window: one Tk window that holds every mode as a page.

A mode is a tk.Frame that draws itself (launcher look) and offers:
  shell        the Shell (set before __init__ returns, via the constructor argument)
  keys         [(sequence, handler)] bound on the window while the mode is shown
  can_close()  optional: False keeps the window open (e.g. a render is running)
  save()       optional: write its settings before the window closes
  preload      optional class attribute: False = never built ahead of its first visit (see below)
The icon at the top left of every mode's side bar opens the mode switcher (studio.switcher).

Mode changes are meant to feel fluid: once the window is up, a thread imports every mode's modules, then, while
the user is idle, the modes of the switcher's list are built one by one, hidden, and paint themselves once under
the mode on screen. A mode change waits (the old mode still showing) until the new mode has painted, swaps them,
and slides the new mode's panels in from below (a mode lower in the list) or above (CanvasPage.slide_in).
"""
from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for sub in ("BG_Remover", "Card_Maker"):          # their packages: bgremover, cardmaker
    p = str(ROOT / sub)
    if p not in sys.path:
        sys.path.insert(0, p)

from videomaker.theme import set_app_id, style_window   # noqa: E402

from . import switcher                                    # noqa: E402
from .i18n import _                                       # noqa: E402
from .canvaspage import CanvasPage                        # noqa: E402

try:
    from tkinterdnd2 import TkinterDnD
    BaseTk = TkinterDnD.Tk                                # drop pictures on BG Remover
except Exception:
    BaseTk = tk.Tk

from .appearance import STATE                             # noqa: E402  studio.json: last mode (creator.json renamed once)
NIGHT = "#120e30"

# mode -> (module, class, its constructor's arguments after the shell, from switch()'s options)
VIEWS = {
    "video": ("videomaker.launcher", "Recordings", lambda o: (o.get("folder"),)),
    "cutout": ("bgremover.app", "App", lambda o: (o.get("files") or (),)),
    "settings": ("studio.settings", "Settings", lambda o: ()),
    "templates": ("videomaker.tgmode", "TemplateMode", lambda o: ()),
    "library": ("studio.librarypage", "LibraryPage", lambda o: ()),
    "looks": ("studio.lookspage", "LooksPage", lambda o: ()),
    "editor": ("studio.editorpage", "EditorPage", lambda o: ()),
    "study": ("videomaker.studypage", "StudyPage",
              lambda o: (o.get("video"), o.get("preset"), bool(o.get("back")))),
    "musicvideo": ("musicvideo.page", "MusicVideoPage", lambda o: ()),
    "history": ("studio.historypage", "HistoryPage", lambda o: ()),
    "week": ("studio.weekpage", "WeekPage", lambda o: ()),
    "cards": ("cardmaker.app", "CardMaker", lambda o: ()),
}
# what a mode imports only on its first paint (warmed up in the background thread too; no Tk in them)
WARM = {
    "looks": ("scipy.ndimage", "Template_Generator.piltext", "videomaker.slotform"),
    "editor": ("scipy.ndimage", "Template_Generator.piltext", "videomaker.slotform"),
    "templates": ("videomaker.cardstep", "Template_Generator.jsontemplate"),
}
WARM_AFTER_MS = 1200       # after the first mode is up
IDLE_S = 2.0               # no mouse or key for this long: the next mode is built ahead
SHOW_WAIT_MS = 1500        # a mode change waits at most this long for the new mode's first picture
_import_lock = threading.Lock()


def read_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


MIN_W, MIN_H = 1180, 720   # the smallest window the pages are drawn for (logical px), when the screen has room
FRAME_W, FRAME_H = 16, 60  # about what the title bar and borders take at 100 % (scaled by k)


def work_area() -> tuple[int, int] | None:
    """The main screen's work area (without the taskbar) in pixels, or None when Windows can't say."""
    try:
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):   # SPI_GETWORKAREA
            w, h = r.right - r.left, r.bottom - r.top
            if w > 0 and h > 0:
                return w, h
    except Exception:
        pass
    return None


def min_size(k: float, sw: int, sh: int, area: tuple[int, int] | None = ...) -> tuple[int, int]:
    """The window's minimum size in pixels: MIN_W × MIN_H scaled, but never bigger than the work area (with the title
    bar and borders), so at 150 % on a 1080p screen the bottom buttons stay above the taskbar."""
    if area is ...:
        area = work_area()
    aw, ah = area or (int(sw * 0.9), int(sh * 0.9))
    return (max(400, min(int(MIN_W * k), aw - int(FRAME_W * k))),
            max(300, min(int(MIN_H * k), ah - int(FRAME_H * k))))


def _first_run() -> bool:
    try:
        from studio import firstrun
        return firstrun.needed()
    except Exception as e:
        print("first run check:", e)
        return False


class Shell(BaseTk):
    def __init__(self, mode: str = "", **opts):
        super().__init__()
        self.title("Honkai Studio")
        self.configure(bg=NIGHT)
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        W, H = min(int(1360 * self.k), int(sw * 0.92)), min(int(840 * self.k), int(sh * 0.88))
        self.geometry(f"{W}x{H}+{(sw - W) // 2}+{max(0, (sh - H) // 2 - 20)}")
        self.minsize(*min_size(self.k, sw, sh))
        style_window(self)
        self.state("zoomed")
        self.views: dict[str, tk.Frame] = {}
        self.active = ""
        self._bound: list[str] = []
        self.flyout: switcher.Flyout | None = None
        self._pending: dict | None = None                 # a mode change waiting for the new mode's first picture
        self._fresh: set[str] = set()                     # built ahead, never shown yet
        self._ahead_tried: set[str] = set()
        self._ahead_painting = None
        self._ahead_times: dict = {}                      # mode -> [build s, first paint s] (built ahead)
        self._warm_times: dict = {}                       # module -> import s (warm-up thread)
        self._warm_done = False
        self._last_input = time.monotonic()
        for seq in ("<Motion>", "<KeyPress>", "<ButtonPress>", "<MouseWheel>"):
            self.bind_all(seq, self._touched, add="+")
        self.protocol("WM_DELETE_WINDOW", self.close)
        switcher.advanced_open()                          # decided once, before Setup writes anything (new user: folded)
        first = not mode and _first_run()
        mode = mode if mode in switcher.MODE_KEYS else read_state().get("mode", "video")
        self.switch("settings" if first else mode if mode in switcher.MODE_KEYS else "video", **opts)
        if first:                                         # Settings › Setup instead of the last mode (studio/firstrun)
            self.views["settings"].show_page("setup")
        self.after(3000, self.round_notice)
        self.after(4000, self.reminders_here)
        self.after(WARM_AFTER_MS, self._start_warm)

    saves_off = False      # an import started (Settings › Update): no mode writes its state over the imported files

    def say(self, message: str):
        """A message in the Notices of the mode on screen (printed when it has none)."""
        view = self.views.get(self.active)
        if view is not None and hasattr(view, "redraw_later"):
            view.message = message
            view.redraw_later()
        else:
            print(message)

    def reminders_here(self):
        """Round reminders that start with Windows from another folder (the previous version's) start from this one
        now (studio/watcher.take_over); said once, when it moves them."""
        try:
            from studio import watcher
            note = watcher.take_over()
        except Exception as e:
            print("reminders:", e)
            return
        if note:
            self.say(note)

    def round_notice(self):
        """Every minute: a new round whose reminder time has come (studio/rounds.py, calendar.json "reminders") asks
        Got it (no more reminders) or Later (again in an hour). Not while the Recorder records. The Recorder's tray menu
        lists the round too (its Windows notification only when no panel can show); Got it in either stops both."""
        try:
            from studio import rounds
            due = [i for i in rounds.pending() if i["due"]]
            if due and not getattr(self, "_asking_round", False) and not rounds.recording():
                self._asking_round = True
                rounds.said([i["key"] for i in due])
                from studio.reminder import RoundReminder

                def answer(ok, keys=[i["key"] for i in due]):
                    self._asking_round = False
                    if ok:
                        rounds.confirm(keys)
                RoundReminder(self, due, rounds.settings()["every_minutes"], answer)
        except Exception as e:
            self._asking_round = False
            print("round notice:", e)
        self.after(60_000, self.round_notice)

    # ------------------------------------------------------------ modes
    @staticmethod
    def mode_class(name: str):
        module, cls, _ = VIEWS[name]
        with _import_lock:                                 # never at the same time as the warm-up thread
            return getattr(importlib.import_module(module), cls)

    def make_view(self, name: str, **opts) -> tk.Frame:
        if name not in VIEWS:
            raise KeyError(name)
        return self.mode_class(name)(self, *VIEWS[name][2](opts))

    def switch(self, name: str, **opts):
        self.close_switcher()
        self._cancel_pending()                     # a mode change still waiting for its picture gives way to this one
        if name == self.active and not opts:
            return
        old = self.views.get(self.active)
        view = self.views.get(name)
        if view is not None and opts and name in self._fresh and not hasattr(view, "reopen"):
            self._drop(name)                       # built ahead without these options: built again with them
            view = None
        if view is None:
            try:
                self.config(cursor="watch")
                self.update_idletasks()
                view = self.views[name] = self.make_view(name, **opts)
            except Exception as e:                 # a mode that can't start must not take the others down
                traceback.print_exc()
                from tkinter import messagebox
                messagebox.showerror("Honkai Studio", _("{mode} could not start:").format(mode=switcher.mode_name(name))
                                     + f"\n\n{e}", parent=self)
                return
            finally:
                self.config(cursor="")
        elif opts:
            hook = getattr(view, "reopen", None)
            if hook:
                hook(**opts)
        self._fresh.discard(name)
        if view is old:                            # the same mode again, with options (reopen did them)
            return self._show(name, view, None, slide=False)
        self._unbind_keys()                        # nothing reaches the old mode while the new one gets ready
        if old is None or not isinstance(view, CanvasPage):
            return self._show(name, view, old, slide=False)
        # the new mode paints itself under the one on screen (unseen), then they swap: no empty frame between
        view.place(x=0, y=0, relwidth=1, relheight=1)
        view.lower(old)
        self.update_idletasks()                    # its real size now, before a repaint it has queued runs
        pd = self._pending = {"name": name, "view": view, "old": old, "shown": False, "job": None}
        show = getattr(view, "on_show", None)
        if show:
            pd["shown"] = True
            show()
        view._after_present = lambda: self.after_idle(lambda: self._show_pending(view))
        again = getattr(view, "redraw_later", None)        # a fresh picture (e.g. the backdrop changed meanwhile)
        if again:
            again()
        pd["job"] = self.after(SHOW_WAIT_MS, lambda: self._show_pending(view))

    def _show_pending(self, view):
        pd = self._pending
        if pd is None or pd["view"] is not view:
            return
        self._pending = None
        if pd["job"]:
            self.after_cancel(pd["job"])
        view.__dict__.pop("_after_present", None)
        self._show(pd["name"], view, pd["old"], slide=True, shown=pd["shown"])

    def _cancel_pending(self):
        pd, self._pending = self._pending, None
        if pd is None:
            return
        view = pd["view"]
        if pd["job"]:
            self.after_cancel(pd["job"])
        view.__dict__.pop("_after_present", None)
        try:
            view.place_forget()
        except tk.TclError:
            pass
        if pd["shown"]:
            hide = getattr(view, "on_hide", None)
            if hide:
                hide()
        cur = self.views.get(self.active)
        if cur is not None:
            self._bind_keys(cur)

    def _show(self, name: str, view, old, slide: bool, shown: bool = False):
        if old is not None and old is not view:
            end = getattr(old, "end_slide", None)
            if end:
                end()
            old.place_forget()
            hide = getattr(old, "on_hide", None)
            if hide:
                hide()
        view.place(x=0, y=0, relwidth=1, relheight=1)
        view.lift()
        prev, self.active = self.active, name
        self._bind_keys(view)
        self.title(f"Honkai Studio · {switcher.mode_name(name)}")
        if not shown:
            show = getattr(view, "on_show", None)
            if show:
                show()
        if not slide:
            again = getattr(view, "redraw_later", None)       # e.g. the backdrop changed in Settings meanwhile
            if again:
                view.after(30, again)
        else:
            self.update_idletasks()                          # drawn now, in the same breath as the old one went
            go = getattr(view, "slide_in", None)
            if go and prev in switcher.MODE_KEYS:
                order = switcher.MODE_KEYS
                go(1 if order.index(name) > order.index(prev) else -1)
        try:
            STATE.write_text(json.dumps({**read_state(), "mode": name}, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _unbind_keys(self):
        for seq in self._bound:
            self.unbind(seq)
        self._bound = []

    def _bind_keys(self, view):
        self._unbind_keys()
        for seq, fn in getattr(view, "keys", []):
            self.bind(seq, fn)
            self._bound.append(seq)

    def _drop(self, name: str):
        view = self.views.pop(name, None)
        self._fresh.discard(name)
        if view is not None:
            try:
                view.destroy()
            except tk.TclError:
                pass

    # ------------------------------------------------------------ building modes ahead
    def _touched(self, e=None):
        self._last_input = time.monotonic()

    def _ahead_list(self) -> list[str]:
        """The modes of the switcher's list (the Advanced ones only when unfolded), not built yet."""
        names = [*switcher.SIMPLE, *(switcher.ADVANCED if switcher.advanced_open() else ()), "settings"]
        return [n for n in names if n in VIEWS and n not in self.views and n not in self._ahead_tried]

    def _warm(self):
        """Background thread: import every mode's modules (and what they import on their first paint), so a
        first visit or a build ahead doesn't wait for them. Imports only: no Tk here."""
        first = self._ahead_list()
        names = first + [n for n in VIEWS if n not in first]
        for n in names:
            for module in (VIEWS[n][0], *WARM.get(n, ())):
                if module in sys.modules:
                    continue
                t = time.perf_counter()
                try:
                    with _import_lock:
                        importlib.import_module(module)
                except Exception as e:
                    print(f"warm-up: {module}: {e}")
                self._warm_times[module] = time.perf_counter() - t
        self._warm_done = True

    def _start_warm(self):
        threading.Thread(target=self._warm, daemon=True, name="warm-up").start()
        self.after(500, self._build_ahead)

    def _build_ahead(self):
        """One mode at a time, on the window's thread, only while the user is idle: built hidden, then painted
        once under the mode on screen (unseen) so its first visit shows at once."""
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        if not self._warm_done or self._pending is not None or self._ahead_painting is not None:
            wait = 0.3
        else:
            wait = max(0.0, IDLE_S - (time.monotonic() - self._last_input))
        if wait:
            return self.after(int(wait * 1000) + 50, self._build_ahead)
        todo = self._ahead_list()
        if not todo:
            self._ahead_idle = True                # relanguage() starts it again
            return
        name = todo[0]
        self._ahead_tried.add(name)
        try:
            cls = self.mode_class(name)
            if not getattr(cls, "preload", True):
                return self.after(50, self._build_ahead)
            t = time.perf_counter()
            view = self.make_view(name)
        except Exception:                          # shown again (with its error) when the user opens it
            print(f"Building {name} ahead failed (it will be tried again when opened):")
            traceback.print_exc()
            return self.after(50, self._build_ahead)
        self.views[name] = view
        self._fresh.add(name)
        self._ahead_times[name] = [time.perf_counter() - t, None]
        cur = self.views.get(self.active)
        if cur is None or not isinstance(view, CanvasPage) or not hasattr(view, "redraw_later"):
            return self.after(300, self._build_ahead)
        view.place(x=0, y=0, relwidth=1, relheight=1)
        view.lower(cur)
        self.update_idletasks()
        self._ahead_painting = (name, time.perf_counter())
        view._after_present = lambda: self.after_idle(lambda: self._painted_ahead(name))
        view.redraw_later()
        self.after(5000, lambda: self._painted_ahead(name))

    def _painted_ahead(self, name: str):
        if self._ahead_painting is None or self._ahead_painting[0] != name:
            return
        self._ahead_times[name][1] = time.perf_counter() - self._ahead_painting[1]
        self._ahead_painting = None
        view = self.views.get(name)
        if view is not None:
            view.__dict__.pop("_after_present", None)
            pd = self._pending
            if name != self.active and (pd is None or pd["view"] is not view):
                try:
                    view.place_forget()
                except tk.TclError:
                    pass
        self.after(300, self._build_ahead)

    # ------------------------------------------------------------ interface language
    def relanguage(self):
        """The interface language changed (Settings › Language, studio.i18n): shown at once, no restart. Canvas
        pages take their text from _() at every repaint, so they only repaint; a mode built ahead and never shown is
        built again (texts it made when it was built); a mode keeping texts of its own (Tk widgets, a message)
        offers relanguage() and is asked instead."""
        pd = self._pending
        for name in list(self._fresh):
            if name != self.active and (pd is None or pd["name"] != name) and \
                    (self._ahead_painting is None or self._ahead_painting[0] != name):
                self._drop(name)
                self._ahead_tried.discard(name)
        for v in list(self.views.values()):
            hook = getattr(v, "relanguage", None) or getattr(v, "redraw_later", None)
            if hook:
                try:
                    hook()
                except Exception:
                    traceback.print_exc()
        if self.active:
            self.title(f"Honkai Studio · {switcher.mode_name(self.active)}")
        self.close_switcher()
        if getattr(self, "_ahead_idle", False):
            self._ahead_idle = False
            self.after(500, self._build_ahead)

    # ------------------------------------------------------------ switcher
    def open_switcher(self, view):
        if self.flyout is not None:
            return self.close_switcher()
        self.flyout = switcher.Flyout(self, view)

    def close_switcher(self):
        if self.flyout is not None:
            try:
                self.flyout.destroy()
            except tk.TclError:
                pass
            self.flyout = None
            v = self.views.get(self.active)
            if v is not None and hasattr(v, "redraw_later"):
                v.redraw_later()

    def run_tool(self, name: str):
        """Recorder (tray app) and Template Generator (GIMP's Python) stay separate programs."""
        self.close_switcher()
        view = self.views.get(self.active)
        say = (lambda m: (setattr(view, "message", m), view.redraw_later())) if view is not None else print
        try:
            if name == "recorder":
                d = ROOT / "Recorder"
                pyw = d / ".venv" / "Scripts" / "pythonw.exe"
                if getattr(self, "_recorder_setup", None) is not None:
                    return say(_("Recorder setup is still running: see its window."))
                if not pyw.exists() or (d / ".venv" / "setup_failed.txt").exists():   # setup.bat writes it on failure
                    self._recorder_setup = subprocess.Popen(["cmd", "/c", "call", str(d / "setup.bat")], cwd=str(d),
                                                            creationflags=subprocess.CREATE_NEW_CONSOLE)
                    self.after(1000, self._recorder_setup_wait)
                    return say(_("Recorder: first run, setting it up in its own window…"))
                subprocess.Popen([str(pyw), str(d / "app.py")], cwd=str(d))
                try:
                    from studio import recorderkeys as rk
                    keys = rk.label(rk.hotkeys().get("save_replay", ""))
                except Exception:
                    keys = _("its hotkey")
                say(_("Recorder started: it waits in the tray ({keys} saves the last moments; "
                      "Settings › Recorder changes the keys).").format(keys=keys))
            elif name == "templates":
                d = ROOT / "Template_Generator"
                os.startfile(d / "Template Generator.bat")
                say(_("Opening the Template Generator (GIMP)…"))
        except OSError as e:
            say(_("Could not start it: {error}").format(error=e))

    def _recorder_setup_wait(self):
        """Recorder\\setup.bat's window closed: start the Recorder, or say that the setup failed."""
        p = getattr(self, "_recorder_setup", None)
        if p is None:
            return
        if p.poll() is None:
            self.after(1000, self._recorder_setup_wait)
            return
        self._recorder_setup = None
        d = ROOT / "Recorder"
        if (d / ".venv" / "Scripts" / "pythonw.exe").exists() and not (d / ".venv" / "setup_failed.txt").exists():
            return self.run_tool("recorder")
        print(f"Recorder setup failed (exit code {p.returncode})")
        view = self.views.get(self.active)
        if view is not None and hasattr(view, "redraw_later"):
            view.message = _("⚠ Recorder setup failed: its window said why. Click Recorder to try again.")
            view.redraw_later()

    # ------------------------------------------------------------ closing
    def close(self):
        shown = [v for n, v in self.views.items() if n not in self._fresh]    # built ahead, never opened: nothing to keep
        for v in shown:
            ok = getattr(v, "can_close", None)
            if ok and not ok():
                return
        for v in shown if not self.saves_off else ():
            save = getattr(v, "save", None)
            if save:
                try:
                    save()
                except Exception:
                    pass
        self.destroy()


def run(mode: str = "", **opts):
    from studio import errorlog
    errorlog.install()                                    # main.py did it already: harmless again (log + error boxes)
    set_app_id()
    try:   # sharp on scaled screens (125 %, 150 %…): the layout is scaled by hand (Paint)
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    from studio.watcher import SHELL_MUTEX, hold
    hold(SHELL_MUTEX)                                     # the background watcher stays quiet while the window is open
    Shell(mode, **opts).mainloop()
