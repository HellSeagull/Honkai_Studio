"""Updating: bring your things over from a previous Honkai Studio folder (Settings › Update › Import).

A new version is unzipped into a new folder; run(old) copies what is yours from the old one into this one. The old
folder is only read: nothing in it is changed, moved or deleted, so it stays a complete backup.

  1. Your own files (USER_FILES, USER_FOLDERS, your templates, the preset folders without their Output) are copied.
     A file this folder already has is left alone when it is the same; when it differs, this folder's copy is kept as
     <name>.before-import<ext> first, then replaced (a later import keeps it as .before-import-2, -3…: a backup is
     never written over). Copies are written to a temporary file first, so a file is never left half-copied.
     Symbolic links and junctions are not followed. Preset folders come from the presets in rules.json: only plain
     folder names that are not folders of the app itself.
  2. App files you can edit in the app (EDITABLE: calendar, cut rules, descriptions, looks, Library lists, framing,
     starter templates) are merged: your changes stay, the new version's additions come in. A release zip ships the
     copies it started from in .release/base/ (tools/make_release.py), so the merge knows exactly what you changed
     (three-way: a value you changed is yours, one you didn't takes the new version's; in a list you both changed,
     your list in your order, without what either side removed, then the new version's additions; Library lists:
     your entries in your order, then the new ones). From a folder without them
     (1.1.0 and older, a git clone), your value wins wherever the two differ, with these exceptions: rules.json is
     only merged when the app edited it (rules.json.bak exists), and a template.json that differs keeps the new one
     and saves yours next to it as template.previous.json.
  3. Paths into the old folder written in your settings and projects (card folder, projects' rules file…) are pointed
     at this folder when the same file or folder exists here.

plan(old) measures an import first and writes nothing (files, bytes, free space: Settings › Update refuses to start
when the drive is too small). run() stops between two files when asked (stop(): report.cancelled) and at a full drive
(report.full); the files copied before stay. The report summarises long lists (the first few, then how many more).

Stdlib only (tools/make_release.py imports EDITABLE and BASE_DIR).
"""
from __future__ import annotations

import filecmp
import fnmatch
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from studio.i18n import _, ngettext

ROOT = Path(__file__).resolve().parent.parent
BASE_DIR = ".release/base"        # in a release: the shipped copies of the EDITABLE files

# your own files (glob patterns, from the app folder): copied
USER_FILES = [
    "user_settings.json", "studio.json", "creator.json", "history.json", "musicvideo.json", "reminders.json",
    "checks.json", "Recorder/config.json", "youtube/client_secret.json", "youtube/token.json",
    "BG_Remover/user_settings.json", "Card_Maker/user_settings.json", "Template_Generator/.settings.json",
    "icons/background.*", "icons/source.png", "icons/video_maker.png", "icons/video_maker.ico",
    "Template_Generator/*.xcf", "Recorder/assets/icon*.png", "Recorder/assets/icon*.ico",
    "Card_Maker/app/icon-source.png", "Card_Maker/app/card-maker.ico", "Card_Maker/web/icon-*.png",
]
# kept copies of entries deleted in the app (videomaker/cleanup.keep_deleted: a list, newest last): copied like your
# files, but merged with one this folder already has (its entries, then the old folder's it doesn't have)
DELETED = ["Template_Generator/filters.deleted.json", "Template_Generator/games/*/library.deleted.json"]
USER_FILES += DELETED
# a .deleted.json keep_deleted() couldn't read, set aside: copied as is
USER_FILES += ["Template_Generator/filters.deleted.bad*.json", "Template_Generator/games/*/library.deleted.bad*.json"]
# your own folders (glob patterns): every file in them is copied
USER_FOLDERS = [
    "icons/backgrounds", "Template_Generator/output", "Template_Generator/games/*/pictures",
    "Template_Generator/modes/*/pictures", "Template_Generator/presets", "Template_Generator/icons",
    "Template_Generator/kits", "Template_Generator/tools/realesrgan", "BG_Remover/models", "Card_Maker/data",
    "Card_Maker/saves", "Card_Maker/output", "Card_Maker/secrets", "study/library", "animestudio/bin",
]
TEMPLATES = "Template_Generator/templates"    # your templates: the folders this version doesn't have
SHIPPED_TEMPLATES = ("Starter_*", "Example_*")
OUTPUT = "output"                             # in a preset folder: rendered videos, left in the old folder
REPOINT_SUFFIXES = (".json", ".vmproj")       # settings and projects whose paths into the old folder are moved

