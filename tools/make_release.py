"""Build dist/Honkai_Studio-<version>.zip from the files git tracks (stdlib only).

    python tools\\make_release.py [--version 1.0]    (default: today's date)

Only tracked files go in, so untracked / ignored user files, secrets and game art can never be included.
A safety check also refuses if a tracked path matches the never-ship list (see CLAUDE.md rule 13).
"""
import argparse
import datetime
import fnmatch
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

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
    ap.add_argument("--version", default=datetime.date.today().isoformat())
    args = ap.parse_args()
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    files = [f for f in out.decode("utf-8").split("\0") if f]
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
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if dirty:
        print("Note: uncommitted changes exist; the zip uses the working-tree copy of tracked files.")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    name = f"Honkai_Studio-{args.version}"
    target = dist / f"{name}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            p = ROOT / f
            if p.is_file():
                z.write(p, f"{name}/{f}")
    print(f"{target}: {len(files)} files, {target.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
