"""Game pictures → staging library: the AnimeStudio CLI export, the names script, then build_library.py.

    update_from_game("HI3", install="...", cache="...", status=print)
    update_from_game("HSR", install="...", status=print)      # names from the install's DesignData: no cache

Per-game data (CLI game name, bundle sub-folder, cache / DesignData folder, AssetMap, launcher keys) is in
games.json. Everything is written under WORK (animestudio/work, gitignored, app-owned):
    work/extract/<bh3|sr>_target/   CLI output (the layout build_library.py reads), one folder per game
    work/pending/                   an update's export + names, moved into extract/ and names/ once both succeeded
    work/maps/                      SR AssetMap (+ a stamp of the bundle folder: rebuilt only when it changed)
    work/names/                     bh3_names.json, sr_textmap.json, sr_names.txt, sr_items.json (game data: never
                                    commit; sr_items.json = light cone / relic / medal names, optional)
    work/library/                   build_library.py output (deleted and rebuilt each run) + index.json
    work/index.prev.json            per game, its index.json entries before its last update (to tell what is new)
    work/updated.json               {game: time of its last update}
Both games share the staging library: an update replaces only its own game's extract and names, and the library
is rebuilt from every game's extract that is there, so the other game's pictures stay.
This staging library is not Template_Generator/library/: pictures are added from it to library entries later.
Standard library only; the tools/ scripts run in their own `python -I` process.
"""
from __future__ import annotations

import json
import mmap
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from . import cli
from .install import ensure_installed, is_installed


def N_(text: str) -> str:                       # marks a text for studio/i18n (this package prints English on the CLI)
    return text


# (pattern, template): the progress lines above as the Library page shows them, translated there with tr_status()
STATUS_TEXTS = [
    (r"Checking (?P<game>.+)'s bundle folder…", N_("Checking {game}'s bundle folder…")),
    (r"Bundles unchanged since the last update: using the saved asset map\.",
     N_("Bundles unchanged since the last update: using the saved asset map.")),
    (r"Indexing the bundles: (?P<a>\d+) / (?P<b>\d+)", N_("Indexing the bundles: {a} / {b}")),
    (r"Indexing (?P<game>.+)'s bundles \(once per game version, several minutes\)…",
     N_("Indexing {game}'s bundles (once per game version, several minutes)…")),
    (r"Naming pictures from the game's data cache…", N_("Naming pictures from the game's data cache…")),
    (r"Reading the text map \((?P<mb>\d+) MB\)…", N_("Reading the text map ({mb} MB)…")),
    (r"Names: avatar table found \((?P<n>\d+) names\)\.", N_("Names: avatar table found ({n} names).")),
    (r"Naming light cones and relics…", N_("Naming light cones and relics…")),
    (r"Downloading AnimeStudio…", N_("Downloading AnimeStudio…")),
    (r"Downloading AnimeStudio… (?P<pct>\d+) %  \((?P<a>\d+) / (?P<b>\d+) MB\)",
     N_("Downloading AnimeStudio… {pct} %  ({a} / {b} MB)")),
    (r"Extracting (?P<game>.+) pictures from (?P<where>.+)…", N_("Extracting {game} pictures from {where}…")),
    (r"AnimeStudio \((?P<a>\d+)/(?P<b>\d+)\): (?P<line>.*)", N_("AnimeStudio ({a}/{b}): {line}")),
    (r"Sorting the library…", N_("Sorting the library…")),
    (r"(?P<game>.+): (?P<n>\d+) pictures extracted, (?P<lib>\d+) in the library, (?P<chars>\d+) characters(?P<more>.*) "
     r"named \((?P<s>\d+) s\)\.",
     N_("{game}: {n} pictures extracted, {lib} in the library, {chars} characters{more} named ({s} s).")),
    (r"Light cone / relic names skipped: (?P<reason>.*)", N_("Light cone / relic names skipped: {reason}")),
    (r"Asset map: (?P<line>.*)", N_("Asset map: {line}")),
    # the first line of a GameLibError (the Library page shows it after "Update failed:"); specific ones first
    (r"(?P<what>Names|Text map|Item names|Library) failed \(exit code (?P<code>-?\d+)\):",
     N_("{what} failed (exit code {code}):")),
    (r"(?P<game>.+) folder not found: set it in Settings › Folders\.",
     N_("{game} folder not found: set it in Settings › Folders.")),
    (r"(?P<game>.+) data cache not found: set it in Settings › Folders \(start the game once so it fills it\)\.",
     N_("{game} data cache not found: set it in Settings › Folders (start the game once so it fills it).")),
    (r"(?P<game>.+) bundle folder not found: (?P<path>.+)", N_("{game} bundle folder not found: {path}")),
    (r"(?P<game>.+) data cache not found: (?P<path>.+)", N_("{game} data cache not found: {path}")),
    (r"AnimeStudio exported no pictures from (?P<path>.+): is it the right folder\?",
     N_("AnimeStudio exported no pictures from {path}: is it the right folder?")),
    (r"Star Rail's English text map not found \(no files in (?P<path>.+)\)\. Start the game once so it downloads "
     r"its data, or check the Star Rail folder in Settings › Folders\.",
     N_("Star Rail's English text map not found (no files in {path}). Start the game once so it downloads its data, "
        "or check the Star Rail folder in Settings › Folders.")),
    (r"Star Rail's avatar table not found: no file in (?P<path>.+) lists avatar icons\.",
     N_("Star Rail's avatar table not found: no file in {path} lists avatar icons.")),
    (r"Star Rail's DesignData folder not found: (?P<path>.+)\. Check the Star Rail folder in Settings › Folders\.",
     N_("Star Rail's DesignData folder not found: {path}. Check the Star Rail folder in Settings › Folders.")),
    (r"No Star Rail character names found in (?P<path>.+) \(the game's data layout may have changed\)\.",
     N_("No Star Rail character names found in {path} (the game's data layout may have changed).")),
    (r"The names step wrote no (?P<file>.+)\.", N_("The names step wrote no {file}.")),
    # a tool's own output line, after its step's name (the line itself is CLI output: never translated)
    (r"(?P<what>Names|Text map|Item names|Library): (?P<line>.*)", N_("{what}: {line}")),
]
TOOL_STEPS = (N_("Names"), N_("Text map"), N_("Item names"), N_("Library"))   # _run_tool's `what`, shown translated


