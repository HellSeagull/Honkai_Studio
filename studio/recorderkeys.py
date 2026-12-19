"""The Recorder's settings Honkai Studio shows and changes (Settings › Recorder, Setup): its hotkeys, the games it
follows, and what it detected (screen size, graphics card). All in Recorder\\config.json; the Recorder's own
config.py / detect.py are read from its folder (stdlib only), so the defaults are never copied here.

Hotkeys are caught by pressing them: the Windows virtual-key code of the key (keycode on Windows Tk), never the
character, so an AZERTY number row gives 1-0 like a QWERTY one; Shift with a number-row digit is ignored (no
Shift+digit meaning). The Recorder re-registers changed hotkeys within a few seconds (Recorder\\app.py hotkey_watch).
"""
from __future__ import annotations

import ctypes
import importlib.util
import json
from pathlib import Path

from studio.i18n import N_, _

ROOT = Path(__file__).resolve().parent.parent
RECORDER = ROOT / "Recorder"

# (action, what it does): English (N_), shown with _()
ACTIONS = [("toggle_record", N_("Start / stop recording")),
           ("save_replay", N_("Save the last moments (instant replay)")),
           ("toggle_replay", N_("Instant replay on / off"))]
SHORT = {"toggle_record": N_("start / stop recording"), "save_replay": N_("save the last moments"),
         "toggle_replay": N_("instant replay on / off")}          # the same, in a summary line

# Shortcuts other programs register for themselves (the Recorder can't have them while they are on).
# NVIDIA overlay (GeForce Experience / NVIDIA app) defaults, then the Windows Game Bar's. English (N_), shown with _().
NVIDIA = "NVIDIA overlay"
TAKEN = {
    "alt+z": (N_("NVIDIA overlay"), N_("open the overlay")),
    "alt+f9": (N_("NVIDIA overlay"), N_("record")),
    "alt+f10": (N_("NVIDIA overlay"), N_("save instant replay")),
    "alt+shift+f10": (N_("NVIDIA overlay"), N_("instant replay on/off")),
    "alt+f1": (N_("NVIDIA overlay"), N_("screenshot")),
    "alt+f2": (N_("NVIDIA overlay"), N_("photo mode")),
    "alt+f3": (N_("NVIDIA overlay"), N_("game filter")),
    "alt+f12": (N_("NVIDIA overlay"), N_("FPS counter")),
    "alt+r": (N_("NVIDIA overlay"), N_("performance panel")),
    "win+alt+r": (N_("Windows Game Bar"), N_("record")),
    "win+alt+g": (N_("Windows Game Bar"), N_("record what happened")),
    "win+alt+printscreen": (N_("Windows Game Bar"), N_("screenshot")),
    "win+g": (N_("Windows Game Bar"), N_("open the Game Bar")),
}

MOD_ORDER = ("ctrl", "alt", "shift", "win")
MOD_VK = {"ctrl": (0x11,), "alt": (0x12,), "shift": (0x10,), "win": (0x5B, 0x5C)}
MODIFIER_KEYS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x14}
# Recorder\hotkeys.py NAMED_KEYS, by virtual-key code (the names it reads back)
VK_NAMES = {0x2C: "printscreen", 0x13: "pause", 0x91: "scrolllock", 0x2D: "insert", 0x2E: "delete", 0x24: "home",
            0x23: "end", 0x21: "pageup", 0x22: "pagedown", 0x20: "space", 0x09: "tab", 0x26: "up", 0x28: "down",
            0x25: "left", 0x27: "right", 0x6A: "*", 0x6F: "/", 0x6D: "-", 0x6B: "add"}
SHOW = {"printscreen": "PrtSc", "pageup": "PgUp", "pagedown": "PgDn", "scrolllock": "ScrLk", "*": "Num *",
        "/": "Num /", "-": "Num -", "add": "Num +", "plus": "Num +", "multiply": "Num *", "divide": "Num /",
        "subtract": "Num -", "ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win"}


