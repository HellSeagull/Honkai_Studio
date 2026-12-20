"""Build dist/Honkai_Studio-<version>.zip from the files git tracks (stdlib only).

    python tools\\make_release.py [--version 1.2.0]    (default: studio/version.py VERSION)

Only tracked files go in, so untracked / ignored user files, secrets and game art can never be included.
A safety check also refuses if a tracked path matches the never-ship list (see CLAUDE.md rule 13). Dev-only files
(DEV_ONLY) stay out. The zip's top folder is always Honkai_Studio\\ (no version or date in it), and it carries
.release\\base\\: copies of the files the app lets users edit (studio/migrate.py EDITABLE), so the next version's
Settings › Update › Import can tell the user's changes from this release's.
"""
import argparse
import fnmatch
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from studio import migrate  # noqa: E402  (stdlib only)
from studio.version import VERSION  # noqa: E402

TOP = "Honkai_Studio"                         # the zip's top folder: the same for every version
DEV_ONLY = {"CLAUDE.md", "USER_FRIENDLY_TODO.md"}   # + every .gitignore

# Patterns are matched against the whole path and against each path segment / the file name.
NEVER = [
    "youtube/client_secret.json", "youtube/token.json", "youtube/upload.log",
    "Card_Maker/secrets/*", "*.xcf", "*.lnk", "*.log", "*.vmproj", "*.mp3", "*.wav", "*.flac", "*.mkv", "*.mp4",
    "*.webm", "*.pyc",
    "user_settings.json", "studio.json", "creator.json", "musicvideo.json", "history.json", "checks.json",
    "reminders.json", "Recorder/config.json", "rules.json.bak",
    "animestudio/work/*", "animestudio/bin/*", "study/cache/*", "study/library/*", ".venv/*", "dist/*",
    "Template_Generator/games/*/pictures/*", "Template_Generator/output/*", "Template_Generator/kits/*",
    "Template_Generator/tools/realesrgan/*", "BG_Remover/models/*", "Card_Maker/data/*", "Card_Maker/saves/*",
    "icons/background.jpg", "icons/backgrounds/*", "icons/source.png", "_backup*",
]


def forbidden(path: str):
    parts = path.split("/")
    for pat in NEVER:
        if fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(parts[-1], pat):
            return pat
        if any(fnmatch.fnmatch(part, pat) for part in parts[:-1]):
            return pat
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default=VERSION)
    args = ap.parse_args()
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    files = [f for f in out.decode("utf-8").split("\0") if f]
    files = [f for f in files if f not in DEV_ONLY and f.split("/")[-1] != ".gitignore"]
    bad = [(f, forbidden(f)) for f in files if forbidden(f)]
    if bad:
        for f, pat in bad:
            print(f"REFUSED: tracked file {f} matches never-ship pattern {pat}")
        sys.exit(1)
    # interface translations ship with the app: a lang/*.json left untracked would be missing from the zip
    loose = [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "lang").glob("*.json"))
             if p.relative_to(ROOT).as_posix() not in files]
    if loose:
        print("Note: not tracked, so not in the zip (git add them): " + ", ".join(loose))
    # code not added to git would be missing from the zip (an import of it fails on the user's machine)
    new_code = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "--", "*.py"], cwd=ROOT,
                              capture_output=True, text=True).stdout.split()
    if new_code:
        print("WARNING: .py files not tracked, so not in the zip (git add them): " + ", ".join(new_code))
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if dirty:
        print("Note: uncommitted changes exist; the zip uses the working-tree copy of tracked files.")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    target = dist / f"Honkai_Studio-{args.version}.zip"
    base = [f for f in files if any(fnmatch.fnmatch(f, pat) for pat in migrate.EDITABLE)]
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            p = ROOT / f
            if p.is_file():
                z.write(p, f"{TOP}/{f}")
        for f in base:                        # what this release shipped, for the next version's import
            z.write(ROOT / f, f"{TOP}/{migrate.BASE_DIR}/{f}")
    print(f"{target}: {len(files)} files (+{len(base)} base copies), {target.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