def tr_status(text: str, tr) -> str:
    """A status line or an error's first line (see STATUS_TEXTS) through the translator tr (studio.i18n._); the
    values in it (paths, game titles, the tools' own output) stay as they are, other lines too."""
    for rx, tpl in STATUS_TEXTS:
        m = re.fullmatch(rx, text)
        if m:
            values = m.groupdict()
            if values.get("what") in TOOL_STEPS:
                values["what"] = tr(values["what"])
            return tr(tpl).format(**values)
    return text

PACKAGE = Path(__file__).resolve().parent
ROOT = PACKAGE.parent
GAMES_FILE = PACKAGE / "games.json"
TOOLS = PACKAGE / "tools"
WORK = PACKAGE / "work"
EXTRACT = WORK / "extract"
NAMES = WORK / "names"
PENDING = WORK / "pending"                       # an update's export + names until both succeeded
LIBRARY = WORK / "library"
MAPS = WORK / "maps"
PREV_INDEX = WORK / "index.prev.json"
UPDATED = WORK / "updated.json"
USER_SETTINGS = ROOT / "user_settings.json"     # where Settings › Folders keeps the game folders
SPRITES = Path("assets/asbres/spriteoutput")     # inside a <game>_target folder
# Names file of each CLI game in work/names (what build_library.py gets with --bh3-names / --sr-names)
NAMES_FILES = {"BH3": "bh3_names.json", "SR": "sr_names.txt"}
# Optional extra names files (file, build_library.py flag): written when their step succeeds, else left out
EXTRA_NAMES = {"SR": [("sr_items.json", "--sr-items")]}
LIBRARY_PREFIX = {"BH3": "bh3/", "SR": "sr/"}    # each game's top folder in work/library
SR_ROUND_ICON = b"SpriteOutput/AvatarRoundIcon/Avatar/"

