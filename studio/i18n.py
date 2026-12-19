"""Interface language: _("English text") gives the text in the chosen language.

    from studio.i18n import _, N_, ngettext

    _("Choose picture…")                             the key is the English text itself
    _("{n} places").format(n=len(FOLDERS))           placeholders: str.format named fields, filled after _()
    ngettext("{n} clip", "{n} clips", n).format(n=n)  plurals: both English forms are keys; the language's rule picks
    N_("Folders")                                     marks a module-level text for tools/i18n_check.py without
                                                      translating it: translate it where it is shown, _(NAME)

Translations are lang/<code>.json at the repo root: a flat {"English": "Traduction"} plus "_name" (the language's
own name, listed in Settings › Language) and optionally "_plural": "n > 1" (French: 0 and 1 take the singular;
default "n != 1"). A key that is missing or empty falls back to English, so a half-done file never breaks anything.
English needs no file. tools/i18n_check.py lists missing / unused keys (--update adds the missing ones, empty).

The choice is user_settings.json "language" (a code, absent = automatic: the Windows display language when a
lang/ file exists for it, else English). Never translated: user content, preset/game/mode data names, OCR words,
CLI output, logs and exception texts that go to tracebacks.
"""
from __future__ import annotations

import json
import locale
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LANG_DIR = ROOT / "lang"
SETTINGS = ROOT / "user_settings.json"

_table: dict[str, str] = {}
_code = "en"
_plural_many = lambda n: n != 1          # noqa: E731  True = the plural form


def N_(text: str) -> str:
    """A text to translate later, where it is shown (module-level lists, dataclass defaults)."""
    return text


def _(text: str) -> str:
    return _table.get(text) or text


def ngettext(singular: str, plural: str, n: int) -> str:
    key = plural if _plural_many(n) else singular
    return _table.get(key) or key


# ------------------------------------------------------------------ which language
def _read(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def languages() -> list[tuple[str, str]]:
    """[(code, own name)]: English, then every lang/<code>.json, by name."""
    out = []
    for f in sorted(LANG_DIR.glob("*.json")) if LANG_DIR.is_dir() else ():
        name = str(_read(f).get("_name") or f.stem)
        out.append((f.stem, name))
    return [("en", "English")] + sorted((c for c in out if c[0] != "en"), key=lambda c: c[1].lower())


def system_language() -> str:
    """The Windows display language's code ("fr"), "" when it can't be read."""
    try:
        import ctypes
        lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        name = locale.windows_locale.get(lid, "")
    except Exception:
        name = ""
    if not name:
        try:
            name = locale.getlocale()[0] or ""
        except (ValueError, TypeError):
            name = ""
    return name.split("_")[0].split("-")[0].lower()


def setting() -> str:
    """user_settings.json "language": a code, or "" = automatic."""
    try:
        from videomaker.musicpicker import UserConfig     # the app's shared copy of the file, if it is loaded
        v = UserConfig().data.get("language")
    except Exception:
        v = _read(SETTINGS).get("language")
    return str(v or "")


def resolve(code: str = None) -> str:
    """The language used for this setting ("" = automatic)."""
    code = setting() if code is None else code
    have = {c for c, _ in languages()}
    if code and code in have:
        return code
    sysl = system_language()
    return sysl if sysl in have else "en"


def current() -> str:
    return _code


def load(code: str = None):
    """Read the table for the setting (or this code)."""
    global _table, _code, _plural_many
    _code = resolve(code)
    data = _read(LANG_DIR / f"{_code}.json") if _code != "en" else {}
    _table = {k: v for k, v in data.items() if isinstance(v, str) and v and not k.startswith("_")}
    rule = str(data.get("_plural") or "n != 1").replace(" ", "")
    _plural_many = (lambda n: n > 1) if rule == "n>1" else (lambda n: n != 1)


def set_language(code: str):
    """Save the choice ("" = automatic) and use it from now on (pages repaint: studio.shell.relanguage)."""
    from videomaker.musicpicker import UserConfig
    cfg = UserConfig()
    if code:
        cfg.data["language"] = code
    else:
        cfg.data.pop("language", None)
    cfg.save()
    load()


def completeness(code: str) -> tuple[int, int]:
    """(translated, keys) of lang/<code>.json (empty values count as missing)."""
    data = _read(LANG_DIR / f"{code}.json")
    keys = [k for k in data if not k.startswith("_")]
    return sum(1 for k in keys if isinstance(data[k], str) and data[k]), len(keys)


# ------------------------------------------------------------------ dates shown in the interface
WEEKDAYS_SHORT = (N_("Mon"), N_("Tue"), N_("Wed"), N_("Thu"), N_("Fri"), N_("Sat"), N_("Sun"))
MONTHS = (N_("January"), N_("February"), N_("March"), N_("April"), N_("May"), N_("June"), N_("July"),
          N_("August"), N_("September"), N_("October"), N_("November"), N_("December"))


def weekday_short(i: int) -> str:
    """Mon..Sun (0 = Monday), translated (data keeps the English names)."""
    return _(WEEKDAYS_SHORT[i % 7])


def month_name(m: int) -> str:
    return _(MONTHS[(m - 1) % 12])


load()
