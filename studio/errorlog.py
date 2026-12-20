"""Errors never vanish: a log file, and a short message box when something fails.

    from studio import errorlog
    errorlog.install()            # first thing in main.py, before the heavy imports

Honkai Studio runs under pythonw.exe: no console, so print() and traceback.print_exc() would write nowhere.
install():
  - writes logs/honkai_studio.log (at the repo root, git-ignored). Two Honkai Studio windows may share it: it is
    only appended to, never renamed while open. At start, a log over 1 MB becomes .log.1 (skipped when another
    window has it open: Windows refuses the rename, and the next start does it); a session stops writing past 16 MB,
  - under pythonw (no console), sends sys.stdout / sys.stderr to that log, so every print_exc() lands there. A log
    that can't be written (disk full, read-only folder) is dropped silently: logging never raises into the app and
    never loops (logging.raiseExceptions off, and a write to the log stream from inside itself is dropped),
  - sys.excepthook: an uncaught error (a crash at startup too, before any Tk window) is logged and, without a
    console, shown in a Windows message box (ctypes: no Tk needed),
  - threading.excepthook: a background thread's uncaught error is logged,
  - tkinter.Tk.report_callback_exception (every Tk window, the shell's too): an error in a click / after()
    callback is logged and shown in a message box; the window keeps running. The same error is shown once.
Standard library only: it must work when the app's own imports are what fails.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "logs"
LOG_NAME = "honkai_studio.log"
MAX_BYTES = 1 << 20                   # at start, a bigger log becomes .log.1
SESSION_LIMIT = 16 * MAX_BYTES        # past this size the log isn't written to (a repeating error)
TITLE = "Honkai Studio"

log = logging.getLogger("honkai_studio")
log_path: Path | None = None
windowed = False                      # no console (pythonw): errors are shown in a message box
_shown: set[str] = set()              # errors already shown in a box this session (a redraw loop would repeat it)
_box_open = False


def N_(text: str) -> str:            # marks a text for tools/i18n_check.py; translated where shown (_tr)
    return text


STOPPED = N_("Honkai Studio stopped because of an error:\n\n{error}\n\nThe details are in {log}")
CALLBACK = N_("Something went wrong:\n\n{error}\n\nHonkai Studio keeps running. The details are in {log}")
NO_LOG = N_("(no log file: the logs folder could not be written)")


def _tr(text: str) -> str:
    try:
        from studio.i18n import _
        return _(text)
    except Exception:                 # the app's own imports may be what failed
        return text


def _open_append(path: str, encoding: str | None, errors: str | None):
    """Windows: the file opened with append rights only (FILE_APPEND_DATA), so each write lands whole at its end even
    when another window writes to it too (Python's "a" mode seeks then writes: two processes overwrite each other).
    Shared for reading and writing, not for deleting: a rename while it is open fails (see _rotate)."""
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    FILE_APPEND_DATA, SHARE_READ_WRITE, OPEN_ALWAYS, NORMAL = 0x4, 0x1 | 0x2, 4, 0x80
    h = k32.CreateFileW(path, FILE_APPEND_DATA, SHARE_READ_WRITE, None, OPEN_ALWAYS, NORMAL, None)
    if h is None or h == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(h, os.O_WRONLY)
    except OSError:
        k32.CloseHandle(h)
        raise
    return open(fd, "a", encoding=encoding, errors=errors)


class _LogFile(logging.FileHandler):
    """Appends only (no rename while running: another window may have the file open). Past SESSION_LIMIT it stops.
    Never raises: a file that can't be opened or written goes to handleError (silent when windowed)."""
    _honkai = True

    def _open(self):
        if os.name == "nt":
            try:
                return _open_append(self.baseFilename, self.encoding, self.errors)
            except (OSError, AttributeError):
                pass
        return super()._open()

    def emit(self, record):
        try:
            if self.stream is not None and os.fstat(self.stream.fileno()).st_size > SESSION_LIMIT:
                return
            super().emit(record)              # (FileHandler opens the file outside its own try)
        except RecursionError:
            pass
        except Exception:
            self.handleError(record)


def _rotate(path: Path):
    """At start: a log over MAX_BYTES becomes .log.1. Another window holding it open makes the rename fail: kept."""
    try:
        if path.stat().st_size > MAX_BYTES:
            os.replace(path, path.with_name(path.name + ".1"))
    except OSError:
        pass


_inside = threading.local()           # a _LogStream.write running in this thread (a failing log writing to stderr)


class _LogStream:
    """sys.stdout / sys.stderr under pythonw: whole lines go to the log. Never raises, never re-enters itself."""
    encoding = "utf-8"
    errors = "replace"

    def __init__(self, level: int, name: str):
        self.level, self.name, self._buf = level, name, ""
        self._lock = threading.Lock()

    def _emit(self, lines: list[str]):
        for line in lines:
            logging.getLogger(self.name).log(self.level, line)

    def write(self, text) -> int:
        try:
            text = str(text)
        except Exception:
            return 0
        if getattr(_inside, "on", False):     # the log itself failed and wrote here: dropped, no loop
            return len(text)
        _inside.on = True
        try:
            with self._lock:
                self._buf += text
                parts = self._buf.split("\n")
                self._buf = parts.pop()
            self._emit([ln.rstrip("\r") for ln in parts if ln.strip()])
        except Exception:
            pass
        finally:
            _inside.on = False
        return len(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def flush(self):
        if getattr(_inside, "on", False):
            return
        _inside.on = True
        try:
            with self._lock:
                rest, self._buf = self._buf, ""
            if rest.strip():
                self._emit([rest.rstrip("\r")])
        except Exception:
            pass
        finally:
            _inside.on = False

    def isatty(self) -> bool:
        return False

    def reconfigure(self, **_kw):     # the CLI paths call sys.stdout.reconfigure(encoding=…)
        pass

    def fileno(self) -> int:
        raise OSError("no console")


def install(log_dir: str | Path | None = None) -> Path | None:
    """Set it all up (again: harmless). Returns the log file's path, None when it can't be written."""
    global log_path, windowed
    windowed = windowed or sys.stderr is None or isinstance(sys.stderr, _LogStream) \
        or Path(sys.executable).stem.lower() == "pythonw"
    if windowed:
        logging.raiseExceptions = False   # a failing log handler stays silent (its report would go to the log again)
    folder = Path(log_dir) if log_dir else LOG_DIR
    root = logging.getLogger()
    if not any(getattr(h, "_honkai", False) for h in root.handlers):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            _rotate(folder / LOG_NAME)
            h = _LogFile(folder / LOG_NAME, mode="a", encoding="utf-8", delay=True)
            h.setFormatter(logging.Formatter("%(asctime)s %(process)d %(levelname)s %(name)s: %(message)s"))
            root.addHandler(h)                    # other libraries: their warnings and errors only (root default)
            for name in ("honkai_studio", "stdout", "stderr"):
                logging.getLogger(name).setLevel(logging.INFO)
            log_path = folder / LOG_NAME
        except OSError:
            log_path = None
    if windowed and not isinstance(sys.stderr, _LogStream):
        sys.stdout = _LogStream(logging.INFO, "stdout")
        sys.stderr = _LogStream(logging.ERROR, "stderr")
    sys.excepthook = excepthook
    threading.excepthook = _thread_hook
    try:
        import tkinter
        tkinter.Tk.report_callback_exception = _tk_callback_error
    except Exception:
        pass
    return log_path


def _summary(exc: BaseException) -> str:
    text = str(exc).strip()
    first = text.splitlines()[0] if text else ""
    return f"{type(exc).__name__}: {first}"[:400] if first else type(exc).__name__


def _where() -> str:
    return str(log_path) if log_path else _tr(NO_LOG)


def show_box(text: str, hwnd: int = 0):
    """A Windows error message box (no Tk needed). Tests replace this function."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(hwnd or None, text, TITLE, 0x10 | 0x10000)   # MB_ICONERROR | MB_SETFOREGROUND
    except Exception:
        pass


def excepthook(etype, value, tb):
    """An uncaught error: the program stops. Logged; shown in a box when there is no console."""
    if issubclass(etype, KeyboardInterrupt):
        return sys.__excepthook__(etype, value, tb)
    log.error("Uncaught error:\n%s", "".join(traceback.format_exception(etype, value, tb)).rstrip())
    if not windowed:
        traceback.print_exception(etype, value, tb)
        return
    show_box(_tr(STOPPED).format(
        error=_summary(value), log=_where()))


def _thread_hook(args):
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread else "?"
    log.error("Uncaught error in thread %s:\n%s", name,
              "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)).rstrip())
    if not windowed:
        sys.__stderr__ and traceback.print_exception(args.exc_type, args.exc_value, args.exc_traceback)


def callback_error(etype, value, tb, hwnd: int = 0):
    """An error in a Tk callback: logged, shown once in a box, and the window keeps running."""
    global _box_open
    log.error("Error in a window callback:\n%s", "".join(traceback.format_exception(etype, value, tb)).rstrip())
    if not windowed and sys.__stderr__:
        traceback.print_exception(etype, value, tb)
    key = f"{etype.__name__}:{value}"
    if _box_open or key in _shown:
        return
    _shown.add(key)
    _box_open = True
    try:
        show_box(_tr(CALLBACK).format(
            error=_summary(value), log=_where()), hwnd)
    finally:
        _box_open = False


def _tk_callback_error(self, etype, value, tb):
    """tkinter.Tk.report_callback_exception for every window."""
    hwnd = 0
    try:
        hwnd = int(self.wm_frame(), 16)
    except Exception:
        pass
    callback_error(etype, value, tb, hwnd)