Status = Callable[[str], None]


class GameLibError(RuntimeError):
    """A step of update_from_game failed (message says which and why)."""


def games() -> dict:
    return json.loads(GAMES_FILE.read_text(encoding="utf-8"))


def game_info(game: str) -> dict:
    g = games().get(game)
    if not g:
        raise GameLibError(f"Unknown game {game!r} (known: {', '.join(games())})")
    return g


def supported() -> list[str]:
    """Games update_from_game can read (a CLI game with a names step)."""
    return [k for k, g in games().items() if g.get("cli_game") in NAMES_FILES]


def folder_kinds(game: str) -> list[str]:
    """The folders a game's update reads: "game" (install), plus "cache" when its names come from a data cache."""
    return ["game"] + (["cache"] if game_info(game).get("cache") else [])


# ------------------------------------------------------------------ folders: detection and settings
def settings_key(game: str, kind: str) -> str:
    """user_settings.json key of a game folder: kind "game" (install folder) or "cache" (data cache)."""
    return f"{game.lower()}_{kind}_folder"


def _hoyoplay_installs(keys: list[str]) -> list[Path]:
    """GameInstallPath values HoYoPlay keeps in the registry for these game ids (any region / channel)."""
    try:
        import winreg
    except ImportError:
        return []
    out = []
    for vendor in ("Cognosphere", "miHoYo"):
        try:
            base = winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\{vendor}\HYP\1_0")
        except OSError:
            continue
        with base:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(base, i)
                except OSError:
                    break
                i += 1
                if not any(sub.startswith(k) for k in keys):
                    continue
                try:
                    with winreg.OpenKey(base, sub) as k:
                        v, _ = winreg.QueryValueEx(k, "GameInstallPath")
                    if v:
                        out.append(Path(v))
                except OSError:
                    pass
    return out


def detect_install(game: str) -> str:
    """The game's install folder (the one holding its exe), or "" if none is found."""
    g = game_info(game)
    cands = _hoyoplay_installs(g.get("hoyoplay_keys", []))
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        pf = os.environ.get(env)
        if pf:
            cands += [Path(pf) / "HoYoPlay" / "games" / n for n in g.get("install_names", [])]
            cands += [Path(pf) / n for n in g.get("install_names", [])]
    for c in cands:
        if (c / g["exe"]).is_file():
            return str(c)
    return ""


def detect_cache(game: str) -> str:
    """The game's data cache (read by the names script), or "" if it isn't there."""
    rel = game_info(game).get("cache")
    if not rel:
        return ""
    p = Path.home() / rel
    return str(p) if p.is_dir() else ""


def _saved() -> dict:
    try:
        return json.loads(USER_SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def folder(game: str, kind: str) -> str:
    """The folder Settings › Folders shows: the saved one, else the detected one ("" if neither)."""
    saved = _saved().get(settings_key(game, kind))
    if saved:
        return saved
    return detect_install(game) if kind == "game" else detect_cache(game)


def bundle_dir(game: str, install: str) -> Path:
    """The bundle folder the CLI reads: <install>/<bundles> when install is the game folder, else install itself
    (the user may point Settings straight at the bundle folder)."""
    g = game_info(game)
    p = Path(install)
    sub = p / g["bundles"]
    return sub if (p / g["exe"]).is_file() or sub.is_dir() else p


def game_root(game: str, install: str) -> Path:
    """The folder holding the game's exe: install, or the first parent that has it (Settings may point at the
    bundle folder); install itself if none has it."""
    p = Path(install)
    exe = game_info(game)["exe"]
    return next((c for c in (p, *p.parents) if (c / exe).is_file()), p)


# ------------------------------------------------------------------ staging folders (app-owned only)
def _inside_work(path: Path) -> bool:
    w, p = WORK.resolve(), path.resolve()
    return p != w and w in p.parents


def _clear(path: Path) -> None:
    """Empty an app-owned staging folder (regenerated data, never a user folder)."""
    if not _inside_work(path):
        raise GameLibError(f"Refusing to clear {path}: not inside {WORK}")
    if path.exists():
        shutil.rmtree(path)


# ------------------------------------------------------------------ steps
def _python() -> str:
    """python.exe for the tool scripts (the app itself runs under pythonw.exe)."""
    exe = Path(sys.executable)
    con = exe.with_name("python.exe")
    return str(con if con.is_file() else exe)


def _run_tool(script: Path, args: list, status: Status, stop: Callable[[], bool] | None, what: str) -> list[str]:
    """Run a tools/ script in isolated mode (it reads game files), stream its lines; return them."""
    cmd = [_python(), "-I", str(script), *map(str, args)]
    lines: list[str] = []
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                          encoding="utf-8", errors="replace", creationflags=flags, cwd=str(WORK)) as p:
        for line in p.stdout:
            if stop is not None and stop():
                p.kill()
                raise cli.Cancelled(f"{what} stopped")
            line = line.rstrip("\r\n")
            lines.append(line)
            status(f"{what}: {line}")
        code = p.wait()
    if code:
        tail = "\n".join(lines[-15:])
        raise GameLibError(f"{what} failed (exit code {code}):\n{tail}")
    return lines


