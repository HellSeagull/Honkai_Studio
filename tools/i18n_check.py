"""Interface translations: which texts of the code each lang/<code>.json lacks, and which it no longer needs.

    python tools\\i18n_check.py              list missing / unused / untranslated keys per language
    python tools\\i18n_check.py --update     add the missing keys (empty = English until translated), sort the file
    python tools\\i18n_check.py --prune      with --update: also drop the keys the code no longer uses
    python tools\\i18n_check.py --summary    one line per language (tools/check.py prints it)
    python tools\\i18n_check.py --lang fr    only that language

The texts are read from every .py file (not _backup*, .venv, animestudio/work): the literal first argument of
_("…") and N_("…"), and both literals of ngettext("…", "…", n). Also reported: a translation whose {placeholders}
differ from the English ones (it would break .format()), and a function that calls _() but also assigns to _
(for a, _ in …): that makes _ a local name there, and _() fails. Stdlib only.
"""
from __future__ import annotations

import argparse
import ast
import json
import string
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LANG = ROOT / "lang"
SKIP = {".venv", "__pycache__", ".git", "node_modules", "dist"}
SKIP_PATHS = ("animestudio/work",)
CALLS = {"_": 1, "N_": 1, "ngettext": 2}          # function -> how many leading literal arguments are keys


def py_files() -> list[Path]:
    out = []
    for p in ROOT.rglob("*.py"):
        rel = p.relative_to(ROOT)
        if any(part in SKIP or part.startswith("_backup") for part in rel.parts):
            continue
        if any(rel.as_posix().startswith(s) for s in SKIP_PATHS):
            continue
        out.append(p)
    return sorted(out)


def _assigns_underscore(fn: ast.AST) -> int:
    """Line of an assignment to _ in fn's own scope (not in nested functions / lambdas / comprehensions), or 0."""
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef, ast.ListComp,
                             ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        if isinstance(node, ast.Name) and node.id == "_" and isinstance(node.ctx, ast.Store):
            return node.lineno
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any((a.asname or a.name) == "_" for a in node.names):
            continue
        stack.extend(ast.iter_child_nodes(node))
    return 0


def _calls_underscore(fn: ast.AST) -> bool:
    for node in ast.walk(fn):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_":
            return True
    return False


def scan() -> tuple[dict[str, list[str]], list[str]]:
    """({key: ["file:line", …]}, [problems found in the code])."""
    keys: dict[str, list[str]] = {}
    problems: list[str] = []
    for p in py_files():
        rel = p.relative_to(ROOT).as_posix()
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=rel)
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue                               # tools/check.py reports what doesn't compile
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in CALLS:
                for arg in node.args[:CALLS[node.func.id]]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        keys.setdefault(arg.value, []).append(f"{rel}:{node.lineno}")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _calls_underscore(node):
                line = _assigns_underscore(node)
                if line:
                    problems.append(f"{rel}:{line}: {node.name}() assigns to _ but also calls _(): rename the "
                                    "throwaway variable (_x)")
    return keys, problems


def fields(s: str) -> set[str]:
    try:
        return {f for _t, f, _s, _c in string.Formatter().parse(s) if f is not None}
    except ValueError:
        return {"<bad braces>"}


def read_lang(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError) as e:
        print(f"{path.name}: can't be read ({e})")
        return {}


def write_lang(path: Path, data: dict):
    meta = {k: data[k] for k in sorted(data) if k.startswith("_")}
    body = {k: data[k] for k in sorted((k for k in data if not k.startswith("_")), key=lambda k: (k.lower(), k))}
    path.write_text(json.dumps({**meta, **body}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check lang/*.json against the texts of the code.")
    ap.add_argument("--update", action="store_true", help="add missing keys (empty) and sort the files")
    ap.add_argument("--prune", action="store_true", help="with --update: drop unused keys")
    ap.add_argument("--summary", action="store_true", help="one line per language")
    ap.add_argument("--lang", help="only this language code")
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(errors="replace")    # a console that can't show ✕ or … still gets the report
    except (AttributeError, ValueError):
        pass
    keys, problems = scan()
    files = sorted(LANG.glob("*.json")) if LANG.is_dir() else []
    if a.lang:
        files = [f for f in files if f.stem == a.lang]
    for line in problems:
        print("CODE     " + line)
    if a.summary:
        parts = []
        for f in files:
            data = read_lang(f)
            have = {k for k, v in data.items() if not k.startswith("_") and isinstance(v, str) and v}
            missing = len([k for k in keys if k not in have])
            parts.append(f"{f.stem} {len(keys) - missing}/{len(keys)}")
        print(f"i18n: {len(keys)} texts; " + (", ".join(parts) if parts else "no lang/*.json")
              + (f"; {len(problems)} code problem(s)" if problems else ""))
        return 0
    print(f"{len(keys)} texts in the code ({len({w.split(':')[0] for v in keys.values() for w in v})} files)")
    for f in files:
        data = read_lang(f)
        entries = {k: v for k, v in data.items() if not k.startswith("_")}
        missing = sorted(k for k in keys if k not in entries)
        empty = sorted(k for k in keys if k in entries and not entries[k])
        unused = sorted(k for k in entries if k not in keys)
        bad = sorted(k for k in keys if entries.get(k) and fields(entries[k]) != fields(k))
        print(f"\n{f.name} ({data.get('_name', f.stem)}): {len(keys) - len(missing) - len(empty)}/{len(keys)} "
              f"translated, {len(missing)} missing, {len(empty)} empty, {len(unused)} unused")
        for k in missing:
            print(f"  missing  {k!r}   ({keys[k][0]})")
        for k in bad:
            print(f"  fields   {k!r}: {sorted(fields(k))} vs {sorted(fields(entries[k]))}")
        if not a.update:
            for k in unused:
                print(f"  unused   {k!r}")
        if a.update:
            for k in missing:
                data[k] = ""
            if a.prune:
                for k in unused:
                    del data[k]
            write_lang(f, data)
            print(f"  updated: {len(missing)} added" + (f", {len(unused)} dropped" if a.prune else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