# app files you can edit in the app: merged (fnmatch patterns; * matches across folders)
EDITABLE = ["calendar.json", "rules.json", "Template_Generator/descriptions.json", "Template_Generator/filters.json",
            "Template_Generator/games/*/library.json", "Template_Generator/games/*/framing.json",
            "Template_Generator/templates/*/template.json"]

SKIP_PARTS = {".venv", "__pycache__", ".git", ".thumbs"}
SKIP_SUFFIXES = (".pyc", ".tmp")              # (.import.tmp: a copy this import didn't finish)
CODE_SUFFIXES = (".py", ".pyw", ".bat", ".cmd", ".ps1")
APP_SUFFIXES = CODE_SUFFIXES + (".md", ".json")  # in a folder (code one level down too): one of the app's own
BIG = 64 * 1024 * 1024                        # bigger files of the same size count as the same (models, tools)

MARGIN = 200 * 1024 * 1024                    # free space kept on top of what the import needs (at least)
DISK_FULL_ERRNO = 28                          # ENOSPC
DISK_FULL_WINERROR = (112, 39)                # ERROR_DISK_FULL, ERROR_HANDLE_DISK_FULL
SHOW_ERRORS = 3                               # the report names the first few problems, then counts the rest
SHOW_FILES = 6                                # (and the first few files of each list)

MISSING = object()                            # a key one side doesn't have
UNKNOWN = object()                            # no base copy: the old folder predates .release/base


# ------------------------------------------------------------------ merging
def _key(item):
    return (item.get("kind"), item.get("id")) if isinstance(item, dict) and "id" in item else None


def _index(value) -> dict | None:
    """A list of entries with unique (kind, id) as {key: entry} (Library items), else None."""
    if not isinstance(value, list):
        return None
    keys = [_key(x) for x in value]
    if None in keys or len(set(keys)) != len(keys):
        return None
    return dict(zip(keys, value))


def _child(base, k):
    if base is UNKNOWN:
        return UNKNOWN
    return base.get(k, MISSING) if isinstance(base, dict) else MISSING


def merge(base, mine, new):
    """mine = the old folder's value (yours), new = this version's, base = what the old version shipped (UNKNOWN when
    not known, MISSING when it had none). Returns the merged value; MISSING = left out."""
    if mine == new:
        return new
    if base is not UNKNOWN:
        if mine == base:
            return new                        # you didn't change it: the new version's
        if new == base:
            return mine                       # only you changed it
    else:
        if mine is MISSING:
            return new                        # new in this version
        if new is MISSING:
            return mine                       # yours (kept even if this version dropped it)
    if isinstance(mine, dict) and isinstance(new, dict):
        out = {}
        for k in list(new) + [k for k in mine if k not in new]:
            if isinstance(k, str) and k.startswith("_"):            # help texts: this version's
                v = new.get(k, mine.get(k, MISSING))
            else:
                v = merge(_child(base, k), mine.get(k, MISSING), new.get(k, MISSING))
            if v is not MISSING:
                out[k] = v
        return out
    if not (isinstance(mine, list) and isinstance(new, list)):
        return mine                           # both changed the same value: yours
    im, inew = _index(mine), _index(new)
    ib = UNKNOWN if base is UNKNOWN else _index(base) if isinstance(base, list) else {}
    if im is not None and inew is not None and ib is not None:   # Library items, by (kind, id)
        out = []                              # yours in your order, then the new version's new entries
        for k in list(im) + [k for k in inew if k not in im]:
            v = merge(ib if ib is UNKNOWN else ib.get(k, MISSING), im.get(k, MISSING), inew.get(k, MISSING))
            if v is not MISSING:
                out.append(v)
        return out
    if base is UNKNOWN:
        return mine                           # nothing to tell your changes from the new version's: yours
    b = base if isinstance(base, list) else []
    # yours in your order, less what the new version removed (what you removed stays out), then its additions
    out = [x for x in mine if x not in b or x in new]
    return out + [x for x in new if x not in b and x not in out]