def _count_png(folder: Path) -> int:
    return sum(1 for _ in folder.rglob("*.png")) if folder.is_dir() else 0


def _check_stop(stop: Callable[[], bool] | None) -> None:
    if stop is not None and stop():
        raise cli.Cancelled("stopped")


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# -- SR: the AssetMap (an SR export without one opens every bundle and may hang, see the fork's FORK.md)
def _bundle_stamp(bundles: Path, filter_path: Path) -> dict:
    """What the map depends on: the bundle folder (files, bytes, newest change) and the filter."""
    files = size = newest = 0
    for f in bundles.rglob("*"):
        try:
            s = f.stat()
        except OSError:
            continue
        if f.is_file():
            files, size, newest = files + 1, size + s.st_size, max(newest, int(s.st_mtime))
    return {"bundles": str(bundles), "files": files, "bytes": size, "newest": newest,
            "filter": filter_path.read_text(encoding="utf-8")}


def _asset_map(g: dict, bundles: Path, status: Status, progress, stop) -> tuple[Path, bool]:
    """work/maps/<game>_assets.xml for the game's picture filter: reused while the bundle folder is unchanged.
    Returns (map, built now)."""
    game = g["cli_game"]
    name = f"{game.lower()}_assets"
    path, stamp_file = MAPS / f"{name}.xml", MAPS / f"{name}.json"
    status(f"Checking {g['title']}'s bundle folder…")
    stamp = _bundle_stamp(bundles, cli.filter_file(game))
    if path.is_file() and _read_json(stamp_file, None) == stamp:
        status("Bundles unchanged since the last update: using the saved asset map.")
        return path, False
    MAPS.mkdir(parents=True, exist_ok=True)
    for f in (path, stamp_file):
        if f.exists() and _inside_work(f):
            f.unlink()
    done_re = re.compile(r"\[(\d+)/(\d+)\] Processed ")

    def line(l: str):                          # "[Info] [5767/9901] Processed <bundle>": one per bundle read
        m = done_re.search(l)
        if m:
            if progress:
                progress(int(m.group(1)), int(m.group(2)))
            status(f"Indexing the bundles: {m.group(1)} / {m.group(2)}")
        else:
            status(f"Asset map: {l}")
    status(f"Indexing {g['title']}'s bundles (once per game version, several minutes)…")
    built = cli.build_asset_map(bundles, MAPS, game, map_name=name, map_type="XML",
                                containers=cli.filter_file(game), on_line=line, stop=stop)
    if not built.is_file():
        raise GameLibError(f"AnimeStudio wrote no asset map ({built.name}).")
    stamp_file.write_text(json.dumps(stamp), encoding="utf-8")
    return built, True


def _map_bundles(map_path: Path) -> int:
    """How many bundles an XML AssetMap lists (the export opens only those: its progress total)."""
    seen = set()
    with open(map_path, encoding="utf-8", errors="replace") as f:
        for l in f:
            m = re.search(r"<Source>(.*?)</Source>", l)
            if m:
                seen.add(m.group(1))
    return len(seen)


