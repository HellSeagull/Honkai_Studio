"""Honkai Recorder - lightweight ShadowPlay-style recorder (instant replay + manual recording).

Runs in the system tray. Default hotkeys:
  Alt+F10        save the last N seconds (instant replay)
  Alt+F9         start / stop recording
  Alt+Shift+F10  turn instant replay on / off
Change them in Honkai Studio (Settings > Recorder): a running Recorder picks the new keys up within a few seconds.
"""
import ctypes
import json
import logging
import os
import subprocess
import sys
import threading

from pathlib import Path

import pystray
from PIL import Image, ImageDraw

import config
from config import APP_DIR, CONFIG_PATH, load_config
from hotkeys import HotkeyManager
from lang import _
from recorder import CaptureEngine, find_ffmpeg

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    handlers=[logging.FileHandler(APP_DIR / "app.log", encoding="utf-8"), logging.StreamHandler()],
)
log = logging.getLogger("app")


APP_NAME = "Honkai Recorder"
RECORDING_MUTEX = "HonkaiRecorder.Recording"      # same name as studio/rounds.py
ICON_PNG = APP_DIR / "assets" / "icon_rounded.png"


def make_icon(color: str | None) -> Image.Image:
    """App picture with a status dot in the corner (none = idle)."""
    try:
        img = Image.open(ICON_PNG).convert("RGBA").resize((64, 64), Image.LANCZOS)
    except OSError:
        img = Image.new("RGBA", (64, 64), (32, 32, 36, 255))
    if color:
        d = ImageDraw.Draw(img)
        d.ellipse((38, 38, 63, 63), fill=(20, 20, 20, 255))
        d.ellipse((42, 42, 59, 59), fill=color)
    return img


ICONS = {"idle": make_icon(None), "replay": make_icon("#76b900"), "rec": make_icon("#e02424"),
         "saved": make_icon("#2f8cff")}


