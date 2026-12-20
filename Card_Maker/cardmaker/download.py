"""Downloads the Star Rail game data Card Maker needs (Mar-7th/StarRailRes) into data/StarRailRes, without git.

Only the folders the card uses are fetched (FOLDERS, about 760 MB; the whole repository is several GB):
GitHub's file list (one API call) gives every file and its git hash, then each file comes from
raw.githubusercontent.com. If the API refuses (rate limit), the repository's archive zip is used instead
and only FOLDERS are unpacked from it.

Everything is written to a staging folder next to data/StarRailRes first:
- first download: the staging folder is renamed to data/StarRailRes in one step once complete;
- update: only new or changed files are downloaded, then each is moved over the old one.
A cancelled or failed run leaves data/StarRailRes as it was. `.download.json` in it remembers each file's hash.
A git checkout of StarRailRes (older installs) is left to git: see update-data.bat.

Stdlib only. `python -m cardmaker.download` (from Card_Maker) runs it in the console. Messages here are English
(CLI / log text): the page translates by DownloadError.kind.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path, PurePosixPath

from .data import APP_DIR, FILES, RES

REPO = "Mar-7th/StarRailRes"
BRANCH = "master"
SOURCE_URL = f"https://github.com/{REPO}"
TREE_URL = f"https://api.github.com/repos/{REPO}/git/trees/{BRANCH}?recursive=1"
RAW_URL = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/{{path}}"
ZIP_URL = f"https://codeload.github.com/{REPO}/zip/refs/heads/{BRANCH}"
# what the card uses (same list as the old git sparse checkout)
FOLDERS = ["icon/avatar", "icon/character", "icon/element", "icon/light_cone", "icon/path", "icon/property",
           "icon/relic", "icon/skill", "image/character_portrait", "image/light_cone_portrait",
           "index_new/en", "index_new/fr"]
APPROX_MB = 760                       # size of FOLDERS (December 2026), shown before the download starts
ZIP_GUESS = 3 * 2 ** 30               # free space asked for the archive fallback when GitHub sends no size
MANIFEST = ".download.json"
DATA_DIR = APP_DIR / "data"
TIMEOUT = 30
WORKERS = 8
UA = "HonkaiStudio-CardMaker"


class DownloadError(Exception):
    """kind: offline | http | space | disk | bad | cancelled. str(e) = English detail."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(detail or kind)
        self.kind, self.detail = kind, detail


def is_ready(lang: str = "en") -> bool:
    """Is the data there (the game tables the card reads)?"""
    return all((RES / "index_new" / lang / f"{f}.json").is_file() for f in FILES)


def is_git_checkout() -> bool:
    return (RES / ".git").exists()


# ------------------------------------------------------------------ helpers
def wanted(path: str) -> bool:
    return any(path.startswith(f + "/") for f in FOLDERS)


def safe_rel(path: str) -> PurePosixPath:
    """A repository path made safe to join under a folder: no absolute path, drive, '..' or backslash tricks."""
    if not path or "\\" in path or ":" in path or "\x00" in path:
        raise DownloadError("bad", f"unsafe path in the download: {path!r}")
    p = PurePosixPath(path)
    if p.is_absolute() or any(part in ("", ".", "..") for part in p.parts):
        raise DownloadError("bad", f"unsafe path in the download: {path!r}")
    return p


def inside(root: Path, rel: PurePosixPath) -> Path:
    """root/rel, checked to stay under root (string check: no file system lookups while files are written)."""
    base = os.path.abspath(root)
    dest = os.path.abspath(os.path.join(base, *rel.parts))
    if os.path.commonpath([base, dest]) != base or dest == base:
        raise DownloadError("bad", f"unsafe path in the download: {rel}")
    return Path(dest)


def git_blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _open(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def _net_error(e: BaseException) -> DownloadError:
    if isinstance(e, DownloadError):
        return e
    if isinstance(e, urllib.error.HTTPError):
        return DownloadError("http", f"HTTP {e.code} {e.reason} ({e.url})")
    if isinstance(e, (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, socket.gaierror)):
        reason = getattr(e, "reason", e)
        return DownloadError("offline", f"could not reach GitHub: {reason}")
    if isinstance(e, OSError):
        return DownloadError("disk", str(e))
    return DownloadError("bad", f"{type(e).__name__}: {e}")


def read_manifest() -> dict:
    try:
        return json.loads((RES / MANIFEST).read_text(encoding="utf-8")).get("files") or {}
    except (OSError, ValueError, AttributeError):
        return {}


def _write_manifest(root: Path, files: dict):
    tmp = root / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps({"source": SOURCE_URL, "branch": BRANCH, "files": files}, indent=0), encoding="utf-8")
    os.replace(tmp, root / MANIFEST)


