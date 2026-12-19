"""Auto mix: one click on the Music page balances the clips' own sound (the game) and the music.

It measures how loud each part really is (EBU R128 loudness, what YouTube goes by), over the part of each file the
video uses, then sets Clip sound and Music volume so the music sits just under the game sound (MUSIC_UNDER_DB),
turns ducking off (gameplay sound never stops, so ducking would keep the music down all the time) and keeps a
final loudness target (-14 LUFS = YouTube). Readings are cached in study/cache/loudness.json.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path

from .engine import FFMPEG, NO_WINDOW, plan, plan_music
from .rules import during_sections

CACHE = Path(__file__).resolve().parent.parent / "study" / "cache" / "loudness.json"
MUSIC_UNDER_DB = 3.0        # the music this much under the game sound: clearly heard, the game still on top
YOUTUBE_LUFS = -14


def _cache() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def loudness(path: str, start: float, length: float) -> float | None:
    """Integrated loudness (LUFS) of the file's sound from start, for length seconds; None if it has none."""
    st = Path(path).stat()
    key = f"{Path(path).resolve()}|{st.st_size}|{int(st.st_mtime)}|{start:.2f}|{length:.2f}"
    c = _cache()
    if key in c:
        return c[key]
    r = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-ss", f"{max(start, 0):.3f}", "-t", f"{length:.3f}",
                        "-i", path, "-vn", "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    m = re.findall(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", r.stderr)
    v = None if not m or m[-1] == "-inf" or float(m[-1]) < -69 else float(m[-1])
    c[key] = v
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(c, indent=1), encoding="utf-8")
    return v


def _mean(levels: list[tuple[float, float]]) -> float | None:
    """Loudness of several parts played one after the other: (LUFS, seconds) -> their energy average."""
    tot = sum(s for _, s in levels)
    if not tot:
        return None
    return 10 * math.log10(sum(10 ** (l / 10) * s for l, s in levels) / tot)


def N_(text: str) -> str:                       # marks a text for studio/i18n (the page translates what automix() says)
    return text


_MESSAGES = [
    (r"Listening to the clips \((?P<i>\d+)/(?P<n>\d+)\)…", N_("Listening to the clips ({i}/{n})…")),
    (r"Listening to the music \((?P<i>\d+)/(?P<n>\d+)\)…", N_("Listening to the music ({i}/{n})…")),
    (r"Auto mix: no music playing over the fights to balance \(final loudness set for YouTube\)\.",
     N_("Auto mix: no music playing over the fights to balance (final loudness set for YouTube).")),
    (r"Auto mix: the clips have no sound, the music plays at full volume\.",
     N_("Auto mix: the clips have no sound, the music plays at full volume.")),
    (r"Auto mix done: the music now sits just under the game sound, ducking is off and the whole video is levelled "
     r"for YouTube\. Render to hear it \(the values stay editable on the right\)\.",
     N_("Auto mix done: the music now sits just under the game sound, ducking is off and the whole video is "
        "levelled for YouTube. Render to hear it (the values stay editable on the right).")),
]


def tr_msg(text: str, tr) -> str:
    """What automix() says (progress lines and the result) through the translator tr; other text stays as it is."""
    for rx, tpl in _MESSAGES:
        m = re.fullmatch(rx, text)
        if m:
            return tr(tpl).format(**m.groupdict())
    return text


def automix(proj, rules, progress=lambda text: None) -> tuple[dict, str]:
    """(the settings to change, a plain sentence of what was done). The settings stay editable on the page."""
    clips = [c for c in plan(proj, rules) if c.section == "content" and not c.info.is_image
             and c.info.has_audio and not c.cut.mute]
    game = []
    for i, c in enumerate(clips):
        progress(f"Listening to the clips ({i + 1}/{len(clips)})…")
        v = loudness(c.path, c.start, c.src_len)
        if v is not None:
            game.append((v + 20 * math.log10(max(c.cut.volume, 1e-3)), c.src_len))
    default_during = proj.settings.get("music_during", "all")
    tracks = []
    for t in plan_music(proj, rules):
        try:
            if "content" in during_sections(t.cut.during or default_during):
                tracks.append(t)
        except ValueError:
            pass
    music = []
    for i, t in enumerate(tracks):
        progress(f"Listening to the music ({i + 1}/{len(tracks)})…")
        v = loudness(t.path, t.start, t.src_len)
        if v is not None:
            music.append((v + 20 * math.log10(max(t.cut.volume, 1e-3)), t.src_len))
    g, m = _mean(game), _mean(music)
    out = {"duck": False}
    if not proj.settings.get("loudness_lufs"):
        out["loudness_lufs"] = YOUTUBE_LUFS
    if m is None:
        return out, "Auto mix: no music playing over the fights to balance (final loudness set for YouTube)."
    if g is None:
        out.update(music_volume=1.0, clip_volume=1.0)
        return out, "Auto mix: the clips have no sound, the music plays at full volume."
    # the music at (game - MUSIC_UNDER_DB): turn the music up as far as it goes, then the game down if needed
    need = (g - MUSIC_UNDER_DB) - m                 # dB the music must move, the game left as it is
    mv = 10 ** (need / 20)
    cv = 1.0
    if mv > 1.0:
        cv, mv = 1.0 / mv, 1.0
    out.update(music_volume=round(max(mv, 0.05), 2), clip_volume=round(max(cv, 0.05), 2))
    return out, ("Auto mix done: the music now sits just under the game sound, ducking is off and the whole video "
                 "is levelled for YouTube. Render to hear it (the values stay editable on the right).")
