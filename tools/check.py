"""Quick checks after a change (there is no test suite).

    .venv\\Scripts\\python tools\\check.py            compile every .py, then compare readings with the saved ones
    .venv\\Scripts\\python tools\\check.py --save     read everything again and save the results as the expected ones
    .venv\\Scripts\\python tools\\check.py --compile  only compile
(each prints a one-line summary of the interface translations too: tools/i18n_check.py)

What is read comes from checks.json at the root (yours, not shared: it lists your own files):

    {
      "identify":  ["C:/Videos/BH3 test set", "C:/Videos/one take.mkv"],   recordings (files or folders)
      "charsheet": ["C:/Pictures/HSR Char Sheet"],                        character cards (files or folders)
      "cards":     "C:/Videos/cards",                                    optional card folder for identify
      "expected":  {...}                                                    written by --save
    }

Identify links names to a card: "cards" if set, else tools/check_cards (a small test card kept in git,
text only), never the live card folder. A missing checks.json is created with empty lists. Recordings are read without the cache (slow but
honest: a cached answer would hide a broken reader). Only differences are printed.
"""
from __future__ import annotations

import json
import py_compile
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECKS = ROOT / "checks.json"
SKIP = {".venv", "__pycache__", ".git"}
VIDEO = {".mkv", ".mp4", ".webm", ".mov"}
PICTURE = {".png", ".jpg", ".jpeg", ".webp"}


def compile_all() -> int:
    bad = 0
    files = [p for p in ROOT.rglob("*.py")
             if not any(part in SKIP or part.startswith("_backup") for part in p.relative_to(ROOT).parts)]
    for p in files:
        try:
            py_compile.compile(str(p), doraise=True, cfile=None)
        except py_compile.PyCompileError as e:
            bad += 1
            print(f"COMPILE  {p.relative_to(ROOT)}: {e.msg.strip()}")
    print(f"compile: {len(files) - bad}/{len(files)} ok")
    return bad


def expand(entries: list[str], exts: set[str]) -> list[Path]:
    out = []
    for e in entries:
        p = Path(e)
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.suffix.lower() in exts)
        elif p.is_file():
            out.append(p)
        else:
            print(f"MISSING  {e}")
    return out


def read_identify(files: list[Path], cards: str | None = None) -> dict:
    from videomaker.engine import PresetBook, default_rules_path
    from videomaker import identify
    card_folder = cards or str(ROOT / "tools" / "check_cards")
    book = PresetBook(default_rules_path())
    dj = book.description(book.names[0])[0].get("descriptions_json")
    out = {}
    for f in files:
        t = time.time()
        i = identify.identify(str(f), None, card_folder, dj, use_cache=False)
        out[str(f)] = f"{i.kind} | {i.summary()}"
        print(f"  read {f.name}  [{time.time() - t:.0f}s]", flush=True)
    return out


def read_charsheet(files: list[Path]) -> dict:
    from videomaker import charsheet
    return {str(f): (lambda r: f"E{r[0]} S{r[1]}" if r else "not read")(charsheet.read(f)) for f in files}


def i18n_summary():
    """One line from tools/i18n_check.py (texts per language); never fails the check."""
    try:
        sys.path.insert(0, str(ROOT / "tools"))
        import i18n_check
        i18n_check.main(["--summary"])
    except Exception as e:
        print(f"i18n: not checked ({e})")


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.path.insert(0, str(ROOT))
    bad = compile_all()
    i18n_summary()
    if "--compile" in argv:
        return 1 if bad else 0
    if not CHECKS.exists():
        CHECKS.write_text(json.dumps({"identify": [], "charsheet": [], "expected": {}}, indent=2), encoding="utf-8")
        print(f"made {CHECKS.name}: list your test recordings / cards in it, then run with --save")
        return 1 if bad else 0
    cfg = json.loads(CHECKS.read_text(encoding="utf-8-sig"))
    now = {}
    sheets = expand(cfg.get("charsheet", []), PICTURE)
    if sheets:
        now["charsheet"] = read_charsheet(sheets)
    videos = expand(cfg.get("identify", []), VIDEO)
    if videos:
        print(f"identify: {len(videos)} recording(s), no cache…")
        now["identify"] = read_identify(videos, cfg.get("cards"))
    if "--save" in argv:
        cfg["expected"] = now
        CHECKS.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"saved {sum(len(v) for v in now.values())} expected readings in {CHECKS.name}")
        return 1 if bad else 0
    want = cfg.get("expected", {})
    for kind, got in now.items():
        diff = 0
        for f, v in got.items():
            w = want.get(kind, {}).get(f)
            if w is None:
                print(f"NEW      {kind}  {Path(f).name}: {v}   (run --save to keep it)")
            elif w != v:
                diff += 1
                print(f"CHANGED  {kind}  {Path(f).name}: was {w!r}, now {v!r}")
        print(f"{kind}: {len(got) - diff}/{len(got)} as before")
        bad += diff
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