# ------------------------------------------------------------------ listing
def list_files() -> list[tuple[str, str, int]] | None:
    """(path, git sha, size) of every wanted file, from GitHub's API. None if the API refuses (rate limit) or
    cuts the list short: use the archive instead."""
    try:
        with _open(TREE_URL) as r:
            j = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            return None
        raise _net_error(e) from e
    except Exception as e:
        raise _net_error(e) from e
    if j.get("truncated") or not isinstance(j.get("tree"), list):
        return None
    out = [(t["path"], t["sha"], int(t.get("size") or 0)) for t in j["tree"]
           if t.get("type") == "blob" and wanted(t.get("path", ""))]
    for path, _sha, _size in out:
        safe_rel(path)
    if not any(p.startswith("index_new/en/") for p, _s, _z in out):
        raise DownloadError("bad", "the file list from GitHub has no index_new/en (has StarRailRes changed?)")
    return out


# ------------------------------------------------------------------ the download
class _Progress:
    def __init__(self, total: int, progress):
        self.total, self.done, self.cb = total, 0, progress
        self.lock = threading.Lock()

    def add(self, n: int):
        with self.lock:
            self.done += n
            done = self.done
        if self.cb:
            self.cb(done, self.total)


def _check_space(need: int, why: str = ""):
    try:
        free = shutil.disk_usage(DATA_DIR).free
    except OSError:
        return
    if free < need * 1.1 + 50 * 2 ** 20:
        raise DownloadError("space", f"{need / 2 ** 20:.0f} MB needed, {free / 2 ** 20:.0f} MB free"
                            + (f"; {why}" if why else ""))


def _get_file(path: str, sha: str, dest: Path, prog: _Progress, stop):
    last = None
    for _attempt in range(3):
        if stop and stop():
            raise DownloadError("cancelled")
        got = 0
        try:
            with _open(RAW_URL.format(path=urllib.parse.quote(path))) as r:
                data = bytearray()
                while True:
                    if stop and stop():
                        raise DownloadError("cancelled")
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    data += chunk
                    got += len(chunk)
                    prog.add(len(chunk))
            data = bytes(data)
            if sha and git_blob_sha(data) != sha:
                raise DownloadError("bad", f"{path}: downloaded file does not match GitHub's hash")
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".part")
            tmp.write_bytes(data)
            os.replace(tmp, dest)
            return
        except DownloadError as e:
            prog.add(-got)
            if e.kind == "cancelled":
                raise
            last = e
        except Exception as e:
            prog.add(-got)
            last = _net_error(e)
            if last.kind == "disk":
                raise last from e
    raise last


def _from_api(entries, stage: Path, status, progress, stop) -> dict:
    have = read_manifest() if RES.exists() else {}

    def current(p: str) -> str | None:                    # hash of the copy on disk (manifest, else read it)
        f = RES / Path(*safe_rel(p).parts)
        if not f.is_file():
            return None
        return have.get(p) or git_blob_sha(f.read_bytes())

    todo = [(p, s, z) for p, s, z in entries if current(p) != s] if RES.exists() else list(entries)
    total = sum(z for _p, _s, z in todo)
    _check_space(total)
    if status:
        status(f"Downloading {len(todo)} files ({total / 2 ** 20:.0f} MB)…" if todo else "Already up to date.")
    prog = _Progress(total, progress)
    jobs = [(p, s, inside(stage, safe_rel(p))) for p, s, _z in todo]   # all checked before anything is written
    with ThreadPoolExecutor(WORKERS) as pool:
        futs = [pool.submit(_get_file, p, s, dest, prog, stop) for p, s, dest in jobs]
        try:
            for f in as_completed(futs):
                f.result()
        except BaseException:
            for f in futs:
                f.cancel()
            raise
    return {p: s for p, s, _z in entries}


