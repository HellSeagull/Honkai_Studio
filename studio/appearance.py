"""The look shared by every mode: the backdrop picture (icons/background.*) and how strongly it shows.

set_background() takes any picture, enlarges it to cover the screen (Real-ESRGAN anime x4 from the Template
Generator's tools when the picture is smaller than the screen, else a plain resize) and makes it the backdrop.
Every picture used is kept in icons/backgrounds/ so it can be picked again from Settings.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from PIL import Image

from studio.i18n import _

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "icons"
HISTORY = ICONS / "backgrounds"
STATE = ROOT / "studio.json"                     # app state: last mode, backdrop strength (shared with shell.py)
OLD_STATE = ROOT / "creator.json"                # its name before the app was called Honkai Studio


def _migrate_state():
    """One time: creator.json (Honkai Creator) becomes studio.json. Renamed, never deleted."""
    try:
        if not STATE.exists() and OLD_STATE.exists():
            os.replace(OLD_STATE, STATE)
    except OSError:
        pass


_migrate_state()
EXTS = (".webp", ".png", ".jpg", ".jpeg")
REALESRGAN = ROOT / "Template_Generator" / "tools" / "realesrgan" / "realesrgan-ncnn-vulkan.exe"
DEFAULT_STRENGTH = 0.55          # how much of the picture shows through the violet wash (was 0.72: too bright)
STRENGTHS = [0.35, 0.45, 0.55, 0.65, 0.75]


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(**kw):
    s = _state()
    s.update(kw)
    STATE.write_text(json.dumps(s, indent=2), encoding="utf-8")


def wallpaper_path() -> Path | None:
    for f in sorted(ICONS.glob("background.*")):
        if f.suffix.lower() in EXTS:
            return f
    return None


def wallpaper_key() -> tuple:
    """Changes whenever the backdrop should be drawn again (picture or brightness)."""
    p = wallpaper_path()
    try:
        mt = p.stat().st_mtime if p else 0
    except OSError:
        mt = 0
    return (str(p or ""), mt, strength())


def strength() -> float:
    v = _state().get("background_strength", DEFAULT_STRENGTH)
    try:
        return max(0.1, min(0.95, float(v)))
    except (TypeError, ValueError):
        return DEFAULT_STRENGTH


def set_strength(v: float):
    _save_state(background_strength=round(float(v), 2))


def history() -> list[Path]:
    """Backgrounds used so far, newest first."""
    if not HISTORY.is_dir():
        return []
    return sorted((f for f in HISTORY.iterdir() if f.suffix.lower() in EXTS),
                  key=lambda f: f.stat().st_mtime, reverse=True)


def _keep_current():
    """The backdrop in use goes to the history (once) before it is replaced."""
    cur = wallpaper_path()
    if cur is None:
        return
    HISTORY.mkdir(parents=True, exist_ok=True)
    size = cur.stat().st_size
    if not any(f.stat().st_size == size and f.read_bytes() == cur.read_bytes() for f in history()):
        shutil.copy2(cur, HISTORY / f"bg_{time.strftime('%Y%m%d_%H%M%S', time.localtime(cur.stat().st_mtime))}"
                                     f"{cur.suffix.lower()}")


def _activate(src: Path):
    """src (already the right size) becomes icons/background.<ext>."""
    _keep_current()
    for f in ICONS.glob("background.*"):
        if f.suffix.lower() in EXTS:
            f.unlink()
    shutil.copy2(src, ICONS / f"background{src.suffix.lower()}")
    (ICONS / f"background{src.suffix.lower()}").touch()


def use_from_history(f: Path):
    _activate(f)


def use_default():
    """No picture: the violet night sky (and, in Video Maker, the best fight of the recordings)."""
    _keep_current()
    for f in ICONS.glob("background.*"):
        if f.suffix.lower() in EXTS:
            f.unlink()


def cover_size(size: tuple[int, int], screen: tuple[int, int]) -> tuple[int, int]:
    s = max(screen[0] / size[0], screen[1] / size[1])
    return max(1, round(size[0] * s)), max(1, round(size[1] * s))


def set_background(pic: Image.Image, screen: tuple[int, int], progress=lambda m: None) -> str:
    """Enlarge pic to cover the screen and make it the backdrop. Returns what was done (one line)."""
    pic = pic.convert("RGB")
    w0, h0 = pic.size
    target = cover_size(pic.size, screen)
    HISTORY.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = HISTORY / f"bg_{stamp}.jpg"
    ai = False
    if target[0] > pic.width and REALESRGAN.exists():
        progress(_("Upscaling {w}×{h} → {tw}×{th} with the AI upscaler…").format(w=pic.width, h=pic.height,
                                                                                 tw=target[0], th=target[1]))
        src, big = HISTORY / f".src_{stamp}.png", HISTORY / f".x4_{stamp}.png"
        pic.save(src)
        try:
            for tile in ("0", "64"):          # small tiles when the graphics card is short of memory
                proc = subprocess.run([str(REALESRGAN), "-i", str(src), "-o", str(big), "-n",
                                       "realesrgan-x4plus-anime", "-s", "4", "-f", "png", "-t", tile],
                                      cwd=str(REALESRGAN.parent), capture_output=True, text=True,
                                      errors="replace", timeout=900, creationflags=0x08000000)
                if proc.returncode == 0 and big.exists():
                    up = Image.open(big).convert("RGB")
                    if up.getextrema() != ((0, 0), (0, 0), (0, 0)):
                        pic, ai = up, True
                        break
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            for f in (src, big):
                try:
                    f.unlink()
                except OSError:
                    pass
    progress(_("Saving the background…"))
    pic = pic.resize(target, Image.LANCZOS) if pic.size != target else pic
    pic.save(out, quality=93, subsampling=0)
    _activate(out)
    msg = _("Background set: {w}×{h} AI-upscaled to {tw}×{th} (your screen: {sw}×{sh}).") if ai else \
        _("Background set: {w}×{h} resized to {tw}×{th} (your screen: {sw}×{sh}).")
    return msg.format(w=w0, h=h0, tw=target[0], th=target[1], sw=screen[0], sh=screen[1])