class App:
    def __init__(self):
        self.cfg = load_config()
        if config.CONFIG_ERROR:
            ctypes.windll.user32.MessageBoxW(
                None, _("config.json has an error and was ignored (default settings are used):\n\n{error}\n\n"
                        "Common causes: a comma after the last setting, a missing comma between settings, "
                        "or a missing quote.").format(error=config.CONFIG_ERROR),
                APP_NAME, 0x30)
        ffmpeg = find_ffmpeg(self.cfg)
        if not ffmpeg:
            ctypes.windll.user32.MessageBoxW(
                None, _("ffmpeg.exe was not found.\n\nInstall it with:\n  winget install Gyan.FFmpeg\n"
                        "or put it in {folder}, or set ffmpeg_path in config.json.").format(
                    folder=APP_DIR / "ffmpeg" / "bin"),
                APP_NAME, 0x10)
            sys.exit(1)
        log.info("Using ffmpeg: %s", ffmpeg)

        self.rounds_pending: list = []
        self.icon = pystray.Icon("HonkaiRecorder", ICONS["idle"], APP_NAME, self._menu())
        self.engine = CaptureEngine(self.cfg, ffmpeg, self.notify, self.refresh)
        self.engine.on_saved = self.flash_saved
        self.hotkeys = self._hotkey_manager()

    def _hotkey_manager(self) -> HotkeyManager:
        hk = self.cfg["hotkeys"]
        return HotkeyManager({
            "save_replay": (hk["save_replay"], self.engine.save_replay),
            "toggle_record": (hk["toggle_record"], self.engine.toggle_record),
            "toggle_replay": (hk["toggle_replay"], self.engine.toggle_replay),
        }, on_error=lambda m: self.notify(_("Hotkey problem"), m, error=True))

    def hotkey_watch(self):
        """Every 2 s: hotkeys changed in config.json (Honkai Studio's Settings > Recorder) are registered again,
        no restart needed. Only the hotkeys: other settings still apply at the next start."""
        import time

        def stamp():
            try:
                st = CONFIG_PATH.stat()
                return st.st_mtime_ns, st.st_size
            except OSError:
                return None
        last = stamp()
        while True:
            time.sleep(2)
            now = stamp()
            if now == last:
                continue
            last = now
            try:
                user = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig")).get("hotkeys") or {}
            except (OSError, ValueError):
                continue
            hk = {**config.DEFAULTS["hotkeys"], **{k: str(v) for k, v in user.items() if k in config.DEFAULTS["hotkeys"]}}
            if hk == self.cfg["hotkeys"]:
                continue
            log.info("Hotkeys changed in config.json: %s", hk)
            old = self.hotkeys
            old.stop()
            old.join(3)
            self.cfg["hotkeys"].clear()            # the same dict: the tray menu reads it
            self.cfg["hotkeys"].update(hk)
            self.hotkeys = self._hotkey_manager()
            self.hotkeys.start()
            try:
                self.icon.update_menu()
            except Exception:
                pass

    def _menu(self):
        hk = self.cfg["hotkeys"]
        item = pystray.MenuItem
        return pystray.Menu(
            item(lambda i: _("Instant Replay ({keys})").format(keys=hk['toggle_replay'].upper()),
                 lambda: threading.Thread(target=self.engine.toggle_replay, daemon=True).start(),
                 checked=lambda i: self.engine.replay_on),
            item(lambda i: _("Save replay ({keys})").format(keys=hk['save_replay'].upper()),
                 lambda: threading.Thread(target=self.engine.save_replay, daemon=True).start(),
                 enabled=lambda i: self.engine.replay_on),
            item(lambda i: (_("Stop recording ({keys})") if self.engine.recording else _("Start recording ({keys})"))
                 .format(keys=hk['toggle_record'].upper()),
                 lambda: threading.Thread(target=self.engine.toggle_record, daemon=True).start()),
            pystray.Menu.SEPARATOR,
            item(lambda i: _("✓ Got it: new round of {list}").format(
                     list=", ".join(r["label"] for r in self.rounds_pending)),
                 self.confirm_rounds, visible=lambda i: bool(self.rounds_pending)),
            item(lambda i: _("Open Recordings (Video Maker)"), self.open_recordings, default=True),
            item(lambda i: _("Open videos folder"), self.open_folder),
            item(lambda i: _("Settings (config.json)"), lambda: os.startfile(CONFIG_PATH)),
            item(lambda i: _("Open log"), lambda: os.startfile(APP_DIR / "app.log")),
            pystray.Menu.SEPARATOR,
            item(lambda i: _("Quit"), self.quit),
        )

    def open_recordings(self):
        """Video Maker's Recordings window on the folder of the last game recorded (double-click the tray
        icon does the same)."""
        vm = Path(self.cfg.get("video_maker_dir", ""))
        main = vm / "main.py"
        pyw = vm / ".venv" / "Scripts" / "pythonw.exe"
        if not main.exists() or not pyw.exists():
            self.notify(_("Honkai Studio not found"),
                        _("Set video_maker_dir in config.json (now: {folder})").format(folder=vm), error=True)
            return
        folder = self.engine.last_folder or ""
        subprocess.Popen([str(pyw), str(main), "--inbox"] + ([str(folder)] if folder else []), cwd=str(vm))

    def open_folder(self):
        self.engine._reload_output_dir()
        path = self.cfg["output_dir"]
        os.makedirs(path, exist_ok=True)
        subprocess.Popen(["explorer", path])

    def notify(self, title: str, message: str, error: bool = False):
        """Windows pop-ups appear on screen and would be captured in the video, so only
        errors are shown unless "notifications" is turned on in config.json."""
        (log.warning if error else log.info)("%s: %s", title, message)
        if error or self.cfg["notifications"]:
            try:
                self.icon.notify(message or " ", title)
            except Exception:
                log.exception("Windows notification failed (%s)", title)

    def flash_saved(self):
        """Silent confirmation: the tray dot turns blue for 2 seconds."""
        self.icon.icon = ICONS["saved"]
        threading.Timer(2.0, self.refresh).start()

    def _hold_recording_mutex(self, on: bool):
        """While recording, a named mutex tells Honkai Studio (window and background watcher) not to show its
        New round panel: it would be in the video (studio/rounds.py RECORDING_MUTEX)."""
        k = ctypes.windll.kernel32
        h = getattr(self, "_rec_mutex", None)
        if on and not h:
            self._rec_mutex = k.CreateMutexW(None, False, RECORDING_MUTEX)
        elif not on and h:
            k.CloseHandle(h)
            self._rec_mutex = None

    def refresh(self):
        e = self.engine
        try:
            self._hold_recording_mutex(e.recording)
        except Exception:
            log.exception("recording mutex")
        state = "rec" if e.recording else "replay" if e.replay_on else "idle"
        self.icon.icon = ICONS[state]
        self.icon.title = {"rec": _("{app} - recording"), "replay": _("{app} - instant replay on"),
                           "idle": _("{app} - idle")}[state].format(app=APP_NAME)
        self.icon.update_menu()

    def _setup(self, icon):
        icon.visible = True
        self.hotkeys.start()
        if self.cfg["replay_enabled_on_start"]:
            threading.Thread(target=self.engine.set_replay, args=(True,), daemon=True).start()
        threading.Thread(target=self.round_watch, daemon=True).start()
        threading.Thread(target=self.hotkey_watch, daemon=True, name="hotkey-watch").start()

    def round_watch(self):
        """Every minute (and right after the PC wakes up): a new round (Honkai Studio's calendar.json) whose reminder
        time has come (30 min after it starts) is listed in the tray menu ("Got it") until it is confirmed.
        The reminder itself is Honkai Studio's New round panel (its window or its background watcher,
        studio/watcher.py); only when neither runs does the Recorder fall back to a Windows notification, again
        every hour. Not while recording: it would be in the video."""
        import time
        try:
            sys.path.insert(0, str(APP_DIR.parent))
            from studio import rounds
        except Exception:
            log.exception("round reminders off")
            return
        self._rounds = rounds
        while True:
            try:
                items = rounds.pending()
                if [i["key"] for i in items] != [i["key"] for i in self.rounds_pending]:
                    self.rounds_pending = items
                    self.icon.update_menu()
                due = [i for i in items if i["due"]]
                if due and not self.engine.recording and not rounds.panel_running():
                    # fallback: no Honkai Studio window / watcher to show the New round panel
                    log.info("new round reminder (Windows notification, Honkai Studio not running): %s",
                             rounds.describe(due))
                    try:
                        self.icon.notify(_("Time to record! Right-click the tray icon → Got it to stop these "
                                           "reminders."), _("New round: {list}").format(list=rounds.describe(due)))
                    except Exception:
                        log.exception("round reminder: Windows notification failed")
                    rounds.said([i["key"] for i in due])
            except Exception:
                log.exception("round check")
            time.sleep(60)

    def confirm_rounds(self):
        if getattr(self, "_rounds", None) and self.rounds_pending:
            self._rounds.confirm([i["key"] for i in self.rounds_pending])
            self.rounds_pending = []
            self.icon.update_menu()

    def quit(self):
        log.info("Quitting")
        self.hotkeys.stop()
        self.engine.shutdown()
        self.icon.stop()

    def run(self):
        self.icon.run(setup=self._setup)