def _from_zip(stage: Path, status, progress, stop) -> dict:
    """Fallback: the whole repository archive, then only FOLDERS unpacked (hashes computed here). The archive is
    removed whatever happens (done, cancelled, failed while downloading or unpacking)."""
    arc = stage.parent / (stage.name + ".zip")
    if status:
        status("Downloading the StarRailRes archive (the whole repository: several GB)…")
    try:
        try:
            with _open(ZIP_URL) as r:
                total = int(r.headers.get("Content-Length") or 0)
                # the archive + what is unpacked from it; GitHub often sends no size: assume ZIP_GUESS
                _check_space(total + APPROX_MB * 2 ** 20 if total else ZIP_GUESS,
                             "" if total else "GitHub did not send the archive's size, so 3 GB is asked for")
                with open(arc, "wb") as out:
                    done = 0
                    while True:
                        if stop and stop():
                            raise DownloadError("cancelled")
                        chunk = r.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total)
        except Exception as e:
            raise _net_error(e) from e
        if status:
            status("Unpacking…")
        files = {}
        try:
            with zipfile.ZipFile(arc) as z:
                members = []
                for info in z.infolist():
                    name = info.filename
                    top, _sep, rest = name.partition("/")      # "StarRailRes-master/<path>"
                    if info.is_dir() or not rest or not wanted(rest):
                        continue
                    if not top or (info.external_attr >> 16) & 0o170000 == 0o120000:   # symlinks: skipped
                        continue
                    members.append((info, safe_rel(rest)))
                total = sum(i.file_size for i, _r in members)
                _check_space(total)
                prog = _Progress(total, progress)
                for info, rel in members:
                    if stop and stop():
                        raise DownloadError("cancelled")
                    data = z.read(info)
                    dest = inside(stage, rel)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(data)
                    files[str(rel)] = git_blob_sha(data)
                    prog.add(len(data))
        except zipfile.BadZipFile as e:
            raise DownloadError("bad", f"the archive is damaged: {e}") from e
    finally:
        try:
            arc.unlink()
        except OSError:
            pass
    if not any(p.startswith("index_new/en/") for p in files):
        raise DownloadError("bad", "the archive has no index_new/en (has StarRailRes changed?)")
    return files


def _install(stage: Path, files: dict):
    """Staging folder -> data/StarRailRes: a rename when it is new, else file by file over the old copy."""
    if not RES.exists():
        _write_manifest(stage, files)
        os.replace(stage, RES)                            # one step: there is no half-written data folder
        return
    for f in sorted(stage.rglob("*")):
        if f.is_file():
            rel = f.relative_to(stage)
            dest = RES / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(f, dest)
    _write_manifest(RES, {**read_manifest(), **files})


def _clear_old_stages():
    """Staging folders a closed window left behind (ours only: .StarRailRes-*, untouched for a day)."""
    import time
    for d in DATA_DIR.glob(".StarRailRes-*"):
        try:
            if time.time() - d.stat().st_mtime > 86400:
                shutil.rmtree(d, ignore_errors=True) if d.is_dir() else d.unlink()
        except OSError:
            pass


def download(status=None, progress=None, stop=None) -> int:
    """Gets or updates data/StarRailRes. status(text), progress(done_bytes, total_bytes; total 0 = unknown),
    stop() -> True to cancel. Returns the number of files written. Raises DownloadError."""
    if is_git_checkout():
        raise DownloadError("bad", "data/StarRailRes is a git checkout: update it with git (update-data.bat)")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    _clear_old_stages()
    stage = Path(tempfile.mkdtemp(prefix=".StarRailRes-", dir=DATA_DIR))   # same drive: renames are atomic
    try:
        if status:
            status("Listing the files on GitHub…")
        entries = list_files()
        if entries is not None:
            files = _from_api(entries, stage, status, progress, stop)
        else:
            files = _from_zip(stage, status, progress, stop)
        if stop and stop():
            raise DownloadError("cancelled")
        n = sum(1 for f in stage.rglob("*") if f.is_file())
        try:
            _install(stage, files)
        except OSError as e:
            raise DownloadError("disk", str(e)) from e
        if not is_ready():
            raise DownloadError("bad", "the download finished but the game tables are missing")
        return n
    finally:
        if stage.exists():                                # our own staging folder only
            shutil.rmtree(stage, ignore_errors=True)


def main() -> int:
    import sys
    if is_git_checkout():
        print("data/StarRailRes is a git checkout: use git pull --depth 1 in it (update-data.bat does).")
        return 1
    print(f"Star Rail game data from {SOURCE_URL} (about {APPROX_MB} MB the first time, only changes after).")
    last = [-1]

    def prog(done, total):
        pct = int(done * 100 / total) if total else -1
        if pct != last[0] and (pct % 5 == 0 or pct < 0):
            last[0] = pct
            sys.stdout.write(f"\r  {done / 2 ** 20:.0f} / {total / 2 ** 20:.0f} MB ({pct}%)   " if total
                             else f"\r  {done / 2 ** 20:.0f} MB   ")
            sys.stdout.flush()

    try:
        n = download(status=print, progress=prog)
    except DownloadError as e:
        print(f"\nDownload failed ({e.kind}): {e}")
        return 1
    except KeyboardInterrupt:
        print("\nCancelled: data/StarRailRes was left as it was.")
        return 1
    print(f"\nDone: {n} files written to {RES}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