# -- names: one function per CLI game, each writes <out> / NAMES_FILES[game]
def _names_bh3(game: str, g: dict, install: str, cache: str, target: Path, out: Path, status: Status, stop) -> Path:
    status("Naming pictures from the game's data cache…")
    _run_tool(TOOLS / "bh3_names" / "bh3_names.py", [cache, target / SPRITES, out], status, stop, "Names")
    return out / NAMES_FILES["BH3"]


def _design_files(design: Path) -> tuple[Path, list[Path]]:
    """In SR's DesignData: the English text map (the largest file of its en sub-folder) and the tables holding
    avatar round icon paths, most paths first. Found by content: the file names are hashes that change."""
    en = design / "en"
    texts = [f for f in en.iterdir() if f.is_file()] if en.is_dir() else []
    if not texts:
        raise GameLibError(f"Star Rail's English text map not found (no files in {en}). Start the game once so it "
                           "downloads its data, or check the Star Rail folder in Settings › Folders.")
    textmap = max(texts, key=lambda f: f.stat().st_size)
    tables = []
    for f in design.iterdir():
        if not f.is_file() or f.stat().st_size == 0:
            continue
        with open(f, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as m:
            n, i = 0, m.find(SR_ROUND_ICON)
            while i >= 0 and n < 10000:
                n, i = n + 1, m.find(SR_ROUND_ICON, i + 1)
        if n:
            tables.append((n, f))
    if not tables:
        raise GameLibError(f"Star Rail's avatar table not found: no file in {design} lists avatar icons.")
    return textmap, [f for _, f in sorted(tables, key=lambda t: -t[0])]


def _sr_named_rows(names_txt: Path) -> int:
    """Rows build_library.py names characters from (main table masks, with a name)."""
    n = 0
    for l in names_txt.read_text(encoding="utf-8").splitlines():
        r = l.split("\t")
        if len(r) >= 3 and r[2] in ("mask=0x3f", "mask=0x37") and r[1] not in ("?", ""):
            n += 1
    return n


def _names_sr(game: str, g: dict, install: str, cache: str, target: Path, out: Path, status: Status, stop) -> Path:
    design = game_root(game, install) / g.get("design_data", "")
    if not g.get("design_data") or not design.is_dir():
        raise GameLibError(f"Star Rail's DesignData folder not found: {design}. Check the Star Rail folder in "
                           "Settings › Folders.")
    textmap, tables = _design_files(design)
    status(f"Reading the text map ({textmap.stat().st_size >> 20} MB)…")
    tm = out / "sr_textmap.json"
    _run_tool(TOOLS / "sr_names" / "sr_textmap.py", [textmap, tm], status, stop, "Text map")
    # several tables list round icons: the avatar table is the one that names the most characters
    names = out / NAMES_FILES["SR"]
    best = (0, None)
    for i, table in enumerate(tables):
        _check_stop(stop)
        tmp = out / f"sr_names.try{i}.txt"
        _run_tool(TOOLS / "sr_names" / "sr_roundicon_names.py", [tm, table, tmp], status, stop, "Names")
        n = _sr_named_rows(tmp) if tmp.is_file() else 0
        if n > best[0]:
            if best[1] is not None:
                best[1].unlink()
            best = (n, tmp)
        elif tmp.is_file():
            tmp.unlink()
    if best[1] is None:
        raise GameLibError(f"No Star Rail character names found in {design} (the game's data layout may have "
                           "changed).")
    os.replace(best[1], names)
    status(f"Names: avatar table found ({best[0]} names).")
    # light cones, relics, medals: optional (a failure leaves them sorted by id, the update goes on)
    _check_stop(stop)
    items = out / EXTRA_NAMES["SR"][0][0]
    status("Naming light cones and relics…")
    try:
        _run_tool(TOOLS / "sr_names" / "sr_item_names.py", [tm, design, items, target / SPRITES], status, stop,
                  "Item names")
    except GameLibError as e:
        if items.is_file():
            items.unlink()
        status(f"Light cone / relic names skipped: {str(e).splitlines()[-1]}")
    return names


NAMERS = {"BH3": _names_bh3, "SR": _names_sr}


# -- the staging library: what is new, per game
def _keep_prev(prefix: str) -> None:
    """index.prev.json = for the game being updated, its entries of the current index; for the other games,
    what the file already kept for them (their own update before), so their "new" pictures stay new."""
    current = _read_json(LIBRARY / "index.json", None)
    if current is None:
        return
    old = _read_json(PREV_INDEX, [])
    keep = [e for e in old if not (e.get("library") or "").startswith(prefix)]
    keep += [e for e in current if (e.get("library") or "").startswith(prefix)]
    PREV_INDEX.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")


def last_update(game: str) -> float:
    """When the game's pictures were last updated (0: never)."""
    return float(_read_json(UPDATED, {}).get(game, 0) or 0)


def update_from_game(game: str, install: str | None = None, cache: str | None = None, *,
                     status: Status | None = None, progress: Callable[[int, int], None] | None = None,
                     stop: Callable[[], bool] | None = None) -> dict:
    """Extract the game's pictures, name them and rebuild the staging library. Returns a summary dict.

    install / cache default to the Settings › Folders values (or the detected ones); cache only for games whose
    names come from a data cache (games.json "cache"). status(text) gets each step and the tools' output lines;
    progress(done, total) the CLI download, the asset map build, then the bundles opened by the export;
    stop() cancels (cli.Cancelled). The other game's pictures in the staging library are kept.
    """
    status = status or (lambda s: None)
    g = game_info(game)
    namer = NAMERS.get(g.get("cli_game"))
    if namer is None:
        raise GameLibError(f"No names step for {game} yet (only {', '.join(supported())}).")
    install = install or folder(game, "game")
    needs_cache = "cache" in folder_kinds(game)
    cache = (cache or folder(game, "cache")) if needs_cache else ""
    if not install:
        raise GameLibError(f"{g['title']} folder not found: set it in Settings › Folders.")
    if needs_cache and not cache:
        raise GameLibError(f"{g['title']} data cache not found: set it in Settings › Folders "
                           "(start the game once so it fills it).")
    bundles = bundle_dir(game, install)
    if not bundles.is_dir():
        raise GameLibError(f"{g['title']} bundle folder not found: {bundles}")
    if needs_cache and not Path(cache).is_dir():
        raise GameLibError(f"{g['title']} data cache not found: {cache}")
    t0 = time.time()
    WORK.mkdir(parents=True, exist_ok=True)

    # 1. the CLI (downloaded once)
    if not is_installed():
        status("Downloading AnimeStudio…")

        def dl(done, total):
            if progress:
                progress(done, total)
            if total:
                status(f"Downloading AnimeStudio… {done * 100 // total} %  ({done >> 20} / {total >> 20} MB)")
        ensure_installed(dl)

    # 2. the asset map (SR), then the export (only this game's target is replaced)
    map_path, map_built, t_map = None, False, 0.0
    if g.get("asset_map"):
        map_path, map_built = _asset_map(g, bundles, status, progress, stop)
        t_map = time.time() - t0
    _check_stop(stop)
    # export + names go to work/pending first: the game's extract and names are replaced only once both
    # succeeded, so a stopped or failed update leaves the pictures from before (and the next rebuild uses them)
    _clear(PENDING)
    target_name = cli.LIBRARY_TARGETS[g["cli_game"]]
    target = PENDING / "extract" / target_name
    status(f"Extracting {g['title']} pictures from {bundles}…")
    total = _map_bundles(map_path) if map_path else \
        sum(1 for f in bundles.rglob("*") if f.is_file() and f.suffix.lower() != ".meta")
    loaded = 0

    def line(l: str):
        nonlocal loaded
        if l.startswith("[Info] Loading "):      # one per bundle opened
            loaded += 1
            if progress:
                progress(min(loaded, total), total)
        status(f"AnimeStudio ({loaded}/{total}): {l}")
    cli.export_for_library(g["cli_game"], bundles, PENDING / "extract", map_path, on_line=line, stop=stop)
    pictures = _count_png(target)
    if not pictures:
        raise GameLibError(f"AnimeStudio exported no pictures from {bundles}: is it the right folder?")
    t_export = time.time() - t0 - t_map

    # 3. names
    _check_stop(stop)
    pnames = PENDING / "names"
    pnames.mkdir(parents=True, exist_ok=True)
    names = namer(game, g, install, cache, target, pnames, status, stop)
    if not names.is_file():
        raise GameLibError(f"The names step wrote no {names.name}.")
    _check_stop(stop)
    # both succeeded: they replace this game's extract and names (the other game's stay)
    final = EXTRACT / target_name
    _clear(final)
    EXTRACT.mkdir(parents=True, exist_ok=True)
    os.replace(target, final)
    NAMES.mkdir(parents=True, exist_ok=True)
    for extra, _ in EXTRA_NAMES.get(g["cli_game"], []):     # an optional file this update didn't write: drop
        old = NAMES / extra                                  # the previous one (it may not fit these pictures)
        if not (pnames / extra).is_file() and old.is_file():
            old.unlink()
    for f in pnames.iterdir():
        os.replace(f, NAMES / f.name)
    _clear(PENDING)

    # 4. the staging library (deleted and rebuilt by build_library.py: only ever our own folder), from every
    #    game's extract that is there, so the other game's pictures stay. A few seconds, not stoppable: stopped
    #    half-way it would leave the library empty.
    if LIBRARY.resolve() != (WORK / "library").resolve() or not _inside_work(LIBRARY):
        raise GameLibError(f"Refusing to rebuild {LIBRARY}: not the app's staging library.")
    prefix = LIBRARY_PREFIX[g["cli_game"]]
    _keep_prev(prefix)
    args = []
    for cg, flag in (("BH3", "--bh3-names"), ("SR", "--sr-names")):
        f = NAMES / NAMES_FILES[cg]
        if f.is_file():
            args += [flag, f]
        for extra, xflag in EXTRA_NAMES.get(cg, []):
            if (NAMES / extra).is_file():
                args += [xflag, NAMES / extra]
    status("Sorting the library…")
    _run_tool(TOOLS / "library" / "build_library.py", [*args, EXTRACT, LIBRARY], status, None, "Library")
    index = LIBRARY / "index.json"
    try:
        entries = json.loads(index.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise GameLibError(f"The library has no readable index.json: {e}") from e
    mine = [e for e in entries if e.get("library", "").startswith(prefix)]
    named = {(e.get("meta") or {}).get("character") or (e.get("meta") or {}).get("name") for e in mine
             if "/characters/" in e.get("library", "") or "/battlesuits/" in e.get("library", "")}
    named.discard(None)
    items: dict[str, int] = {}                 # SR light cones / relics / medals with a name
    for e in mine:
        parts = e.get("library", "").split("/")
        if len(parts) > 2 and parts[1] in ("light_cones", "relics", "medals") and (e.get("meta") or {}).get("name"):
            items[parts[1]] = items.get(parts[1], 0) + 1
    done = _read_json(UPDATED, {})
    done[game] = time.time()
    UPDATED.write_text(json.dumps(done), encoding="utf-8")
    summary = {"game": game, "bundles": str(bundles), "cache": str(cache), "pictures": pictures,
               "library": str(LIBRARY), "library_files": len(entries), "game_files": len(mine),
               "named_characters": len(named), "named_items": items,
               "asset_map": str(map_path) if map_path else "",
               "asset_map_built": map_built, "map_seconds": round(t_map, 1),
               "seconds": round(time.time() - t0, 1), "export_seconds": round(t_export, 1)}
    more = "".join(f", {n} {k.replace('_', ' ')}" for k, n in items.items())
    status(f"{g['title']}: {pictures} pictures extracted, {len(mine)} in the library, {len(named)} characters"
           f"{more} named ({summary['seconds']:.0f} s).")
    return summary