# ------------------------------------------------------------------ files
class DiskFull(OSError):
    """The new folder's drive is full: the import stops (every file after it would fail the same way)."""


def disk_full(e: BaseException) -> bool:
    return isinstance(e, DiskFull) or (isinstance(e, OSError) and (
        e.errno == DISK_FULL_ERRNO or getattr(e, "winerror", None) in DISK_FULL_WINERROR))


def size_text(n: float) -> str:
    """A size for people: MB below 1 GB, GB with one decimal above (translated units)."""
    mb = n / (1024 * 1024)
    if mb < 1024:
        return _("{n} MB").format(n=max(1, round(mb)) if n else 0)
    return _("{n} GB").format(n=f"{mb / 1024:.1f}")


def time_left_text(seconds: float) -> str:
    if seconds < 60:
        return _("less than a minute left")
    return _("about {n} min left").format(n=round(seconds / 60))


def _skipped(rel: Path) -> bool:
    return (any(p in SKIP_PARTS or p.startswith("_backup") for p in rel.parts)
            or rel.name.endswith(SKIP_SUFFIXES))


def same_file(a: Path, b: Path) -> bool:
    try:
        sa, sb = a.stat(), b.stat()
    except OSError:
        return False
    if sa.st_size != sb.st_size:
        return False
    return sa.st_size > BIG or filecmp.cmp(a, b, shallow=False)


def backup_name(path: Path, tag: str) -> Path:
    """name.ext -> name.<tag>.ext (folder.json -> folder.before-import.json)."""
    return path.with_name(f"{path.stem}.{tag}{path.suffix}")


def _linked(path: Path) -> bool:
    """A symbolic link or a junction: never followed (a loop, or a folder outside the app)."""
    try:
        return path.is_symlink() or path.is_junction()
    except OSError:
        return True


def _backup(path: Path) -> Path:
    """Keep path's current content as <name>.before-import<ext> (then -2, -3…: never written over). Returns the
    backup holding it (an earlier one when it is the same)."""
    n = 1
    while True:
        keep = backup_name(path, "before-import" if n == 1 else f"before-import-{n}")
        if not keep.exists():
            _atomic_copy(path, keep)
            return keep
        if same_file(path, keep):
            return keep
        n += 1


def _atomic_copy(src: Path, dst: Path):
    """shutil.copy2 through a temporary file in dst's folder: dst is either the old file or the whole new one."""
    tmp = dst.with_name(dst.name + ".import.tmp")
    try:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return MISSING


def _indent(text: str):
    for line in text.splitlines()[1:3]:
        n = len(line) - len(line.lstrip(" "))
        if n:
            return n
    return None