def _module(name: str):
    """Recorder\\<name>.py loaded under its own name (Recorder's "config" must not clash with anything here)."""
    spec = importlib.util.spec_from_file_location(f"recorder_{name}", RECORDER / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_cache: dict = {}


def recorder_module(name: str):
    if name not in _cache:
        _cache[name] = _module(name)
    return _cache[name]


def config_path() -> Path:
    from videomaker.pages import common
    return common.RECORDER_CONFIG


def read_config() -> dict:
    """config.json over the Recorder's defaults (what it will use)."""
    try:
        user = json.loads(config_path().read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        user = {}
    try:
        return recorder_module("config")._merge(recorder_module("config").DEFAULTS, user)
    except Exception:
        return user


def update_config(changes: dict) -> str:
    """Write these keys into Recorder\\config.json (created if missing; the Recorder adds its other defaults when it
    starts). Returns an error message, or ""."""
    path = config_path()
    cfg: dict = {}
    if path.exists():
        try:
            cfg = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            return _("⚠ Recorder\\config.json can't be read ({error}): fix it first.").format(error=e)
        except OSError as e:
            return _("⚠ Recorder\\config.json can't be read: {error}").format(error=e)
    for k, v in changes.items():
        if isinstance(v, dict) and isinstance(cfg.get(k), dict):
            cfg[k] = {**cfg[k], **v}
        else:
            cfg[k] = v
    try:
        path.write_text(json.dumps(cfg, indent=4), encoding="utf-8")
    except OSError as e:
        return _("⚠ Recorder\\config.json can't be written: {error}").format(error=e)
    return ""


# ------------------------------------------------------------------ hotkeys
def hotkeys() -> dict:
    return dict(read_config().get("hotkeys") or {})


def normal(combo: str) -> str:
    """One spelling per combo: mods in a fixed order, lower case ("Alt+F10" == "alt+f10")."""
    parts = [x for x in str(combo).lower().replace(" ", "").split("+") if x]
    mods = {"control": "ctrl"}
    got = {mods.get(x, x) for x in parts if mods.get(x, x) in MOD_ORDER}
    keys = [x for x in parts if mods.get(x, x) not in MOD_ORDER]
    alias = {"multiply": "*", "divide": "/", "subtract": "-", "plus": "add", "prtsc": "printscreen"}
    return "+".join([m for m in MOD_ORDER if m in got] + [alias.get(k, k) for k in keys])


def label(combo: str) -> str:
    """Alt+Shift+F10, Num *, Ctrl+T."""
    out = []
    for x in normal(combo).split("+"):
        if not x:
            continue
        out.append(SHOW.get(x) or (x.upper() if len(x) <= 3 else x.capitalize()))
    return "+".join(out) or _("none")


def held_mods() -> list[str]:
    """Modifiers held right now (GetAsyncKeyState: Tk's own state bits differ between keyboards)."""
    get = ctypes.windll.user32.GetAsyncKeyState
    return [m for m in MOD_ORDER if any(get(vk) & 0x8000 for vk in MOD_VK[m])]


def combo_of(keycode: int, mods: list[str]) -> tuple[str, str]:
    """(combo, "") from a pressed key's virtual-key code and the modifiers held, or ("", why) when it can't be a
    hotkey. A modifier alone waits for the real key (("", ""))."""
    vk = int(keycode)
    if vk in MODIFIER_KEYS:
        return "", ""
    if 0x70 <= vk <= 0x87:
        key = f"f{vk - 0x6F}"
    elif 0x60 <= vk <= 0x69:
        key = f"num{vk - 0x60}"
    elif 0x30 <= vk <= 0x39:                  # number row by key code (AZERTY: & é " … are 1 2 3)
        key = chr(vk)
        mods = [m for m in mods if m != "shift"]
    elif 0x41 <= vk <= 0x5A:
        key = chr(vk).lower()
    elif vk in VK_NAMES:
        key = VK_NAMES[vk]
    else:
        return "", _("That key can't be a Recorder hotkey: use F1–F12, a letter, a digit or a numpad key.")
    if len(key) == 1 and key.isalnum() and not (set(mods) & {"ctrl", "alt", "win"}):
        return "", _("{key} alone would fire while you type: hold Alt or Ctrl with it.").format(key=label(key))
    combo = normal("+".join(mods + [key]))
    if combo == "alt+f4":
        return "", _("Alt+F4 closes windows: choose another.")
    return combo, ""


def problems(action: str, combo: str, current: dict | None = None) -> list[str]:
    """What is wrong with giving action this combo: taken by the NVIDIA overlay / Game Bar, or another hotkey's."""
    current = hotkeys() if current is None else current
    n = normal(combo)
    out = []
    if n in TAKEN and (TAKEN[n][0] != NVIDIA or has_nvidia()):
        who, what = TAKEN[n]
        out.append(_("{keys} is the {program}'s “{what}” shortcut: turn it off there, or choose another.").format(
            keys=label(n), program=_(who), what=_(what)))
    for other, name in ACTIONS:
        if other != action and normal(current.get(other, "")) == n:
            out.append(_("{keys} is also “{action}”.").format(keys=label(n), action=_(name)))
    return out


def has_nvidia() -> bool:
    """An NVIDIA card is in this PC (its overlay's shortcuts only matter then)."""
    if "nvidia" not in _cache:
        try:
            _cache["nvidia"] = "nvidia" in recorder_module("detect").vendors()
        except Exception:
            _cache["nvidia"] = True
    return _cache["nvidia"]


def set_hotkey(action: str, combo: str) -> str:
    """Write it; returns the message for the Notices."""
    err = update_config({"hotkeys": {action: normal(combo)}})
    if err:
        return err
    name = _(dict(ACTIONS)[action])
    return _("{action}: {keys}, saved. A running Recorder switches to it within a few seconds.").format(
        action=name, keys=label(combo))


# ------------------------------------------------------------------ games, detection
def game_processes(games: list[str]) -> list[str]:
    """The Recorder's game_process (exe names without .exe) for these games (animestudio/games.json "exe")."""
    from animestudio import gamelib
    out = []
    for g in games:
        try:
            exe = str(gamelib.game_info(g).get("exe") or "")
        except Exception:
            continue
        if exe:
            out.append(exe.removesuffix(".exe").removesuffix(".EXE"))
    return out


def detected() -> dict | None:
    """Recorder\\detect.describe(): screen, recorded size, GPUs, encoder (None if it can't be read)."""
    try:
        return recorder_module("detect").describe(read_config())
    except Exception:
        return None


def detected_lines() -> list[str]:
    """Two lines for the page: the size recorded and the encoder, saying which are automatic."""
    d = detected()
    if not d:
        return []
    sw, sh = d["screen"]
    ow, oh = d["size"]
    if d["size_auto"] and (ow, oh) == (sw, sh):
        size = _("Records {w}×{h}: automatic, your whole {sw}×{sh} screen.")
    elif d["size_auto"]:
        size = _("Records {w}×{h}: automatic, the largest 16:9 area of your {sw}×{sh} screen.")
    else:
        size = _("Records {w}×{h} (set in Recorder\\config.json; your screen is {sw}×{sh}).")
    size = size.format(w=ow, h=oh, sw=sw, sh=sh)
    gpus = ", ".join(d["gpus"]) or _("no graphics card found")
    if d["encoder_auto"]:
        enc = _("Encoder: automatic, {encoder} ({gpus}); the CPU if it can't start.")
    else:
        enc = _("Encoder: {encoder} (set in Recorder\\config.json; {gpus}).")
    enc = enc.format(encoder=d["encoder"], gpus=gpus)
    return [size, enc]
