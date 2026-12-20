"""Global hotkeys through the Win32 RegisterHotKey API (no extra dependency, works in games)."""
import ctypes
import logging
import threading
from ctypes import wintypes

from lang import _

log = logging.getLogger("hotkeys")
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

NAMED_KEYS = {
    "printscreen": 0x2C, "prtsc": 0x2C, "pause": 0x13, "scrolllock": 0x91,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "space": 0x20, "tab": 0x09,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    # numeric keypad operators
    "*": 0x6A, "multiply": 0x6A, "/": 0x6F, "divide": 0x6F,
    "-": 0x6D, "subtract": 0x6D, "add": 0x6B, "plus": 0x6B,
}


def parse_hotkey(text: str) -> tuple[int, int]:
    mods, vk = MOD_NOREPEAT, None
    for part in text.lower().replace(" ", "").split("+"):
        if part in MODS:
            mods |= MODS[part]
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        elif part.startswith("num") and part[3:].isdigit():
            vk = 0x60 + int(part[3:])
        elif part in NAMED_KEYS:
            vk = NAMED_KEYS[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        else:
            raise ValueError(f"Unknown key '{part}' in hotkey '{text}'")
    if vk is None:
        raise ValueError(f"No key in hotkey '{text}'")
    return mods, vk


class HotkeyManager(threading.Thread):
    def __init__(self, bindings: dict[str, tuple[str, callable]], on_error=None):
        """bindings: name -> (hotkey string, callback)"""
        super().__init__(daemon=True, name="hotkeys")
        self.bindings = bindings
        self.on_error = on_error
        self._thread_id = None
        self._ready = threading.Event()

    def run(self):
        self._thread_id = kernel32.GetCurrentThreadId()
        callbacks = {}
        for i, (name, (combo, cb)) in enumerate(self.bindings.items(), start=1):
            try:
                mods, vk = parse_hotkey(combo)
            except ValueError as e:
                log.error(str(e))
                if self.on_error:
                    self.on_error(str(e))
                continue
            if user32.RegisterHotKey(None, i, mods, vk):
                callbacks[i] = cb
                log.info("Hotkey %s = %s", combo, name)
            else:
                msg = (f"Hotkey {combo} ({name}) is already used by another program "
                       f"(GeForce/NVIDIA overlay?). Change it in Honkai Studio: Settings > Recorder.")
                log.error(msg)
                if self.on_error:
                    self.on_error(_("Hotkey {keys} ({name}) is already used by another program (GeForce/NVIDIA "
                                    "overlay?). Change it in Honkai Studio: Settings › Recorder.").format(
                        keys=combo, name=name))
        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in callbacks:
                cb = callbacks[msg.wParam]
                threading.Thread(target=cb, daemon=True).start()
        for i in callbacks:
            user32.UnregisterHotKey(None, i)

    def stop(self):
        self._ready.wait(2)
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