def _write_json(path: Path, data, like: str):
    """Written in the style of like (the file's text before): its indent, a final newline if it had one."""
    text = json.dumps(data, indent=_indent(like), ensure_ascii=False)
    tmp = path.with_name(path.name + ".import.tmp")
    try:
        tmp.write_text(text + ("\n" if like.endswith("\n") else ""), encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _inside(path: str, folder: Path) -> str | None:
    """path relative to folder when it is inside it (any slash style), else None."""
    if not isinstance(path, str) or ":" not in path or len(path) > 500:
        return None
    a, b = os.path.normpath(path), os.path.normpath(str(folder)).rstrip("\\")
    if os.path.normcase(a) == os.path.normcase(b):
        return "."
    if os.path.normcase(a).startswith(os.path.normcase(b) + "\\"):
        return a[len(b) + 1:]                 # the path's own letter case
    return None


def repoint(value, old: Path, new: Path):
    """Strings (values and keys) that are paths into old, pointed at new when the same thing exists there."""
    if isinstance(value, dict):
        return {repoint(k, old, new): repoint(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [repoint(v, old, new) for v in value]
    rel = _inside(value, old)
    if rel is None:
        return value
    target = new if rel == "." else new / rel
    if not target.exists():
        return value
    return target.as_posix() if "/" in value and "\\" not in value else str(target)


# ------------------------------------------------------------------ the import
@dataclass
class Report:
    copied: int = 0                                      # files copied
    replaced: list[str] = field(default_factory=list)   # this folder's copies kept (.before-import, -2…)
    merged: list[str] = field(default_factory=list)     # app files merged with your changes
    previous: list[str] = field(default_factory=list)   # your copy saved as .previous (not merged)
    repointed: list[str] = field(default_factory=list)  # settings / projects whose paths now point here
    not_repointed: list[str] = field(default_factory=list)   # copied, but their paths couldn't be rewritten
    errors: list[str] = field(default_factory=list)
    cancelled: bool = False                              # Cancel: stopped between two files
    full: str = ""                                       # the drive filled up: the file it stopped at

    @property
    def stopped(self) -> bool:
        return self.cancelled or bool(self.full)

    @staticmethod
    def _few(items: list[str], sep: str = ", ", show: int = SHOW_FILES) -> str:
        """The first few items, then how many more (a long list never fills the page)."""
        text = sep.join(items[:show])
        more = len(items) - show
        if more > 0:
            text += " " + ngettext("(and {n} more)", "(and {n} more)", more).format(n=more)
        return text

    def lines(self) -> list[str]:
        if self.full:
            out = [_("⚠ The import stopped: the drive of this folder is full ({file}). Free some space, then import "
                     "again: files already here are skipped.").format(file=self.full)]
        elif self.cancelled:
            out = [_("Import cancelled between two files. Import again to finish it: files already here are "
                     "skipped.")]
        else:
            out = []
        out.append(ngettext("{n} file copied.", "{n} files copied.", self.copied).format(n=self.copied))
        if self.merged:
            out.append(_("Merged (your changes kept, the new version's other changes and additions added): {files}").format(
                files=self._few(self.merged)))
        if self.previous:
            out.append(_("Not merged, this version's copy kept; yours saved next to it as .previous: {files}").format(
                files=self._few(self.previous)))
        if self.replaced:
            out.append(_("This folder's own copies, kept before they were replaced: {files}").format(
                files=self._few(self.replaced)))
        if self.repointed:
            out.append(_("Paths into the old folder now point here: {files}").format(files=self._few(self.repointed)))
        if self.not_repointed:
            out.append(_("⚠ Still pointing at the old folder (couldn't be rewritten): {files}").format(
                files=self._few(self.not_repointed, "; ", SHOW_ERRORS)))
        if self.errors:
            n = len(self.errors)
            out.append(ngettext("⚠ {n} file not copied: {files}", "⚠ {n} files not copied: {files}", n).format(
                n=n, files=self._few(self.errors, "; ", SHOW_ERRORS)))
        return out


def check(old: Path, new: Path = ROOT) -> str:
    """"" when old can be imported from, else why not (translated)."""
    try:
        o, n = old.resolve(), new.resolve()
    except OSError:
        return _("⚠ {folder} can't be read.").format(folder=old)
    if not o.is_dir():
        return _("⚠ {folder} is not a folder.").format(folder=old)
    if os.path.normcase(str(o)) == os.path.normcase(str(n)):
        return _("⚠ That is this Honkai Studio folder: pick the folder of the previous version.")
    if _inside(str(o), n) is not None or _inside(str(n), o) is not None:
        return _("⚠ Pick the previous version's own folder (the one with Honkai Studio.bat), not a folder inside or "
                 "around this one.")
    if not (o / "main.py").is_file() or not (o / "videomaker").is_dir():
        return _("⚠ {folder} is not a Honkai Studio folder (no main.py / videomaker there): pick the folder that holds "
                 "Honkai Studio.bat.").format(folder=old)
    return ""


def _plain_name(n) -> bool:
    """A single folder name (no "", ".", "..", slash, drive or stream)."""
    return isinstance(n, str) and n not in ("", ".", "..") and Path(n).name == n and ":" not in n


def _app_folder(d: Path) -> bool:
    """A folder of the app itself (code, docs, translations…), not a preset folder (projects, Intro / Outro music,
    Output with its .youtube.json files)."""
    try:
        if not d.is_dir():
            return False
        for f in d.iterdir():
            if f.suffix.lower() in APP_SUFFIXES and f.is_file():
                return True
            if f.is_dir() and not _linked(f) and any(g.suffix.lower() in CODE_SUFFIXES and g.is_file()
                                                     for g in f.iterdir()):
                return True
    except OSError:
        return True
    return False


def _preset_names(*roots: Path) -> list[str]:
    """The preset folders named in the roots' rules.json: plain names only, never one of the app's own folders."""
    names = []
    for r in roots:
        d = _read_json(r / "rules.json")
        presets = d.get("presets") if isinstance(d, dict) else None
        for k in presets if isinstance(presets, dict) else ():
            if _plain_name(k) and k not in names and k.lower() not in SKIP_PARTS \
                    and not any(_app_folder(root / k) for root in roots):
                names.append(k)
    return names


def _sources(old: Path, new: Path, folders: list[Path] | None = None) -> list[tuple[Path, Path]]:
    """(file in old, where it goes in new) for every file of yours. Writes nothing: folders (when given) gets the
    folders of yours to create in new (an empty folder of yours exists there too)."""
    out: list[tuple[Path, Path]] = []

    def tree(folder: Path, skip_output: bool = False):
        if not folder.is_dir() or _linked(folder):
            return
        rel_folder = folder.relative_to(old)
        if _skipped(rel_folder):
            return
        if folders is not None:
            folders.append(new / rel_folder)
        for top, dirs, names in os.walk(folder, followlinks=False):
            here = Path(top)
            dirs[:] = [d for d in dirs if not _linked(here / d)
                       and not (skip_output and here == folder and d.lower() == OUTPUT)]
            for name in names:
                f = here / name
                rel = f.relative_to(old)
                if _skipped(rel) or _linked(f) or not f.is_file():
                    continue
                out.append((f, new / rel))

    for pat in USER_FILES:
        for f in old.glob(pat):
            if f.is_file() and not _linked(f):
                out.append((f, new / f.relative_to(old)))
    for pat in USER_FOLDERS:
        for d in old.glob(pat):
            tree(d)
    tdir = old / TEMPLATES
    if tdir.is_dir():
        for d in sorted(tdir.iterdir()):
            if d.is_dir() and not _linked(d) and not (new / TEMPLATES / d.name).exists() \
                    and not any(fnmatch.fnmatch(d.name, p) for p in SHIPPED_TEMPLATES):
                tree(d)
    for name in _preset_names(old, new):              # projects, intro / outro music (not the rendered videos)
        tree(old / name, skip_output=True)
    seen, unique = set(), []
    for src, dst in out:
        k = os.path.normcase(str(dst))
        if k not in seen:
            seen.add(k)
            unique.append((src, dst))
    return unique


def _repointed_same(src: Path, dst: Path, old: Path, new: Path) -> bool:
    """dst already is src with its paths pointed here (an earlier import of the same file)."""
    if dst.suffix.lower() not in REPOINT_SUFFIXES:
        return False
    a, b = _read_json(src), _read_json(dst)
    return a is not MISSING and b is not MISSING and repoint(a, old, new) == b


def _merge_deleted(src: Path, dst: Path, rel: str, rep: Report) -> bool | None:
    """A .deleted.json both folders have: this folder's entries, then the old folder's ones it lacks (nothing is
    lost, so no .before-import copy). None when one of them isn't a JSON list (then copied like any file)."""
    mine, here = _read_json(src), _read_json(dst)
    if not isinstance(mine, list) or not isinstance(here, list):
        return None
    out = here + [x for x in mine if x not in here]
    if out == here:
        return False
    _write_json(dst, out, dst.read_text(encoding="utf-8"))
    rep.merged.append(rel)
    return True


def _copy(src: Path, dst: Path, rel: str, rep: Report, old: Path | None = None, new: Path | None = None) -> bool:
    try:
        if dst.exists():
            if same_file(src, dst) or (old is not None and _repointed_same(src, dst, old, new)):
                return False
            if any(fnmatch.fnmatch(rel, p) for p in DELETED):
                done = _merge_deleted(src, dst, rel, rep)
                if done is not None:
                    return done
            keep = _backup(dst)                       # never written over: a later import adds -2, -3…
            rep.replaced.append(_rel_like(rel, keep))
        dst.parent.mkdir(parents=True, exist_ok=True)
        _atomic_copy(src, dst)
        rep.copied += 1
        return True
    except OSError as e:
        if disk_full(e):
            raise DiskFull(e.errno, e.strerror, rel) from e
        rep.errors.append(f"{rel} ({e.strerror or e})")
        return False


def _rel_like(rel: str, path: Path) -> str:
    """rel's folder + path's name (the backup's path relative to the app folder)."""
    parent = rel.rpartition("/")[0]
    return f"{parent}/{path.name}" if parent else path.name


def _merge_file(old: Path, new: Path, rel: str, rep: Report):
    mine_p, new_p = old / rel, new / rel
    if not mine_p.is_file() or not new_p.is_file() or same_file(mine_p, new_p):
        return
    mine, theirs = _read_json(mine_p), _read_json(new_p)
    if mine is MISSING or theirs is MISSING:          # not JSON (hand-edited badly?): keep both
        return _keep_previous(mine_p, new_p, rel, rep)
    if mine == theirs:
        return
    base_p = old / BASE_DIR / rel
    base = _read_json(base_p) if base_p.is_file() else UNKNOWN
    if base is UNKNOWN:
        if rel == "rules.json" and not (old / "rules.json.bak").exists():
            return                                    # never edited in the app (it keeps rules.json.bak when it does)
        if rel.endswith("/template.json"):
            return _keep_previous(mine_p, new_p, rel, rep)
    merged = merge(base, mine, theirs)
    if merged == theirs:
        return
    try:
        like = new_p.read_text(encoding="utf-8")
        own_base = new / BASE_DIR / rel               # this folder's file already edited here: keep that copy first
        if not own_base.is_file() or _read_json(own_base) != theirs:
            rep.replaced.append(_rel_like(rel, _backup(new_p)))
        _write_json(new_p, merged, like)
        rep.merged.append(rel)
    except OSError as e:
        if disk_full(e):
            raise DiskFull(e.errno, e.strerror, rel) from e
        rep.errors.append(f"{rel} ({e.strerror or e})")


def _keep_previous(mine_p: Path, new_p: Path, rel: str, rep: Report):
    try:
        _atomic_copy(mine_p, backup_name(new_p, "previous"))
        rep.previous.append(rel)
    except OSError as e:
        if disk_full(e):
            raise DiskFull(e.errno, e.strerror, rel) from e
        rep.errors.append(f"{rel} ({e.strerror or e})")


def editable_files(root: Path) -> list[str]:
    """The EDITABLE files present in root, as posix paths relative to it."""
    out = []
    for pat in EDITABLE:
        for f in sorted(root.glob(pat)):
            if f.is_file():
                out.append(f.relative_to(root).as_posix())
    return out


@dataclass
class Plan:
    """What an import would copy, measured before it starts (nothing written)."""
    old: Path
    new: Path
    files: list[tuple[Path, Path]]
    folders: list[Path]
    total: int                                # bytes of the files to copy
    need: int                                 # bytes it may write (copies + backups of this folder's files)
    free: int | None                          # free bytes on this folder's drive (None: unknown)

    @property
    def enough(self) -> bool:
        return self.free is None or self.free >= self.need + max(MARGIN, self.need // 20)

    def refusal(self) -> str:
        """"" when there is room, else why the import doesn't start (translated)."""
        if self.enough:
            return ""
        return _("⚠ Not enough space on this folder's drive: the import needs about {need} (and some room to spare), "
                 "{free} is free. Free some space, then try again.").format(
            need=size_text(self.need), free=size_text(self.free or 0))


def plan(old: Path, new: Path = ROOT) -> Plan:
    """List what run(old) would copy and how much room it needs. Reads only."""
    old, new = Path(old), Path(new)
    folders: list[Path] = []
    files = _sources(old, new, folders)
    total = need = 0
    for src, dst in files:
        try:
            n = src.stat().st_size
        except OSError:
            continue
        total += n
        try:
            d = dst.stat().st_size
        except OSError:
            need += n                         # a new file here
            continue
        if d != n:                            # (a same-size file is probably the same: nothing written)
            need += n + d                     # the copy + this folder's copy kept as .before-import
    try:
        free = shutil.disk_usage(new).free
    except OSError:
        free = None
    return Plan(old, new, files, folders, total, need, free)


def run(old: Path, new: Path = ROOT, progress: Callable[[str], None] | None = None,
        stop: Callable[[], bool] | None = None, plan_: Plan | None = None) -> Report:
    """Copy and merge everything of yours from old into new (see the module text). old is only read.
    stop() is asked between two files: True ends the import there (the files copied stay; report.cancelled).
    A full drive ends it too (report.full). plan_ = plan(old, new) already made (else made here)."""
    old, new = Path(old), Path(new)
    rep = Report()
    say = progress or (lambda m: None)
    stop = stop or (lambda: False)
    pl = plan_ if plan_ is not None else plan(old, new)
    files = pl.files
    upto = 0                                  # files[:upto] are done (copied or already the same here)
    try:
        for d in pl.folders:
            d.mkdir(parents=True, exist_ok=True)
        done, t0, last = 0, time.monotonic(), 0.0
        for i, (src, dst) in enumerate(files):
            if stop():
                rep.cancelled = True
                break
            now = time.monotonic()
            if i == 0 or now - last > 0.25:
                last = now
                left = ""
                if done and pl.total and now - t0 > 3:
                    left = time_left_text((now - t0) / done * (pl.total - done))
                say(_("Copying your files… {done} of {total}, {n} / {count} files").format(
                    done=size_text(done), total=size_text(pl.total), n=i, count=len(files))
                    + (" · " + left if left else ""))
            _copy(src, dst, dst.relative_to(new).as_posix(), rep, old, new)
            upto = i + 1
            try:
                done += src.stat().st_size
            except OSError:
                pass
        if not rep.cancelled and stop():
            rep.cancelled = True
        if not rep.cancelled:
            say(_("Merging the files you edited in the app…"))
            for rel in editable_files(new):
                _merge_file(old, new, rel, rep)
    except DiskFull as e:
        rep.full = e.filename or ""
    # stopped or not, the settings / projects already here must not keep pointing at the old folder
    say(_("Pointing your settings at this folder…"))
    _repoint_files(files[:upto], old, new, rep)
    return rep


def _repoint_files(pairs, old: Path, new: Path, rep: Report):
    """Rewrites the old-folder paths in the copied settings / projects (USER_FILES JSON, REPOINT_SUFFIXES)."""
    for _src, dst in pairs:
        if dst.suffix.lower() not in REPOINT_SUFFIXES or (dst.suffix.lower() == ".json"
                                                          and not any(dst.relative_to(new).match(p) for p in USER_FILES)):
            continue
        try:
            text = dst.read_text(encoding="utf-8")
            data = json.loads(text)
        except (OSError, ValueError):
            continue
        moved = repoint(data, old, new)
        if moved != data:
            try:
                _write_json(dst, moved, text)
                rep.repointed.append(dst.relative_to(new).as_posix())
            except OSError as e:
                rep.not_repointed.append(f"{dst.relative_to(new).as_posix()} ({e.strerror or e})")