# The running Recorder's process id and folder, for a second one started from another folder (after an update) to
# say which copy runs. In the temp folder: every copy of the Recorder looks in the same place.
RUNNING_INFO = Path(os.environ.get("TEMP") or os.environ.get("TMP") or APP_DIR) / "Honkai Recorder.json"


def _alive(pid) -> bool:
    try:
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259        # STILL_ACTIVE
    except Exception:
        return False


def running_folder() -> str | None:
    """The folder of the Recorder running now, when it wrote RUNNING_INFO (Recorders of 1.2.0 and older don't)."""
    try:
        info = json.loads(RUNNING_INFO.read_text(encoding="utf-8"))
        if _alive(info["pid"]):
            return str(info["folder"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def already_running_text() -> str:
    folder = running_folder()
    if folder is None:
        return _("{app} is already running (see the tray), maybe the copy from your previous Honkai Studio folder: "
                 "right-click its tray icon › Quit, then start this one again.").format(app=APP_NAME)
    if os.path.normcase(os.path.normpath(folder)) == os.path.normcase(os.path.normpath(str(APP_DIR))):
        return _("{app} is already running (see the tray).").format(app=APP_NAME)
    return _("{app} is already running from another folder: {folder}. Right-click its tray icon › Quit, then start "
             "this one again.").format(app=APP_NAME, folder=folder)


def write_running_info():
    try:
        RUNNING_INFO.write_text(json.dumps({"pid": os.getpid(), "folder": str(APP_DIR)}), encoding="utf-8")
    except OSError:
        log.warning("could not write %s", RUNNING_INFO)


if __name__ == "__main__":
    # single instance
    ctypes.windll.kernel32.CreateMutexW(None, False, "ReplayRecorder_single_instance")
    if ctypes.windll.kernel32.GetLastError() == 183:
        ctypes.windll.user32.MessageBoxW(None, already_running_text(), APP_NAME, 0x40)
        sys.exit(0)
    write_running_info()
    App().run()
