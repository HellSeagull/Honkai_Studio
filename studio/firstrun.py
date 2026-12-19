"""First run: whether Honkai Studio opens on Settings › Setup, and what Setup writes.

Shown when studio.json has no "setup_done" and user_settings.json holds nothing a user would have set (links,
music folder, playlists, folders…): an existing user is never sent through it. Done or Skip writes
"setup_done": true in studio.json; Settings › Setup opens it again any time.

Setup writes to the same keys the rest of the app reads (nothing new to edit by hand):
  user_settings.json  games, channel_url, intro_url, outro_url, music_library (+ the folders of studio/folders.py)
  Recorder\\config.json output_dir (studio/folders.py), game_process (from the games), hotkeys
"""
from __future__ import annotations

import json
from pathlib import Path

from studio.i18n import N_, _

# user_settings.json keys whose value means "someone already used the app"
USED_KEYS = ("channel_url", "intro_url", "outro_url", "music_library", "playlists", "inbox_folder", "render_folder",
             "finished_folder", "youtube_playlists", "publish_hour", "games", "gimp_folder")


def _state_path() -> Path:
    from studio import appearance
    return appearance.STATE


def _read(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def existing_user() -> bool:
    from videomaker import musicpicker
    data = _read(musicpicker.CONFIG_PATH)
    if any(data.get(k) for k in USED_KEYS):
        return True
    card = data.get("card_folder")
    return bool(card) and Path(card) != Path(musicpicker.DEFAULT_CARD_FOLDER)


def needed() -> bool:
    return not _read(_state_path()).get("setup_done") and not existing_user()


def mark_done():
    path = _state_path()
    try:
        path.write_text(json.dumps({**_read(path), "setup_done": True}, indent=2), encoding="utf-8")
    except OSError:
        pass


# ------------------------------------------------------------------ values
def all_games() -> list[tuple[str, str, str]]:
    """[(game, title, exe)] from animestudio/games.json."""
    from animestudio import gamelib
    try:
        return [(g, str(i.get("title") or g), str(i.get("exe") or "")) for g, i in gamelib.games().items()
                if not g.startswith("_")]
    except Exception:
        return []


def chosen_games() -> list[str]:
    from videomaker.musicpicker import UserConfig
    known = [g for g, _, _ in all_games()]
    got = [g for g in (UserConfig().data.get("games") or []) if g in known]
    return got or known


def set_games(games: list[str]) -> str:
    """user_settings.json "games" + the Recorder's game_process (it records only these games' windows)."""
    from studio import recorderkeys as rk
    from videomaker.musicpicker import UserConfig
    cfg = UserConfig()
    cfg.data["games"] = list(games)
    cfg.save()
    err = rk.update_config({"game_process": rk.game_processes(games)})
    titles = ", ".join(t for g, t, _ in all_games() if g in games)
    return err or _("Games: {games}. The Recorder follows their windows.").format(games=titles)


# (key, name, what it is, example): name and what are English (N_), shown with _()
LINKS = [("channel_url", N_("Your channel"), N_("Written in the descriptions of your videos and cards."),
          "https://www.youtube.com/@yourchannel"),
         ("intro_url", N_("Intro video link"), N_("The “Intro:” line of descriptions (a preset's own wins)."),
          "https://…"),
         ("outro_url", N_("Outro video link"), N_("The “Outro:” line of descriptions (a preset's own wins)."),
          "https://…")]


def link(key: str) -> str:
    from videomaker.musicpicker import UserConfig
    return str(UserConfig().data.get(key) or "")


def set_link(key: str, text: str) -> str:
    from videomaker.musicpicker import UserConfig
    text = text.strip()
    if text and "://" not in text and "." in text:
        text = "https://" + text
    cfg = UserConfig()
    if (cfg.data.get(key) or "") == text:
        return ""
    if text:
        cfg.data[key] = text
    else:
        cfg.data.pop(key, None)
    cfg.save()
    name = _(next(n for k, n, *_rest in LINKS if k == key))
    if not text:
        return _("{link}: none.").format(link=name)
    return _("{link}: {url}.").format(link=name, url=text) + (
        "" if text.startswith(("http://", "https://")) else "  " + _("⚠ Not a web link?"))


def default_music() -> str:
    m = Path.home() / "Music"
    return str(m) if m.is_dir() else ""


def finish() -> str:
    """Done: the pre-filled values that were left as they were are written too, then setup is done."""
    from videomaker.musicpicker import UserConfig
    cfg = UserConfig()
    if "games" not in cfg.data:
        set_games(chosen_games())
    from studio import recorderkeys as rk
    from videomaker.pages.common import recorder_base, recorder_settings
    if not recorder_settings().get("output_dir"):       # the Recorder's folder, written as shown
        rk.update_config({"output_dir": recorder_base()})
    if not cfg.data.get("music_library") and default_music():
        cfg.data["music_library"] = default_music()
        cfg.save()
    mark_done()
    return _("Setup done. Settings › Setup opens it again any time.")
