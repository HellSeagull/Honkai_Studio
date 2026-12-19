"""Every folder Honkai Studio saves into, read and changed in one place (Settings › Folders).

Each tool keeps its folder where it always did (so the tool's own "choose folder" button and the separate
programs still agree); this module only reads and writes those settings, and tells an open mode about
the change so it doesn't write the old value back when it saves.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from animestudio import gamelib
from videomaker.engine import videos_dir
from videomaker.pages.common import GAMES, recorder_base, recorder_folder, set_recorder_base
from videomaker.musicpicker import DEFAULT_CARD_FOLDER, UserConfig

from studio.i18n import N_, _

ROOT = Path(__file__).resolve().parent.parent
BG_SETTINGS = ROOT / "BG_Remover" / "user_settings.json"
CM_SETTINGS = ROOT / "Card_Maker" / "user_settings.json"


@dataclass
class Folder:
    key: str
    title_en: str | Callable[[], str]         # English (N_), or a function giving the translated text
    what_en: str | Callable[[], str]
    get: Callable[[object], str]              # (shell) -> folder
    set: Callable[[object, str], str]         # (shell, folder or "" for the default) -> message
    default: Callable[[], str]
    reads: bool = False                       # a folder Honkai Studio only reads (a game's): never created

    @property
    def title(self) -> str:                   # in the interface language, made when shown
        return self.title_en() if callable(self.title_en) else _(self.title_en)

    @property
    def what(self) -> str:
        return self.what_en() if callable(self.what_en) else _(self.what_en)


GAME_FOLDER_KINDS = {"game": N_("{game} folder"), "cache": N_("{game} data cache")}


def same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def inside(path: str, folder: str) -> bool:
    a, b = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(folder))
    return a == b or a.startswith(b.rstrip("\\") + "\\")


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(path: Path, data: dict) -> str:
    try:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return ""
    except OSError as e:
        return _("⚠ {file} can't be written: {error}").format(file=path.name, error=e)


# ------------------------------------------------------------------ recordings (Recorder\config.json)
DEFAULT_RECORDINGS = str(Path.home() / "Videos" / "Honkai Recorder")


def _set_recordings(shell, folder: str) -> str:
    folder = folder or DEFAULT_RECORDINGS
    old = recorder_base()
    err = set_recorder_base(folder)
    if err:
        return "⚠ " + err
    # Video Maker follows: if it showed the old folder, it shows the same game in the new one
    cfg = UserConfig()
    video = shell.views.get("video")
    shown = video.folder if video is not None else cfg.data.get("inbox_folder", "")
    if not shown or inside(shown, old):
        exe = Path(shown).name if Path(shown).name in [g for g, _ in GAMES] else GAMES[0][0]
        if video is not None:
            video.load(recorder_folder(exe))
        else:
            cfg.data["inbox_folder"] = recorder_folder(exe)
            cfg.save()
    return _("The Recorder now saves clips in {folder}. If it is running, it uses the new folder from its next "
             "save; clips already saved stay where they are.").format(folder=recorder_base())


# ------------------------------------------------------------------ cards (user_settings.json)
def _set_cards(shell, folder: str) -> str:
    cfg = UserConfig()
    cfg.card_folder = folder
    video = shell.views.get("video")
    if video is not None:                     # its recordings look for their card in the new folder
        video.load(video.folder)
    return _("Cards and thumbnails are now saved in {folder}. Cards made before stay where they are. "
             "(An open Template Generator picks it up when it starts again.)").format(folder=cfg.card_folder)


# ------------------------------------------------------------------ videos (user_settings.json)
def _user_folder(key: str, default: Callable[[], str]) -> Callable[[object], str]:
    return lambda shell: UserConfig().data.get(key) or default()


def _set_user_folder(key: str, done: str) -> Callable[[object, str], str]:
    def set_(shell, folder: str) -> str:
        cfg = UserConfig()
        if folder:
            cfg.data[key] = str(Path(folder))
        else:
            cfg.data.pop(key, None)
        cfg.save()
        v = shell.views.get("video")
        if v is not None:
            v.redraw_later()
        return _(done).format(folder=folder and str(Path(folder)) or str(videos_dir()))
    return set_


# ------------------------------------------------------------------ music (user_settings.json music_library)
def _music_default() -> str:
    m = Path.home() / "Music"
    return str(m) if m.is_dir() else ""


def _set_music(shell, folder: str) -> str:
    cfg = UserConfig()
    folder = folder or _music_default()           # (the music pages read the key itself: the default is written)
    cfg.library = str(Path(folder)) if folder else ""
    for key in ("video", "musicvideo"):         # the Music step / Music Video list the new folder's songs
        v = shell.views.get(key)
        if v is not None and hasattr(v, "redraw_later"):
            v.redraw_later()
    now = cfg.library or _music_default()
    return _("Music is now picked from {folder}.").format(folder=now) if now else \
        _("No music folder: Change… to pick one.")


# ------------------------------------------------------------------ BG Remover (its user_settings.json)
def _cutout_default() -> str:
    return str(ROOT / "BG_Remover" / "output")


def _get_cutout(shell) -> str:
    view = shell.views.get("cutout")
    if view is not None:
        return str(view.out_dir())
    return _read(BG_SETTINGS).get("settings", {}).get("out_dir") or _cutout_default()


def _set_cutout(shell, folder: str) -> str:
    view = shell.views.get("cutout")
    if view is not None:
        view.s.out_dir = folder
        view.save_cfg()
        view._res_thumbs.clear()
        view.redraw_later()
        err = ""
    else:
        data = _read(BG_SETTINGS)
        data.setdefault("settings", {})["out_dir"] = folder
        err = _write(BG_SETTINGS, data)
    return err or _("Cut-outs are now saved in {folder}.").format(folder=folder or _cutout_default())


# ------------------------------------------------------------------ Card Maker (its user_settings.json)
def _cardmaker_default() -> str:
    return str(ROOT / "Card_Maker" / "output")


def _get_cardmaker(shell) -> str:
    view = shell.views.get("cards")
    if view is not None:
        return str(view.out_dir())
    return _read(CM_SETTINGS).get("out_dir") or _cardmaker_default()


def _set_cardmaker(shell, folder: str) -> str:
    view = shell.views.get("cards")
    if view is not None:
        if folder:
            view.cfg["out_dir"] = folder
        else:
            view.cfg.pop("out_dir", None)
        view._res_thumbs.clear()
        view.save()
        view.redraw_later()
        err = ""
    else:
        data = _read(CM_SETTINGS)
        if folder:
            data["out_dir"] = folder
        else:
            data.pop("out_dir", None)
        err = _write(CM_SETTINGS, data)
    return err or _("Card Maker's PNGs now go to {folder}.").format(folder=folder or _cardmaker_default())


# ------------------------------------------------------------------ game folders (user_settings.json)
def _game_folder(game: str, kind: str) -> Folder:
    """A game folder the picture extraction reads (animestudio.gamelib): "" = the detected one."""
    key = gamelib.settings_key(game, kind)
    title = gamelib.game_info(game)["title"]
    detect = (lambda: gamelib.detect_install(game)) if kind == "game" else (lambda: gamelib.detect_cache(game))

    def set_(shell, folder: str) -> str:
        cfg = UserConfig()
        if folder:
            cfg.data[key] = str(Path(folder))
        else:
            cfg.data.pop(key, None)
        cfg.save()
        now = gamelib.folder(game, kind)
        name = _(GAME_FOLDER_KINDS[kind]).format(game=title)
        return _("{folder}: {path}.").format(folder=name, path=now) if now else \
            _("{folder}: not found. Change… to pick it.").format(folder=name)

    def what() -> str:
        if kind != "game":
            return _("{game}'s data cache, filled when the game starts. The picture names are read from it.").format(
                game=title)
        if "cache" in gamelib.folder_kinds(game):
            return _("Where {game} is installed (found from the launcher). Its pictures are extracted from it; "
                     "nothing in it is changed.").format(game=title)
        return _("Where {game} is installed (found from the launcher). Its pictures are extracted and named from "
                 "it; nothing in it is changed.").format(game=title)
    return Folder(f"{key}", lambda: _(GAME_FOLDER_KINDS[kind]).format(game=title), what,
                  lambda shell: gamelib.folder(game, kind), set_, detect, reads=True)


# ------------------------------------------------------------------ GIMP 3 (user_settings.json "gimp_folder")
def _gimp():
    from Template_Generator import template_engine as eng
    return eng


def _get_gimp(shell) -> str:
    return _gimp().gimp_folder()


def _gimp_default() -> str:
    eng = _gimp()
    return eng.gimp_folder(eng.detect_gimp() or "")


def _set_gimp(shell, folder: str) -> str:
    eng = _gimp()
    if folder and not eng.gimp_in(folder):
        return _("⚠ No gimp-console-3.exe in {folder} (or its bin folder): GIMP 3 wasn't changed.").format(
            folder=Path(folder))
    cfg = UserConfig()
    if folder:
        cfg.data["gimp_folder"] = str(Path(folder))
    else:
        cfg.data.pop("gimp_folder", None)
    cfg.save()
    for key in ("video", "templates"):           # the Card step / Template Generator show the renderer choice again
        v = shell.views.get(key)
        if v is not None and hasattr(v, "redraw_later"):
            v.redraw_later()
    now = eng.gimp_folder()
    return _("GIMP 3: {folder}.").format(folder=now) if now else \
        _("{missing} (.xcf templates need GIMP 3).").format(missing=_(eng.GIMP_MISSING))


FOLDERS = [
    Folder("recs", N_("Recordings"), N_("The Recorder's clips, one sub-folder per game (BH3, StarRail). "
           "Video Maker's Recordings step opens it."),
           lambda shell: recorder_base(), _set_recordings, lambda: DEFAULT_RECORDINGS),
    Folder("cards", N_("Cards & thumbnails"), N_("Generate saves them here with their description .txt (Card step, "
           "Template Generator). Recordings looks here for each fight's card."),
           lambda shell: UserConfig().card_folder, _set_cards, lambda: DEFAULT_CARD_FOLDER),
    Folder("render", N_("Rendered videos"), N_("Render saves <preset>.mp4 and its description .txt here, unless you "
           "chose another file on the Render page."),
           _user_folder("render_folder", lambda: str(videos_dir())),
           _set_user_folder("render_folder", N_("Videos are now rendered in {folder}.")), lambda: str(videos_dir())),
    Folder("finished", N_("Finished videos"), N_("The Done step moves the approved video here, named after its "
           "YouTube title."),
           _user_folder("finished_folder", lambda: str(videos_dir())),
           _set_user_folder("finished_folder", N_("The Done step now moves finished videos to {folder}.")),
           lambda: str(videos_dir())),
    Folder("music", N_("Music library"), N_("The songs the Music step and Music Video offer (sub-folders too). Nothing "
           "in it is changed."), lambda shell: UserConfig().library or _music_default(), _set_music, _music_default,
           reads=True),
    Folder("cutout", N_("Cut-outs"), N_("BG Remover saves its cut-outs here."),
           _get_cutout, _set_cutout, _cutout_default),
    Folder("cardmaker", N_("Star Rail cards"), N_("Card Maker saves its character card PNGs here."),
           _get_cardmaker, _set_cardmaker, _cardmaker_default),
    _game_folder("HI3", "game"),
    _game_folder("HI3", "cache"),
    _game_folder("HSR", "game"),             # no cache: Star Rail's names are read from its install folder
    Folder("gimp", N_("GIMP 3 (optional)"), N_("Only for .xcf templates (reading their layers, preparing them for the fast "
           "renderer). template.json templates never need it."), _get_gimp, _set_gimp, _gimp_default, reads=True),
]
