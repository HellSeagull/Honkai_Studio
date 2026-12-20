"""The new-round watcher: Honkai Studio's reminders without its window, started with Windows.

  pythonw main.py --reminders      run it (one at a time; no window until a round needs a reminder)

Every minute it asks studio/rounds.py for rounds whose reminder is due and shows the same RoundReminder panel as the
app, centred on the screen. While the Honkai Studio window is open it stays quiet: the window reminds itself.
"Start with Windows" (This week → Edit calendar → Reminders) adds / removes it in the user's Run key
(HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run): no service, no admin rights; Task Manager → Startup apps lists it.

After an update (a new folder), take_over() moves it here: the Run entry gets this folder's command(), and a watcher
still running from another folder is asked to quit (QUIT_EVENT; watchers from 1.2.0 and older don't listen: they stop
at the next sign-out). The running watcher writes INFO (its process id and folder) so the app can tell whose it is.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Honkai Studio reminders"
OLD_RUN_NAMES = ("Honkai Creator reminders",)   # set before the rename: still counts, removed when changed
from studio.rounds import SHELL_MUTEX, WATCHER_MUTEX   # noqa: E402 (shared with the Recorder)
from studio.i18n import _                     # noqa: E402
QUIT_EVENT = "HonkaiStudio.RemindersQuit"     # set by another folder's app: the running watcher quits
INFO = Path(tempfile.gettempdir()) / "Honkai Studio reminders.json"   # the running watcher: {"pid", "folder"}
WAIT_S = 10                                   # a watcher started while another one quits waits this long for it
_held = []                                    # mutex handles kept for the life of the process


# ------------------------------------------------------------ one instance / is the window open
def hold(name: str) -> bool:
    """Create the named mutex; False when another process holds it already."""
    try:
        k = ctypes.windll.kernel32
        h = k.CreateMutexW(None, False, name)
        if not h:
            return True
        if k.GetLastError() == 183:           # ERROR_ALREADY_EXISTS
            k.CloseHandle(h)
            return False
        _held.append(h)
    except Exception:
        pass
    return True


def exists(name: str) -> bool:
    try:
        k = ctypes.windll.kernel32
        h = k.OpenMutexW(0x00100000, False, name)   # SYNCHRONIZE
        if h:
            k.CloseHandle(h)
            return True
    except Exception:
        pass
    return False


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


def _same(a, b) -> bool:
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def running_folder() -> str | None:
    """The folder of the watcher running now (from INFO), or None (none running, or one that doesn't say)."""
    if not exists(WATCHER_MUTEX):
        return None
    try:
        info = json.loads(INFO.read_text(encoding="utf-8"))
        if _alive(info["pid"]):
            return str(info["folder"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def ask_quit() -> bool:
    """Ask the running watcher to quit (QUIT_EVENT). False when none listens (an older watcher, or none)."""
    try:
        k = ctypes.windll.kernel32
        h = k.OpenEventW(0x0002, False, QUIT_EVENT)   # EVENT_MODIFY_STATE
        if not h:
            return False
        k.SetEvent(h)
        k.CloseHandle(h)
        return True
    except Exception:
        return False


def start():
    """Start this folder's watcher now (it waits a few seconds when another one is quitting)."""
    subprocess.Popen([str(pythonw()), str(ROOT / "main.py"), "--reminders"], cwd=str(ROOT))


# ------------------------------------------------------------ start with Windows
def pythonw() -> Path:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    if w.exists():
        return w
    venv = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    return venv if venv.exists() else exe


def command() -> str:
    return f'"{pythonw()}" "{ROOT / "main.py"}" --reminders'


def run_value() -> str | None:
    """The command of the Run entry (the old name's too), or None when reminders don't start with Windows."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            for name in (RUN_NAME, *OLD_RUN_NAMES):
                try:
                    return str(winreg.QueryValueEx(k, name)[0])
                except OSError:
                    pass
    except OSError:
        pass
    return None


def points_here() -> bool:
    """The Run entry starts this folder's watcher (under its current name)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            value = str(winreg.QueryValueEx(k, RUN_NAME)[0])
    except OSError:
        return False
    return value.strip().lower() == command().lower()


def with_windows() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            for name in (RUN_NAME, *OLD_RUN_NAMES):
                try:
                    winreg.QueryValueEx(k, name)
                    return True
                except OSError:
                    pass
        return False
    except OSError:
        return False


def set_with_windows(on: bool) -> str:
    """Add or remove the Run entry; when turned on, this folder's watcher also starts now (see _start_here, returned)."""
    _write_run(on)
    return _start_here() if on else ""


def _write_run(on: bool):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        for name in OLD_RUN_NAMES:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


def _start_here() -> str:
    """This folder's watcher runs, or will: "here" (it ran already or was started), "asked" (another folder's was
    asked to quit and ours started: it waits for it), "other" (another one runs that doesn't listen: a watcher of
    1.2.0 or older, it stops at the next sign-out)."""
    if not exists(WATCHER_MUTEX):
        start()
        return "here"
    folder = running_folder()
    if folder is not None and _same(folder, ROOT):
        return "here"
    if ask_quit():
        start()
        return "asked"
    return "other"


def take_over() -> str:
    """Reminders that start with Windows start from this folder: called when the app starts and after an import.
    A Run entry with another folder's command (the previous version's) is rewritten to this folder's, and a watcher
    running from another folder is asked to quit. Returns what to tell the user (translated), "" when nothing changed."""
    current = run_value()
    if current is None:
        return ""                                     # reminders don't start with Windows
    moved = not points_here()
    was = running_folder()                            # (None: none runs, or one that doesn't say whose it is)
    if not moved and (was is None or _same(was, ROOT)):
        return ""
    if moved:
        _write_run(True)
    state = _start_here()
    old = was or _folder_of(current) or _("your previous Honkai Studio folder")
    if state == "other":
        return _("Round reminders now start with Windows from this folder. The ones running now come from {folder}: "
                 "they stop when you sign out of Windows (or end them in Task Manager › pythonw.exe).").format(folder=old)
    if not moved:
        return _("Round reminders: the ones running from {folder} were closed; this folder's run now.").format(
            folder=old)
    if _same(_folder_of(current) or "", ROOT):
        return ""                                     # this folder's, under the name before the rename
    return _("Round reminders now start with Windows from this folder (they started from {folder}).").format(
        folder=_folder_of(current) or _("your previous Honkai Studio folder"))


def _folder_of(cmd: str) -> str:
    """The app folder in a Run command ("…pythonw.exe" "<folder>\\main.py" --reminders), or ""."""
    parts = [p for p in cmd.split('"') if p.strip()]
    for p in parts:
        if p.lower().endswith("main.py"):
            return str(Path(p).parent)
    return ""


# ------------------------------------------------------------ the watcher
def quit_event_here():
    """Our QUIT_EVENT handle (manual reset), not signalled. Called only once WATCHER_MUTEX is ours: the watcher
    that was asked to quit has let go of the mutex, but its handle (or the asking app's) can keep the event alive and
    still set; a new watcher opening it then would quit at once. So when it already existed it is reset here."""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)   # its own copy: argtypes don't touch windll's
        k32.CreateEventW.restype = ctypes.c_void_p
        k32.CreateEventW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
        k32.ResetEvent.argtypes = (ctypes.c_void_p,)
        h = k32.CreateEventW(None, True, False, QUIT_EVENT)
        if not h:
            return None
        if ctypes.get_last_error() == 183:            # ERROR_ALREADY_EXISTS: maybe still set for the one before
            k32.ResetEvent(h)
        return h
    except Exception:
        return None


def run():
    end = time.monotonic() + WAIT_S
    while not hold(WATCHER_MUTEX):             # another one runs: already watching, or quitting (take_over)
        if time.monotonic() > end:
            return
        time.sleep(0.5)
    try:
        INFO.write_text(json.dumps({"pid": os.getpid(), "folder": str(ROOT)}), encoding="utf-8")
    except OSError:
        pass
    quit_event = quit_event_here()
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    from videomaker.theme import set_app_id
    set_app_id()
    root = tk.Tk()
    root.withdraw()
    root.title("Honkai Studio reminders")
    root.k = max(1.0, root.winfo_fpixels("1i") / 96)
    asking = [False]

    def check():
        try:
            from studio import rounds
            if not asking[0] and not exists(SHELL_MUTEX) and not rounds.recording():
                due = [i for i in rounds.pending() if i["due"]]
                if due:
                    asking[0] = True
                    keys = [i["key"] for i in due]
                    rounds.said(keys)
                    from studio.reminder import RoundReminder

                    def answer(ok):
                        asking[0] = False
                        if ok:
                            rounds.confirm(keys)
                    RoundReminder(root, due, rounds.settings()["every_minutes"], answer)
        except Exception as e:
            asking[0] = False
            print("round watcher:", e)
        root.after(60_000, check)

    def quit_asked():
        try:
            if quit_event and ctypes.windll.kernel32.WaitForSingleObject(ctypes.c_void_p(quit_event), 0) == 0:
                return root.destroy()          # another folder's app takes over (take_over)
        except Exception:
            pass
        root.after(2_000, quit_asked)

    root.after(5_000, check)
    root.after(2_000, quit_asked)
    try:
        root.mainloop()
    finally:
        try:
            if json.loads(INFO.read_text(encoding="utf-8")).get("pid") == os.getpid():
                INFO.unlink()
        except (OSError, ValueError, AttributeError):
            pass
