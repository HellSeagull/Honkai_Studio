"""Card step: the Template Generator's card, pre-filled from the recordings.

The Template Generator (its own folder, GTK on GIMP's Python) stays the place to edit everything; its
pure-Python parts (template_engine, profiles, youtube_description) are imported from here:
  * prefill(): its last settings for the template, with the bosses and scores read from the recordings,
  * check(): the same checks and plan as its Generate button,
  * render(): GIMP renders the card (gimp-console, in the background), then the YouTube description
    .txt is written next to it, exactly like the Template Generator does,
  * open_in_generator(): saves the pre-filled values as its last settings and opens it on that tab.
"""
from __future__ import annotations

import copy
from collections import Counter
import importlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import identify as idf
from studio.i18n import _, N_

DEFAULT_DIR = str(Path(__file__).resolve().parent.parent / "Template_Generator")
TEMPLATE_OF = {"MEMORIAL": "Template_MA_HD", "SUPERSTRING": "Template_Abyss_HD",
               "STARWARD": "Template_HSR_Starward", "ANOMALY": "HSR_Anomaly"}
THUMB_OF = {"MEMORIAL": "Template_Thumbnail_MA", "SUPERSTRING": "Template_Thumbnail"}   # HSR: no thumbnail
ROWS = "TMB"            # Memorial card: one row per fight
SIDES = "LMR"           # Starward card: one side per fight
STARWARD_SCORES = {"L": ("40000 ...", "3833"), "M": ("40000 ... #1", "3877"), "R": ("40000 ... #2", "3942")}


class Generator:
    """The Template Generator's modules, loaded once from its folder."""

    def __init__(self, folder: str | Path):
        self.dir = Path(folder)
        if not (self.dir / "template_engine.py").exists():
            raise FileNotFoundError(f"Template Generator not found in {self.dir}")
        if str(self.dir) not in sys.path:
            sys.path.insert(0, str(self.dir))
        self.eng = importlib.import_module("template_engine")
        self.profiles = importlib.import_module("profiles")
        self.yd = importlib.import_module("youtube_description")
        self.settings_file = self.dir / ".settings.json"

    @property
    def output(self) -> Path:
        """Where Generate saves: the app's card folder (Settings › Folders), the Template Generator's
        output\\ by default."""
        from .musicpicker import UserConfig
        return Path(UserConfig().card_folder)

    def settings(self) -> dict:
        try:
            return json.loads(self.settings_file.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_settings(self, s: dict):
        self.settings_file.write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")


_GEN: Generator | None = None


def generator(folder: str | Path | None = None) -> Generator:
    global _GEN
    folder = Path(folder) if folder else (_GEN.dir if _GEN else Path(DEFAULT_DIR))
    if _GEN is None or _GEN.dir != folder:
        _GEN = Generator(folder)
    return _GEN


# ------------------------------------------------------------------ what the recordings give
@dataclass
class Fight:
    boss: str = ""          # Template Generator boss key ("Alien Guard")
    name: str = ""          # name to type on the card ("Alien Guard: Supplement")
    score: str = ""
    mode: str = ""          # Star Rail: "Pure Fiction", "Starward"…
    cycles: int | None = None   # Anomaly: cycles used


def fights_from(idents: list) -> list[Fight]:
    """One Fight per chosen fight take, in the video's order. The name read on screen is used only when it
    holds the whole boss name ("Alien Guard: Supplement" for Alien Guard); a half-read one ("Alien Guar")
    gives the Template Generator's name instead."""
    out = []
    for i in idents:
        read = re.sub(r"\s+", " ", idf.clean_name(i.boss_read or "").strip(" .:-\"'«»")).strip()
        key = i.boss or ""
        whole = key and all(any(idf.similar(w, r) >= 0.9 for r in read.split()) for w in key.split())
        name = read if (whole or not key) else key
        out.append(Fight(key or read, name, "" if i.score is None else str(i.score), i.mode or "",
                         getattr(i, "cycles", None)))
    return out


def same_boss(a: str, b: str) -> bool:
    """'Alien Guard' and 'Alien Guard: Supplement' are the same boss."""
    a, b = _base(a), _base(b)
    return bool(a and b) and (idf.similar(a, b) >= 0.9 or
                              all(any(idf.similar(w, x) >= 0.9 for x in b.split()) for w in a.split()))


# ------------------------------------------------------------------ the draft card
@dataclass
class Draft:
    preset: str
    stem: str
    profile: dict
    cat: object
    model: object | None         # profiles' Model (None: Superstring's own form)
    cfg: dict
    fights: list[Fight]
    filled: list[tuple[str, str, str]] = field(default_factory=list)   # (what, before, now)
    kept: list[str] = field(default_factory=list)                     # what stays from the last card
    editable: list[tuple[str, str, str]] = field(default_factory=list)  # (key, label, value): the form
    values: dict[str, str] = field(default_factory=dict)   # description values (Star Rail: king, cycle)
    out: str = ""                # output file typed in the page ("" = automatic name)
    made: str = ""               # the picture made last from this draft

    @property
    def title(self) -> str:
        return self.profile.get("title", self.stem)


def _txt(v) -> str:
    if isinstance(v, dict):
        return v.get("text", "") if v.get("show", True) else ""
    return "" if v in (None, "(none)") else str(v)


def _base(name: str) -> str:
    """'SSS Alien Guard #1' / 'Huodou SSS' / 'Yabuli_R' -> 'alien guard' / 'huodou' / 'yabuli'."""
    n = re.sub(r"\s*#\d+$", "", name)
    n = re.sub(r"(?i)\b(sss|copy)\b", " ", n)
    n = re.sub(r"_[LMR]$", "", n).replace("_", " ")
    return re.sub(r"\s+", " ", n).strip().lower()


def best_layer(boss: str, layers: list[str], keep: str = "", prefer: str = "") -> str:
    """The boss picture layer for a boss: the current one if it is already that boss, else the best name
    match (ties: the one containing `prefer`, e.g. "SSS")."""
    if not boss:
        return keep
    if keep and keep != "(none)" and idf.similar(boss, _base(keep)) >= 0.9:
        return keep
    scored = [(idf.similar(boss, _base(l)), prefer.lower() in l.lower() if prefer else False, -i, l)
              for i, l in enumerate(layers)]
    best = max(scored, default=None)
    return best[3] if best and best[0] >= 0.8 else keep


class NoLayers(RuntimeError):
    """The template's layers haven't been read yet (read_layers() reads them in GIMP)."""


def templates(folder: str | Path | None = None) -> list[str]:
    """The templates, in the Template Generator's tab order (those found in the GIMP folder or its own)."""
    g = generator(folder)
    def xcfs(d):
        try:
            return {os.path.splitext(f)[0] for f in os.listdir(d) if f.lower().endswith(".xcf")}
        except OSError:
            return set()
    found = xcfs(g.dir) | xcfs(g.eng.SOURCE_DIR)
    ordered = [s for s in g.profiles.PROFILES if s in found]
    rest = sorted(xcfs(g.dir) - set(ordered), key=str.lower)
    from Template_Generator import jsontemplate                 # templates made without GIMP, last
    return ordered + rest + [s for s in jsontemplate.stems() if s not in found]


def card_templates(preset: str, folder: str | Path | None = None) -> list[str]:
    """The templates a run of this preset can use as its card, the one pre-selected first: its GIMP template when
    the .xcf is there, then the template.json ones made for it ("preset" in the file: the starter pack's)."""
    try:
        avail = templates(folder)
    except Exception:
        avail = []
    from Template_Generator import jsontemplate
    out = [TEMPLATE_OF[preset]] if TEMPLATE_OF.get(preset) in avail else []
    return out + [s for s in jsontemplate.for_preset(preset) if s in avail and s not in out]


def thumb_templates(preset: str, folder: str | Path | None = None) -> list[str]:
    """The templates of this preset's YouTube thumbnail: its GIMP one when there, then template.json ones
    ("thumbnail_for")."""
    try:
        avail = templates(folder)
    except Exception:
        avail = []
    from Template_Generator import jsontemplate
    out = [THUMB_OF[preset]] if THUMB_OF.get(preset) in avail else []
    return out + [s for s in jsontemplate.thumbs_for(preset) if s in avail and s not in out]


class NoTemplate(Exception):
    """No card template at all for this preset (no .xcf, no template.json)."""


def is_json(stem: str) -> bool:
    """A template.json template (Template_Generator/templates/<stem>/): no .xcf, rendered with Pillow."""
    from Template_Generator import jsontemplate
    return jsontemplate.is_json(stem)


def game_of(stem: str) -> str:
    """"HI3" / "HSR" (from the template's description), "" if unknown."""
    if is_json(stem):
        from Template_Generator import jsontemplate
        return jsontemplate.load(stem).get("game", "")
    return (generator().profiles.profile_for(stem).get("description") or {}).get("game", "")


def read_layers(stem: str) -> dict:
    """Read the template's layers in GIMP (gimp-console, ~10-30 s), as the Template Generator's
    Re-read layers. {"ok", "error"}."""
    g = generator()
    eng = g.eng
    if is_json(stem):
        return {"ok": True}                       # nothing to read: its file says it all
    xcf = eng.template_path(stem)
    if not os.path.isfile(xcf):
        return {"ok": False, "error": _("Template not found: {path}").format(path=xcf)}
    prof = g.profiles.profile_for(stem)
    try:
        return eng.run_gimp({"mode": "catalog", "xcf": xcf, "samples": eng.sample_spec(prof),
                             "places": eng.place_spec(prof), "thumbs": eng.thumb_spec(prof)})
    except Exception as e:
        return {"ok": False, "error": str(e)}


def fresh_cfg(d: "Draft") -> dict:
    """The template as saved in the .xcf (Reset to template)."""
    eng = generator().eng
    return eng.config_from_catalog(d.cat) if d.model is None else d.model.config_from_catalog()


def load_draft(stem: str, folder: str | Path | None = None, cfg: dict | None = None, preset: str = "") -> Draft:
    """A template with its last settings (or cfg laid over the template). Raises NoLayers when its
    layers haven't been read (or were read before the template needed more)."""
    g = generator(folder)
    eng, profiles = g.eng, g.profiles
    if is_json(stem):
        from Template_Generator import jsontemplate as jt
        saved = cfg if cfg is not None else g.settings().get("configs", {}).get(stem)
        model = jt.Model(stem)
        return Draft(preset, stem, profiles.profile_for(stem), jt.Catalog(stem), model, model.merge(saved), [])
    xcf = eng.template_path(stem)
    if not os.path.isfile(xcf):
        raise FileNotFoundError(_("Template not found: {path}").format(path=xcf))
    profile = profiles.profile_for(stem)
    data = eng.load_catalog(xcf)
    if not data or not eng.catalog_complete(data, profile):
        raise NoLayers(stem)
    cat = eng.Catalog(data)
    try:                         # every boss / character of the template gets a line in descriptions.json
        g.yd.add_names(profile, g.yd.catalog_names(profile, cat))
    except Exception:
        pass
    saved = cfg if cfg is not None else g.settings().get("configs", {}).get(stem)
    if profile.get("special") == "abyss":
        model = None
        cfg = _abyss_merge(eng, cat, saved) if saved else eng.config_from_catalog(cat)
    else:
        model = eng.Model(cat, profile)
        cfg = model.merge(saved) if saved else model.config_from_catalog()
    return Draft(preset, stem, profile, cat, model, cfg, [])


def reload_draft(d: Draft) -> Draft:
    """The same draft over the template's layers read again (values kept)."""
    n = load_draft(d.stem, None, d.cfg, d.preset)
    n.fights, n.filled, n.kept, n.values, n.out, n.made = d.fights, d.filled, d.kept, d.values, d.out, d.made
    return n


def prefill(preset: str, fights: list[Fight], folder: str | Path | None = None, stem: str = "") -> Draft:
    """The run's card (stem: one of card_templates(preset); "" = the first), filled from the recordings."""
    stem = stem or next(iter(card_templates(preset, folder)), "")
    if not stem:
        raise NoTemplate(preset)
    d = load_draft(stem, folder, preset=preset)
    d.fights = fights
    if is_json(stem):
        _fill_json(d)
        return d
    {"MEMORIAL": _fill_memorial, "SUPERSTRING": _fill_superstring,
     "STARWARD": _fill_starward, "ANOMALY": _fill_anomaly}[preset](d)
    return d


def _abyss_merge(eng, cat, cfg):
    """template_gui.AbyssTab.merge, without the GUI."""
    merged = copy.deepcopy(eng.config_from_catalog(cat))
    for k, v in cfg.items():
        if isinstance(v, dict) and k in merged:
            for kk, vv in v.items():
                if isinstance(vv, dict):
                    merged[k].setdefault(kk, {}).update(vv)
                else:
                    merged[k][kk] = vv
        else:
            merged[k] = v
    name = merged["boss"].get("name")
    if name == eng.NONE:
        merged["boss"]["name"] = ""
    elif name in cat.names("boss_name"):
        merged["boss"]["name"] = cat.text(name)
    return merged


def _note(d: Draft, what: str, before, now):
    if str(before) != str(now):
        d.filled.append((what, str(before), str(now)))


def _fill_memorial(d: Draft):
    cfg = d.cfg
    layers = d.model.fields["boss"]["options"]
    for i, r in enumerate(ROWS):
        f = d.fights[i] if i < len(d.fights) else None
        if f:
            old = cfg["boss"].get(r, "(none)")
            rank = _txt(cfg.get("boss_rank", {}).get(r))
            cfg["boss"][r] = best_layer(f.boss, layers, old, rank or "SSS")
            _note(d, _("Boss {n} picture").format(n=i + 1), old, cfg["boss"][r])
            old = cfg["boss_name"][r]["text"]
            if f.name and not same_boss(f.boss or f.name, old):   # same boss: keep the name typed last time
                cfg["boss_name"][r]["text"] = f.name
                _note(d, _("Boss {n} name").format(n=i + 1), old, f.name)
            if f.score:
                old = _txt(cfg["score"][r])
                cfg["score"][r] = {"show": True, "text": f.score}
                _note(d, _("Score {n}").format(n=i + 1), old, f.score)
        d.editable += [(f"boss_name.{r}", _("Boss {n}").format(n=i + 1), cfg["boss_name"][r]["text"]),
                       (f"score.{r}", _("Score"), _txt(cfg["score"][r]))]
        team = ", ".join(v for v in (_txt(cfg["valk"].get(r + c)) for c in SIDES) if v)
        d.kept.append(_("Team {n}: {team}  ·  {astral}  ·  boss {type} {rank}").format(
            n=i + 1, team=team or '—', astral=_txt(cfg['astral'].get(r)) or '—',
            type=_txt(cfg['boss_type'].get(r)), rank=_txt(cfg['boss_rank'].get(r))))


def _fill_superstring(d: Draft):
    cfg = d.cfg
    f = d.fights[0] if d.fights else None
    if f:
        old = cfg["boss"]["image"]
        cfg["boss"]["image"] = best_layer(f.boss, d.cat.names("boss"), old)
        _note(d, _("Boss picture"), old, cfg["boss"]["image"])
        if f.name and not same_boss(f.boss or f.name, cfg["boss"].get("name", "")):
            old = cfg["boss"].get("name", "")
            cfg["boss"]["name"] = f.name
            _note(d, _("Boss name"), old, f.name)
        if f.score:
            old = cfg.get("score", "")
            cfg["score"] = f.score
            _note(d, _("Score"), old, f.score)
    lines = (cfg["boss"].get("info", "") + "\n").split("\n")
    d.editable += [("boss.name", _("Boss"), cfg["boss"].get("name", "")),
                   ("info.0", _("Element"), lines[0]), ("info.1", _("Level"), " ".join(lines[1:]).strip()),
                   ("score", _("Score"), cfg.get("score", ""))]
    team = " | ".join(f"{s['valk']} {s['rank']}" for s in (cfg["slots"][k] for k in SIDES))
    d.kept.append(_("Team: {team}  ·  Astral Op {image} {rank}").format(
        team=team, image=cfg['astral'].get('image'), rank=cfg['astral'].get('rank')))


def _fill_starward(d: Draft):
    cfg = d.cfg
    bosses = cfg.get("boss", {})
    modes = d.model.fields["mode"]["options"] if "mode" in d.model.fields else []
    # the mode the recordings read, as the template's Game mode option: its full name or its initials
    # ("Memory of Chaos" -> "MoC"); plain "Starward" (Points seen, mode unsure) leaves the card's choice
    read = [f.mode for f in d.fights if f.mode and f.mode != "Starward"]
    mode = Counter(read).most_common(1)[0][0] if read else ""
    pick = next((o for o in modes if o in (mode, "".join(w[0] for w in mode.split()))), "") if mode else ""
    if pick and cfg["mode"].get("") != pick:
        old = cfg["mode"].get("", "(none)")
        cfg["mode"][""] = pick
        _note(d, _("Game mode"), old, pick)
    for i, side in enumerate(SIDES):
        f = d.fights[i] if i < len(d.fights) else None
        if not f:
            continue
        if f.boss:
            now = [n for n, s in bosses.items() if s == side]
            if not (now and idf.similar(f.boss, _base(now[0])) >= 0.9):
                cands = [n for n in bosses if idf.similar(f.boss, _base(n)) >= 0.9
                         and bosses[n] in ("(none)", side)]          # a picture already on another side is taken
                pick = next((n for n in cands if n.endswith("_" + side)), cands[0] if cands else "")
                if pick:
                    for n in now:
                        bosses[n] = "(none)"
                    bosses[pick] = side
                    _note(d, _("Boss {n}").format(n=i + 1), ", ".join(now) or "—", pick)
        scores = cfg.get("scores", {})
        big, small = STARWARD_SCORES[side]
        key = small if scores.get(small, {}).get("show") and not scores.get(big, {}).get("show") else big
        now = None
        if f.score:                                     # Pure Fiction: points
            now = f.score
        elif f.cycles is not None and key in scores:    # Memory of Chaos: "<n> Cycle", the Cost line stays
            rest = _txt(scores[key]).split("\n")[1:]
            now = "\n".join([f"{f.cycles} Cycle"] + rest)
        if now is not None and key in scores:
            old = _txt(scores[key])
            scores[key] = {**scores[key], "show": True, "text": now}
            _note(d, _("Score {n}").format(n=i + 1), old.replace("\n", " / "), now.replace("\n", " / "))
    scores = cfg.get("scores", {})
    for i, side in enumerate(SIDES):
        big, small = STARWARD_SCORES[side]
        key = small if scores.get(small, {}).get("show") and not scores.get(big, {}).get("show") else big
        d.editable.append((f"scores.{key}", _("Score {n}").format(n=i + 1), _txt(scores.get(key, {})).replace("\n", " / ")))
    d.editable.append(("title", _("Title"), _txt(cfg.get("title", {}).get("")).replace("\n", " / ")))
    chars = [n for side in SIDES for n, s in cfg.get("chars", {}).items() if s == side]
    d.kept.append(_("Characters: {names}  ·  mode {mode}").format(
        names=', '.join(chars) or '—', mode=_txt(cfg.get('mode', {}).get(''))))


def _fill_anomaly(d: Draft):
    """The card itself has nothing from the recordings (the week number names it); its description's
    {king} and {cycle} do: the King is the last fight, the cycles add up over the fights."""
    _anomaly_values(d)
    chars = [n for side in SIDES for n, s in d.cfg.get("splash", {}).items() if s == side]
    d.kept.append(_("Splash art: {names}").format(names=', '.join(chars) or '—'))
    d.kept.append(_("King and Cycles go in the YouTube description (the card is named by the week number)."))


def _anomaly_values(d: Draft):
    vals = generator().yd.load().get("Values", {}).get("HSR", {})
    king, cycle = vals.get("king", ""), vals.get("cycle", "")
    if not king:                                    # never typed: this rotation's King from gamedata.json
        try:
            from . import gamedata
            king = gamedata.suggest("HSR").get("king", "")
        except Exception:
            pass
    if d.fights:
        last = re.split(r"[:：]", d.fights[-1].name or d.fights[-1].boss)[0].strip(" \"'")
        if last and not same_boss(last, king):
            _note(d, _("King"), king, last)
            king = last
        cyc = [f.cycles for f in d.fights]
        if all(c is not None for c in cyc):
            now = f"{sum(cyc)} Cycle"
            _note(d, _("Cycles"), cycle, now)
            cycle = now
    d.values = {"king": king, "cycle": cycle}
    d.editable += [("values.king", _("King"), king), ("values.cycle", _("Cycles"), cycle)]


def _fight_values(f: Fight | None) -> dict:
    if f is None:
        return {}
    return {"boss": f.name or f.boss, "score": f.score, "mode": "" if f.mode == "Starward" else f.mode,
            "cycles": "" if f.cycles is None else str(f.cycles)}


def _fill_json(d: Draft):
    """A template.json card filled from the recordings: its texts with a "fill" pattern ("{score}", "HSR {version}
    · WEEK {week}"; a list = the first that can be filled) and its slots with a "fill" name (a boss: the Library
    entry of that name). Values: the fight of the layer's "fight" (0 = first: {boss}, {score}, {mode}, {cycles}),
    then descriptions.json "Values" of the template's game ({version}, {week}, {king}, {cycle}…; one never typed: the
    game's suggestion, videomaker/gamedata.py). A pattern with
    a value missing leaves the text as it was (typed last time, or the template's)."""
    from Template_Generator import jsontemplate as jt
    t = jt.load(d.stem)
    game = t.get("game", "")
    try:
        vals = dict(generator().yd.load().get("Values", {}).get(game, {}))
    except Exception:
        vals = {}
    try:                                            # a value never typed: the game's suggestion (patch dates)
        from . import gamedata
        vals = {**gamedata.suggest(game), **{k: v for k, v in vals.items() if v}}
    except Exception:
        pass
    if d.preset == "ANOMALY":                       # {king} / {cycle} from the fights, for the description too
        _anomaly_values(d)
        vals.update({k: v for k, v in d.values.items() if v})

    def resolve(pats, fight):
        f = d.fights[fight] if isinstance(fight, int) and 0 <= fight < len(d.fights) else None
        here = {**vals, **{k: v for k, v in _fight_values(f).items() if v}}
        for pat in ([pats] if isinstance(pats, str) else pats or []):
            keys = re.findall(r"\{(\w+)\}", pat)
            if all(here.get(k) for k in keys):
                return re.sub(r"\{(\w+)\}", lambda m: str(here[m.group(1)]), pat)
        return None

    texts = d.cfg.setdefault("text", {})
    for l in jt.layers(t, "text"):
        now = resolve(l.get("fill"), l.get("fight"))
        if now is None:
            continue
        old = _txt(texts.get(l["id"], l.get("text", "")))
        if "{boss}" in str(l.get("fill")) and old and same_boss(now, old):
            continue                                # same boss: the name typed last time stays
        if old != now:
            texts[l["id"]] = now
            if (l.get("label", l["id"]), now) not in [(n[0], n[2]) for n in d.filled]:   # (Anomaly: noted already)
                _note(d, l.get("label", l["id"]), old, now)
    try:
        from .slotform import library
        lib = library(game)
    except Exception:
        lib = None
    ups = d.cfg.setdefault("_upload", {})
    for l in jt.layers(t, "slot"):
        name = resolve(l.get("fill") or ("{boss}" if l.get("kind") == "boss" and "fight" in l else None),
                       l.get("fight"))
        if not name or lib is None:
            continue
        cur = ups.get(l["id"]) or {}
        if cur.get("pic") and same_boss(name, cur.get("name") or jt.entry_name(game, cur["pic"])):
            continue
        it = next((i for i in lib.of_kind(l.get("kind", "character"))
                   if any((i.get("pictures") or {}).values()) and same_boss(name, i.get("name", ""))), None)
        if it is None:
            continue
        rel = next(r for rs in it["pictures"].values() for r in rs)
        ups[l["id"]] = {"zoom": "100%", "h": "Center", "v": "Middle", "flip": "No", "pic": rel, "game": game}
        if l.get("name_to") and not resolve(next((x.get("fill") for x in jt.layers(t, "text")
                                                    if x["id"] == l["name_to"]), None), l.get("fight")):
            texts[l["name_to"]] = it.get("name", "")
        _note(d, _("{label} picture").format(label=l.get('label', l['id'])), cur.get("name") or "—", it.get("name", ""))


def prefill_thumb(preset: str, fights: list[Fight], folder: str | Path | None = None,
                  stem: str = "") -> Draft | None:
    """The run's YouTube thumbnail (Hi3rd only), with the bosses (and Memorial's scores) of the recordings."""
    stem = stem or next(iter(thumb_templates(preset, folder)), "")
    if not stem:
        return None
    d = load_draft(stem, folder, preset=preset)
    d.fights = fights
    if is_json(stem):
        _fill_json(d)
        return d
    cfg = d.cfg
    if d.model is None or not fights:
        return d
    layers = d.model.fields.get("boss", {}).get("options", [])
    if preset == "MEMORIAL":
        for i, side in enumerate(SIDES):
            f = fights[i] if i < len(fights) else None
            if not f:
                continue
            old = cfg["boss"].get(side, "(none)")
            cfg["boss"][side] = best_layer(f.boss, layers, old, "SSS")
            _note(d, _("Boss {n}").format(n=i + 1), old, cfg["boss"][side])
            if f.score and side in cfg.get("score", {}):
                old = _txt(cfg["score"][side])
                cfg["score"][side] = {**cfg["score"][side], "show": True, "text": f.score}
                _note(d, _("Score {n}").format(n=i + 1), old, f.score)
    elif preset == "SUPERSTRING" and "" in cfg.get("boss", {}):
        old = cfg["boss"][""]
        cfg["boss"][""] = best_layer(fights[0].boss, layers, old)
        _note(d, _("Boss"), old, cfg["boss"][""])
    return d


def set_value(d: Draft, key: str, value: str):
    """A value typed in the Card page (keys from Draft.editable)."""
    cfg = d.cfg
    a, _x, b = key.partition(".")
    if d.preset == "MEMORIAL":
        if a == "boss_name":
            cfg["boss_name"][b]["text"] = value
        elif a == "score":
            cfg["score"][b] = {"show": bool(value), "text": value}
    elif d.preset == "SUPERSTRING":
        if key == "boss.name":
            cfg["boss"]["name"] = value
        elif key == "score":
            cfg["score"] = value
        elif a == "info":
            lines = (cfg["boss"].get("info", "") + "\n").split("\n")[:2]
            lines[int(b)] = value
            cfg["boss"]["info"] = "\n".join(lines).strip("\n")
    elif d.preset == "STARWARD" and a == "scores":
        cfg["scores"][b] = {**cfg["scores"].get(b, {}), "show": bool(value), "text": value.replace(" / ", "\n")}
    elif d.preset == "STARWARD" and key == "title":
        cfg["title"][""] = {**cfg["title"].get("", {}), "show": bool(value), "text": value.replace(" / ", "\n")}
    if a == "values":
        d.values[b] = value
    d.editable = [(k, l, value if k == key else v) for k, l, v in d.editable]


def write_values(d: Draft):
    """Description values (King, Cycles, Week…) into the Template Generator's descriptions.json "Values",
    under the card's own game (HI3 / HSR)."""
    if not d.values:
        return
    yd = generator().yd
    game = (d.profile.get("description") or {}).get("game") or "HSR"
    now = yd.load().get("Values", {}).get(game, {})
    for k, v in d.values.items():
        if v and now.get(k) != v:
            yd.set_value(game, k, v)


# ------------------------------------------------------------------ the engine's messages, shown in the user's language
# Template_Generator/template_engine.py is also the old GTK program's engine and stays English (its messages are
# compared and logged as they are); the app translates them where it shows them, by these patterns.
_ENGINE_TEXTS = [
    (r"No text layer in group '(?P<group>.+)' for the boss name\.", N_("No text layer in group '{group}' for the boss name.")),
    (r"'(?P<name>.+?)' is used in more than one slot: a layer can only be in one place\.",
     N_("'{name}' is used in more than one slot: a layer can only be in one place.")),
    (r"(?P<slot>\w+): no valkyrie selected\.", N_("{slot}: no valkyrie selected.")),
    (r"(?P<slot>\w+): no weapon selected\.", N_("{slot}: no weapon selected.")),
    (r"(?P<slot>\w+): no stigmata selected\.", N_("{slot}: no stigmata selected.")),
    (r"(?P<slot>\w+): no type selected\.", N_("{slot}: no type selected.")),
    (r"(?P<slot>\w+): weapon '(?P<name>.+?)' does not match valkyrie '(?P<code>.+?)'\.",
     N_("{slot}: weapon '{name}' does not match valkyrie '{code}'.")),
    (r"(?P<slot>\w+): stigmata '(?P<name>.+?)' does not match valkyrie '(?P<code>.+?)'\.",
     N_("{slot}: stigmata '{name}' does not match valkyrie '{code}'.")),
    (r"Layer '(?P<name>.+?)' not found in the template; it will be skipped\.",
     N_("Layer '{name}' not found in the template; it will be skipped.")),
    (r"'(?P<name>.+?)' is not a layer of group '(?P<group>.+?)'\.", N_("'{name}' is not a layer of group '{group}'.")),
    (r"'(?P<name>.+?)' is not one of the choices\.", N_("'{name}' is not one of the choices.")),
    (r"'(?P<name>.+?)': unknown side '(?P<side>.+?)'\.", N_("'{name}': unknown side '{side}'.")),
    (r"Text '(?P<name>.+?)' has several styles; the new text will use one style only\.",
     N_("Text '{name}' has several styles; the new text will use one style only.")),
    (r"'(?P<name>.+?)': block '(?P<side>.+?)' was not found in '(?P<layer>.+?)'; the picture is shown without a new mask\.",
     N_("'{name}': block '{side}' was not found in '{layer}'; the picture is shown without a new mask.")),
    (r"'(?P<name>.+?)' is mirrored to the (?P<side>\w+) side, but '(?P<other>.+?)' already exists \(made for that side\): you may prefer it\.",
     N_("'{name}' is mirrored to the {side} side, but '{other}' already exists (made for that side): you may prefer it.")),
    (r"(?P<group>.+?): (?P<n>\d+) pictures on the (?P<side>\w+) side \((?P<names>.*)\)\.",
     N_("{group}: {n} pictures on the {side} side ({names}).")),
    (r"Generating in GIMP… \(then scaling to (?P<w>\d+)×(?P<h>\d+)\)", N_("Generating in GIMP… (then scaling to {w}×{h})")),
    (r"Generating in GIMP \(1/2\)…", N_("Generating in GIMP (1/2)…")),
    (r"AI upscaling \(2/2\)… this can take a minute", N_("AI upscaling (2/2)… this can take a minute")),
    (r"(?s)GIMP did not return a result\.\n(?P<rest>.*)", N_("GIMP did not return a result.\n{rest}")),
    (r"(?s)Real-ESRGAN not found:\n(?P<path>.*)", N_("Real-ESRGAN not found:\n{path}")),
    (r"(?s)AI upscaling failed:\n(?P<error>.*)", N_("AI upscaling failed:\n{error}")),
    (r"(?s)GIMP 3 not found: \.xcf templates need it \(Settings › Folders › GIMP 3 to pick its folder\)\. "
     r"template\.json templates render without it\.",
     N_("GIMP 3 not found: .xcf templates need it (Settings › Folders › GIMP 3 to pick its folder). "
        "template.json templates render without it.")),
    (r"GIMP not found: Fast renderer only", N_("GIMP not found: Fast renderer only")),
    # Template_Generator/jsontemplate.py (validate) and pilrender.py (warnings, errors)
    (r"(?P<label>.+): no picture chosen\.", N_("{label}: no picture chosen.")),
    (r"(?P<label>.+): empty\.", N_("{label}: empty.")),
    (r"Pillow render: '(?P<name>.+?)' is not supported yet", N_("Pillow render: '{name}' is not supported yet")),
    (r"Pillow render: filter (?P<op>.+?) of text '(?P<name>.+?)' left out",
     N_("Pillow render: filter {op} of text '{name}' left out")),
    (r"Real-ESRGAN produced a blank image: the graphics card is probably out of memory\. "
     r"Close other programs that use it and try again, or choose the GIMP upscaler\.",
     N_("Real-ESRGAN produced a blank image: the graphics card is probably out of memory. "
        "Close other programs that use it and try again, or choose the GIMP upscaler.")),
]
_ENGINE_RES = [(re.compile(rx, re.S), tpl) for rx, tpl in _ENGINE_TEXTS]
_SLOT_WORDS = (N_("Left"), N_("Middle"), N_("Right"))


def tr_engine(msg: str) -> str:
    """An engine / profile message (warning, error, progress line) in the interface language; text that matches
    no pattern (a user's file name, a traceback) stays as it is."""
    msg = str(msg)
    for rx, tpl in _ENGINE_RES:
        m = rx.fullmatch(msg)
        if m:
            vals = {k: (_(v) if k in ("slot", "side") else v) for k, v in m.groupdict().items()}
            return _(tpl).format(**vals)
    return msg


# ------------------------------------------------------------------ check, name, render
MODES = Path(__file__).resolve().parent.parent / "Template_Generator" / "modes"
_specs: dict = {}


def spec_for(stem: str) -> dict | None:
    """The mode.json whose "template" is stem (None: the template keeps its old form); a template.json template:
    the columns made from its file."""
    if is_json(stem):
        from Template_Generator import jsontemplate
        return jsontemplate.spec(stem)
    found = None
    for f in MODES.glob("*/mode.json") if MODES.exists() else ():
        try:
            mt = f.stat().st_mtime
            got = _specs.get(f)
            if not got or got[0] != mt:
                got = _specs[f] = (mt, json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
        if got[1].get("template") == stem:
            found = got[1]
    return found


ALIGN = {"Left": 0.0, "Top": 0.0, "Center": 0.5, "Middle": 0.5, "Right": 1.0, "Bottom": 1.0}


def _shown(v) -> bool:
    """A form value that shows something (a tick-box list with a layer in it, a layer name)."""
    return bool(v) and v != "(none)"


def _library_item(game: str, rel: str) -> dict | None:
    """The library entry a picture (path under pictures/) belongs to."""
    from Template_Generator.library.lib import Library
    try:
        lib = Library.load(game)
    except Exception:
        return None
    return next((it for it in lib.items if any(rel in pics for pics in (it.get("pictures") or {}).values())),
                None)


def insert_actions(stem: str, cfg: dict) -> list:
    """Pictures from the library put into the card (cfg["_insert"]: the Anomaly King, a logo): GIMP actions.
    How each goes in (seed / box, layers it hides, shadow) is its column's "insert" in the mode.json."""
    from Template_Generator.library.lib import GAMES
    from Template_Generator import filters
    spec = spec_for(stem) or {}
    cols = [c for r in spec.get("rows", [{"columns": spec.get("columns", [])}]) for c in r["columns"]]
    how = {c["insert"]["key"]: c["insert"] for c in cols if c.get("insert")}
    out = []
    for key, slot in (cfg.get("_insert") or {}).items():
        if not isinstance(slot, dict) or not slot.get("pic") or key not in how:
            continue
        ins = how[key]
        if ins.get("when") and not _shown(cfg.get(ins["when"])):     # its tick box (e.g. Logo) is off
            continue
        out += [["show", n, False] for n in ins.get("hide", [])]
        path = GAMES / slot.get("game", "") / "pictures" / slot["pic"]
        try:
            zoom = float(str(slot.get("zoom", "100%")).rstrip("%")) / 100
        except ValueError:
            zoom = 1.0
        # colour looks (filters.json): the column's fixed ones, then the one picked on the column ("None" = off)
        looks = list(ins.get("looks_fixed", []))
        look = slot.get("look", (ins.get("defaults") or {}).get("look"))
        if look and look != "None":
            looks.append(look)
        pic = filters.with_looks(str(path.resolve()), looks)
        # the library entry may say which point of the picture is its centre ("anchor", 0..1, e.g. the middle of
        # a logo's clock) and how much to turn it ("rotate", degrees, + = anticlockwise) so it sits straight
        it = _library_item(slot.get("game", ""), slot["pic"]) or {}
        anchor = it.get("anchor")
        if it.get("rotate"):
            pic, anchor = filters.rotated(pic, float(it["rotate"]), anchor)
        # the column's own shadow, then (field "_insert.<key>.shadow": "On") its "shadow_switch" one: a big soft
        # shadow under the whole picture
        shadows = [s for s in ([ins.get("shadow")] if isinstance(ins.get("shadow"), str) else ins.get("shadow") or [])]
        if ins.get("shadow_switch") and slot.get("shadow", (ins.get("defaults") or {}).get("shadow", "Off")) == "On":
            shadows.append(ins["shadow_switch"])
        ax, ay = ins.get("align", [0.5, 0.5])         # where the picture sits in its box (mode.json)
        opts = {"_key": key, "seed": ins.get("seed"), "box": ins.get("box"),
                "shadow": filters.shadow(shadows) or [],
                "zoom": zoom, "anchor": [anchor[0], None] if anchor else None,   # (across only)
                "align": (ALIGN.get(slot.get("h"), ax), ALIGN.get(slot.get("v"), ay))}
        if not ins.get("box"):                        # placed by hand (Adjust): scale / pos / flip / rotate
            from Template_Generator import autoplace
            hand = autoplace.placed(GAMES / slot.get("game", ""), slot["pic"], insert_key(stem, key))
            if hand:
                opts.update(scale=hand["scale"], pos=list(hand["pos"]), flip=bool(hand.get("flip")),
                            rotate=float(hand.get("rotate") or 0))
        out.append(["insert_picture", "", pic, opts])
    return out


def insert_key(stem: str, key: str) -> str:
    """Where a King placement set by hand is kept (games/<GAME>/framing.json, per picture)."""
    return f"{stem}/_insert/{key}"


_holes: dict = {}


def insert_block(d: Draft, seed) -> "np.ndarray | None":
    """The see-through area around seed an insert fills (Anomaly's middle triangle), as the Pillow render finds
    it: the card without its inserts, its visible pixels, the area around seed (grown 3 px). None: no kit."""
    import numpy as np
    from Template_Generator import pilrender
    from Template_Generator.kit import kit_dir
    if not (kit_dir(d.stem) / "kit.json").exists():
        return None
    errs, acts, _w = check(d)
    if errs:
        return None
    acts = [a for a in acts if a[0] != "insert_picture"]
    ck = (d.stem, tuple(seed), json.dumps(acts, sort_keys=True, default=str))
    if ck not in _holes:
        sc = pilrender.Scene(d.stem)
        sc.apply(acts)
        vis = sc._stack(sc.layers)[..., 3]
        if len(_holes) > 8:
            _holes.clear()
        _holes[ck] = sc._contiguous(vis, seed, grow=3) > 0
    m = _holes[ck]
    return m if np.any(m) else None


def insert_placement(d: Draft, col: dict) -> dict | None:
    """How an insert column's picture (the King) goes in its area, as auto_placement gives it for the Adjust step,
    plus "im" (a smaller copy of the picture the render uses) and "ks" (copy / picture). None: empty / no kit."""
    from PIL import Image
    from Template_Generator.library.lib import GAMES
    ins = col.get("insert") or {}
    slot = (d.cfg.get("_insert") or {}).get(ins.get("key"))
    if ins.get("box") or not isinstance(slot, dict) or not slot.get("pic"):
        return None
    act = next((a for a in insert_actions(d.stem, d.cfg) if a[3].get("_key") == ins["key"]), None)
    if act is None:
        return None
    m = insert_block(d, act[3].get("seed") or ins.get("seed"))
    if m is None:
        return None
    try:
        with Image.open(act[2]) as im:
            full = im.convert("RGBA")
    except OSError:
        return None
    ks = min(1.0, 1600 / max(full.size))
    small = full.resize((max(1, round(full.width * ks)), max(1, round(full.height * ks))), Image.LANCZOS) \
        if ks < 1 else full
    o = act[3]
    out = {"rel": slot["pic"], "game_dir": GAMES / slot.get("game", ""), "block": m,
           "key": insert_key(d.stem, ins["key"]), "im": small, "ks": ks}
    if o.get("scale"):
        return {**out, "scale": o["scale"], "pos": list(o["pos"]), "flip": o.get("flip", False),
                "rotate": o.get("rotate", 0), "by": "hand"}
    import numpy as np
    ys, xs = np.nonzero(m)                            # as the renders: cover the area's box, times zoom, aligned
    bx0, by0, bw, bh = xs.min(), ys.min(), xs.max() + 1 - xs.min(), ys.max() + 1 - ys.min()
    k = max(bw / full.width, bh / full.height) * float(o.get("zoom", 1.0))
    nw, nh = full.width * k, full.height * k
    ax, ay = o.get("align", (0.5, 0.5))
    return {**out, "scale": k, "pos": [round(bx0 + (bw - nw) * ax), round(by0 + (bh - nh) * ay)], "flip": False,
            "rotate": 0, "by": "auto"}


def upload_columns(stem: str) -> list:
    spec = spec_for(stem) or {}
    cols = [c for r in spec.get("rows", [{"columns": spec.get("columns", [])}]) for c in r["columns"]]
    return [x for c in cols for x in [c] + c.get("gear", []) if x.get("upload")]        # (a gear can take one too)


def auto_columns(stem: str) -> list:
    """Columns placed by their face (mode.json upload "auto"): Starward characters / bosses, Anomaly splash art."""
    return [c for c in upload_columns(stem) if c["upload"].get("auto") is not None]


def to_uploads(d: Draft) -> bool:
    """A template layer chosen in an "auto" column (prefilled from the recordings, or kept from an older card)
    becomes the library picture made from it, placed by its face like any other. True if anything changed."""
    from Template_Generator.library.lib import Library, safe
    spec = spec_for(d.stem) or {}
    changed = False
    lib = None
    for col in auto_columns(d.stem):
        side, fid = col.get("slot", ""), col.get("field", "")
        chosen = [n for n, s in (d.cfg.get(fid) or {}).items() if s == side]
        if not chosen:
            continue
        ups = d.cfg.setdefault("_upload", {})
        if not (ups.get(col["id"]) or {}).get("pic"):
            if lib is None:
                try:
                    lib = Library.load(spec.get("game", ""))
                except Exception:
                    return changed
            want = safe(chosen[0])
            style = spec.get("style", "")
            rel = next((r for it in lib.items for r in (it.get("pictures") or {}).get(style, [])
                        if Path(r).stem == want), None)
            if rel is None:
                continue
            ups[col["id"]] = {**col["upload"].get("defaults", {}), "pic": rel, "game": spec.get("game", "")}
        for n in chosen:
            d.cfg[fid][n] = "(none)"
        changed = True
    return changed


def _baked(d: Draft, rel: str) -> bool:
    """A library picture made from a layer of this template: it carries the template's look already."""
    from Template_Generator.library.lib import safe
    if d.cat is None:
        return False
    stem = Path(rel).stem
    return any(safe(n) == stem for n in d.cat.by_name)


def place_key(d: Draft, col: dict) -> str:
    """Where a placement set by hand is kept: per template, field and side."""
    return f"{d.stem}/{col.get('field', '')}/{col.get('slot', '')}"


def auto_placement(d: Draft, col: dict, zoom: float | None = None) -> dict | None:
    """How an auto column's picture goes in its block: {"scale", "pos", "flip", "path", "rel", "game_dir", "block",
    "key", "by"} ("by": "hand" when the user set it with Adjust, else "auto": by its face,
    Template_Generator/autoplace.py). None when the column is empty or the template has no kit yet."""
    from PIL import Image
    from Template_Generator import autoplace
    from Template_Generator.library.lib import GAMES
    up = (d.cfg.get("_upload") or {}).get(col["id"])
    if not isinstance(up, dict) or not up.get("pic") or d.model is None:
        return None
    f = d.model.fields.get(col.get("field"), {})
    side = col.get("slot", "")
    if side not in f.get("seeds", {}):
        return None
    game_dir = GAMES / (up.get("game") or (spec_for(d.stem) or {}).get("game", ""))
    rel = autoplace.source(game_dir, up["pic"])                # the whole picture of that art, when there is one
    path = game_dir / "pictures" / rel
    m = autoplace.block(d.stem, generator().eng.region_layer(f, side), f["seeds"][side])
    if m is None or not path.exists():
        return None
    key = place_key(d, col)
    out = {"path": path, "rel": rel, "game_dir": game_dir, "block": m, "key": key}
    hand = autoplace.placed(game_dir, rel, key)
    if hand:
        return {**hand, **out, "by": "hand"}
    other = autoplace.placed_elsewhere(game_dir, rel, key)    # set by hand in another block: moved, mirrored
    if other:
        okey, opl = other
        oside = okey.rsplit("/", 1)[1]
        om = autoplace.block(d.stem, generator().eng.region_layer(f, oside), f["seeds"].get(oside)) \
            if oside in f.get("seeds", {}) else None
        got = autoplace.working(game_dir, rel)
        if om is not None and got is not None:
            pl = autoplace.transfer(opl, om, oside, m, side, got[0].width / got[1])
            return {**pl, **out, "by": "moved", "from": oside}
    if zoom is None:
        try:
            zoom = float(str(up.get("zoom", "100%")).rstrip("%")) / 100
        except ValueError:
            zoom = 1.0
    info = autoplace.entry(game_dir, rel) or {}
    if up.get("opens") in ("L", "M", "R"):                 # the column's own choice wins
        info = {**info, "opens": up["opens"]}
    rule = col["upload"].get("auto") or None
    ck = (str(path), key, zoom, json.dumps(info, sort_keys=True), json.dumps(rule, sort_keys=True))
    pl = _placed.get(ck)
    if pl is None:                                         # (worked out once: the page checks on every change)
        pl = autoplace.place_pic(game_dir, rel, info, m, side, rule, zoom)
        if pl is None:
            return None
        if len(_placed) > 64:
            _placed.clear()
        _placed[ck] = pl
    return {**pl, "pos": list(pl["pos"]), **out, "by": "auto"}


_placed: dict = {}


def described_cfg(d: Draft) -> dict:
    """The card's settings for its description: each uploaded picture (not a layer, so unknown to the
    template's description) named on its side, cfg["_shown"][field][slot] (profiles._placed reads it). The
    name is the spelling descriptions.json already knows (the picture's own name "Nikador_M", the Library
    entry's name / short / id), so its label and tags are used; else the Library name."""
    from Template_Generator.library.lib import GAMES
    cfg = dict(d.cfg)
    spec = spec_for(d.stem) or {}
    groups = (d.profile or {}).get("description", {}).get("groups", {})
    g = generator()
    data = g.yd.load()
    shown: dict = {}
    for col in upload_columns(d.stem):
        up = (d.cfg.get("_upload") or {}).get(col["id"])
        if not isinstance(up, dict) or not up.get("pic") or not col.get("field") or not col.get("slot"):
            continue
        game = up.get("game") or spec.get("game", "")
        try:
            lib = json.loads((GAMES / game / "library.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lib = {}
        it = next((i for i in lib.get("items", []) for ps in i.get("pictures", {}).values() if up["pic"] in ps), {})
        f = d.model.fields.get(col["field"], {}) if d.model is not None else {}
        dgroup = next((k for k, v in groups.items() if f.get("group") in v), "Characters")
        names = [g.yd.key_for(Path(up["pic"]).stem, dgroup)] + [it.get(k) for k in ("name", "short", "id")]
        names = [n for n in names if n]
        dgame = (d.profile or {}).get("description", {}).get("game", game)
        name = next((n for n in names if g.yd.find(data, dgame, dgroup, g.yd.key_for(n, dgroup))),
                    it.get("name") or (names[0] if names else ""))
        if name:
            shown.setdefault(col["field"], {})[col["slot"]] = name
    if shown:
        cfg["_shown"] = shown
    return cfg


def upload_actions(d: Draft) -> tuple[list, list]:
    """Characters uploaded in the Card page (cfg["_upload"][column id]: a library picture that is not a layer of the
    template): ("upload", group, picture, opts) actions that put them where the template's own go, with the look
    the template's own carry (filters.json "looks": curve, then shadows). Also the warnings they make moot."""
    from Template_Generator.library.lib import GAMES
    from Template_Generator import filters
    spec = spec_for(d.stem) or {}
    acts, quiet = [], []
    for col in upload_columns(d.stem):
        up = (d.cfg.get("_upload") or {}).get(col["id"])
        if not isinstance(up, dict) or not up.get("pic"):
            continue
        u = col["upload"]
        path = GAMES / (up.get("game") or spec.get("game", "")) / "pictures" / up["pic"]
        chosen = up.get("look") or ""              # the column's Look pills: another look, or "None"
        if chosen:
            look = {} if chosen == "None" else filters.look(chosen)
        else:
            look = {} if u.get("auto") is not None and _baked(d, up["pic"]) else filters.look(u.get("look", ""))
        if not path.exists():                      # deleted since: the slot stays empty
            continue
        try:
            zoom = float(str(up.get("zoom", "100%")).rstrip("%")) / 100
        except ValueError:
            zoom = 1.0
        try:
            dy = int(str(up.get("dy", "0")).replace("+", ""))
        except ValueError:
            dy = 0
        opts = {"_col": col["id"], "zoom": zoom, "flip": up.get("flip") == "Yes", "dy": dy,
                "align": (ALIGN.get(up.get("h"), u.get("align", [0.5, 0.5])[0]),
                          ALIGN.get(up.get("v"), u.get("align", [0.5, 0.5])[1])),
                "shadow": filters.shadow(look.get("shadows", []))}
        if u.get("box"):                           # a fixed box of the template
            f = d.model.fields.get(col["field"], {}) if d.model is not None and col.get("field") else {}
            group = u.get("group") or f.get("group")
            if not group:
                continue
            opts.update(box=list(u["box"]), cover=bool(u.get("cover")), clip=bool(u.get("clip")))
        elif col.get("field") and u.get("size"):   # a cell at the slot's anchor (Memorial): covered, cut to it
            f = d.model.fields.get(col["field"], {}) if d.model is not None else {}
            anchor = (f.get("anchors") or {}).get(col.get("slot", ""))
            if anchor is None:
                continue
            group = f["group"]
            opts.update(box=[anchor[0], anchor[1], *u["size"]], cover=True, clip=True)
        elif col.get("field"):                     # a "place" field: cover the side's block, cut to it
            f = d.model.fields.get(col["field"], {}) if d.model is not None else {}
            side = col.get("slot", "")
            if side not in f.get("seeds", {}):
                continue
            group = f["group"]
            opts.update(region=generator().eng.region_layer(f, side), seed=list(f["seeds"][side]))
            if u.get("auto") is not None:          # by its face: size, place and mirror worked out
                pl = auto_placement(d, col, zoom)
                if pl:
                    opts.update(scale=pl["scale"], pos=pl["pos"], flip=pl["flip"], rotate=pl.get("rotate", 0))
                    path = pl["path"]
                    if pl["rel"] != up["pic"] and "/_full/" in "/" + pl["rel"] and not chosen:
                        look = {} if _baked(d, Path(pl["rel"]).name) else look
        acts.append(["show", group, True])          # its group may be hidden when no layer of it is chosen
        fld = d.model.fields.get(col.get("field"), {}) if d.model is not None and col.get("field") else {}
        if fld.get("kind") == "toggles":            # ... then its layers are not set either: all but the chosen off
            chosen = d.cfg.get(col["field"]) or []
            acts += [["show", n, False] for n in fld.get("options", []) if n not in chosen]
        src = str(path.resolve())                   # (a "face" column's upload was cut around its face when added)
        acts.append(["upload", group, filters.with_looks(src, look.get("curves", [])), opts])
        quiet += u.get("quiet", [])
    return acts, quiet


def check(d: Draft) -> tuple[list[str], list, list[str]]:
    """(errors, actions, warnings), like the Template Generator's form."""
    eng = generator().eng
    if is_json(d.stem):                            # drawn by jsontemplate.render: no actions
        return d.model.validate(d.cfg), [], []
    for k, v in ((spec_for(d.stem) or {}).get("fixed") or {}).items():   # values the Card page doesn't offer
        d.cfg[k] = v
    to_uploads(d)
    up, quiet = upload_actions(d)
    if d.model is not None:
        errs = d.model.validate(d.cfg)
        cols = {c["id"]: c for c in upload_columns(d.stem)}
        live = {a[3]["_col"]: {"pic": True, "slot": cols[a[3]["_col"]].get("slot") or a[3]["_col"],
                               "field": cols[a[3]["_col"]].get("field")} for a in up if a[0] == "upload"}
        acts, warns = d.model.build_plan({**d.cfg, "_upload": live}) if not errs else ([], [])
        warns = [w for w in warns if w not in quiet]
        return errs, acts + up + insert_actions(d.stem, d.cfg) if not errs else acts, warns
    errs, cfg, cat = [], d.cfg, d.cat
    checks = [(_("Boss image"), cfg["boss"]["image"], "boss"), (_("Astral Op"), cfg["astral"]["image"], "astral")]
    kinds = {"valk": _("valkyrie"), "weapon": _("weapon"), "stigmata": _("stigmata")}
    for s in eng.SLOTS:
        for key in ("valk", "weapon", "stigmata"):
            checks.append((_("{slot} {item}").format(slot=_(eng.SLOT_LABELS[s]), item=kinds[key]), cfg["slots"][s][key], key))
    for label, v, key in checks:
        if v != eng.NONE and v not in cat.names(key):
            errs.append(_("{label}: '{value}' is not a layer of group '{group}'.").format(
                label=label, value=v, group=eng.GROUPS[key]))
    acts, warns = eng.build_plan(cat, cfg) if not errs else ([], [])
    warns = [w for w in warns if w not in quiet]
    return errs, acts + up + insert_actions(d.stem, cfg) if not errs else acts, warns


def clean_name(text) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f\u2060\u200b]+', " ", str(text))
    return re.sub(r"\s+", " ", text).strip(" .")


def next_numbered(path: Path) -> Path:
    pat = re.compile(re.escape(path.stem) + r"_(\d+)\.\w+$", re.IGNORECASE)
    try:
        used = [int(m.group(1)) for m in map(pat.match, os.listdir(path.parent)) if m]
    except OSError:
        used = []
    return path.with_name(f"{path.stem}_{max(used, default=0) + 1}{path.suffix}")


def output_path(d: Draft) -> Path:
    """Same name as the Template Generator would give (output\\<parts joined by _>.png), or the name typed
    in the page (relative: in output\\)."""
    if d.out.strip():
        out = Path(d.out.strip())
        if not out.is_absolute():
            out = generator().output / out
        return out if out.suffix else out.with_suffix(".png")
    rule = d.profile.get("output_name")
    try:
        parts = rule(d.cfg) if rule else [d.stem]
    except Exception:
        parts = [d.stem]
    stem = "_".join(p for p in (clean_name(p) for p in parts) if p) or d.stem
    out = generator().output / f"{stem}.{d.profile.get('format', 'png')}"
    return next_numbered(out) if d.profile.get("numbered") else out


def gimp_found() -> bool:
    """GIMP 3 is installed (Template_Generator.template_engine.find_gimp): .xcf templates can be read and prepared."""
    try:
        return bool(generator().eng.find_gimp())
    except Exception:
        return False


# Runs in GIMP's Python (it has GdkPixbuf, needed by the AI upscaler and the .jpg copy), exactly the
# Template Generator's Generate: render, optional .jpg, then the description .txt.
RUNNER = r"""
import json, os, sys, traceback
job = json.load(open(sys.argv[1], encoding="utf-8"))
sys.path.insert(0, job["dir"])
import template_engine as eng, profiles, youtube_description as yd
out = job["out"]
def say(m):
    print("@" + m, flush=True)
try:
    want_jpg = os.path.splitext(out)[1].lower() in (".jpg", ".jpeg")
    png = out + ".tmp.png" if want_jpg else out
    res = eng.render(job["xcf"], job["actions"], png, job["size"], job["upscaler"], say)
    if res.get("ok"):
        done = res.get("output") or png
        if want_jpg:
            eng.save_jpg(done, out); os.remove(done); res["output"] = out
        elif job["also_jpg"]:
            res["jpg"] = eng.save_jpg(done, os.path.splitext(done)[0] + ".jpg")
        try:
            prof = profiles.profile_for(job["stem"])
            res["txt"] = yd.write(job["stem"], prof, job["cfg"], res.get("output") or out)
        except Exception:
            res["warning"] = "description not written:\n" + traceback.format_exc()
except Exception:
    res = {"ok": False, "error": traceback.format_exc()}
print("=" + json.dumps(res), flush=True)
"""


def render(d: Draft, progress=lambda m: None) -> dict:
    """Render the card and write its description. {"ok", "output", "txt", "error"}. With Pillow from the template's
    kit when it is up to date (a second or so), else in GIMP (and the kit is then made in the background)."""
    g = generator()
    eng = g.eng
    errs, acts, warns = check(d)
    blocking = errs + [w for w in warns if eng.DUP_WARNING in w]
    if blocking:
        return {"ok": False, "error": "\n".join(blocking)}
    out = output_path(d)
    out.parent.mkdir(parents=True, exist_ok=True)
    s = g.settings()
    size = eng.OUTPUT_SIZES.get(s.get("size") or "Template size")
    if size and (size[0], size[1]) == (d.cat.data["width"], d.cat.data["height"]):
        size = None
    upscaler = s.get("upscaler") or "gimp"
    if upscaler == "ai" and not eng.ai_available():
        upscaler = "gimp"
    write_values(d)
    if is_json(d.stem):
        return _render_json(d, g, out, size)
    gimp_py = eng.gimp_python()
    if (s.get("renderer", "auto") != "gimp" or not gimp_py) and pillow_ready(d.stem):
        return _render_pillow(d, g, acts, out, size, upscaler, progress)     # without GIMP: always the fast one
    if not gimp_py:
        return {"ok": False, "error": _("{missing}: this .xcf template isn't prepared for it yet. Install "
                                      "GIMP 3 once to prepare it, or choose a template.json template.").format(
            missing=_(eng.GIMP_MISSING))}
    job = {"dir": str(g.dir), "xcf": eng.template_path(d.stem), "actions": acts, "out": str(out),
           "size": size, "upscaler": upscaler, "also_jpg": bool(d.profile.get("also_jpg")),
           "stem": d.stem, "cfg": described_cfg(d)}
    job_file = g.dir / ".card_job.json"
    runner = g.dir / ".card_runner.py"
    job_file.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    runner.write_text(RUNNER, encoding="utf-8")
    res = {"ok": False, "error": _("GIMP's Python gave no result.")}
    proc = subprocess.Popen([gimp_py, str(runner), str(job_file)], cwd=str(g.dir), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                            creationflags=0x08000000, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    tail = []
    for line in proc.stdout:
        line = line.rstrip()
        if line.startswith("@"):
            progress(line[1:])
        elif line.startswith("="):
            res = json.loads(line[1:])
        elif line:
            tail = (tail + [line])[-30:]
    proc.wait()
    if not res.get("ok") and tail:
        res["error"] = res.get("error", "") + "\n" + "\n".join(tail)
    if str(res.get("warning", "")).startswith("description not written:"):      # (said in GIMP's Python)
        res["warning"] = _("description not written:") + res["warning"][len("description not written:"):]
    if res.get("ok"):
        remember(d)
        cut = cut_off(res.get("output", ""))
        if cut:
            res["warning"] = _("The bottom {percent} % of the card is empty: the render was cut short (VRAM full?). "
                               "Generate it again.").format(percent=cut)
        if s.get("renderer", "auto") != "gimp":
            prepare_kit(d.stem)       # so the next card of this template renders without GIMP
    return res


# ------------------------------------------------------------------------- Pillow renders (no GIMP)
_kit_jobs: dict = {}


def _render_json(d: Draft, g, out: Path, size) -> dict:
    """A template.json card (Pillow), its .jpg copy and its description, like the others."""
    from Template_Generator import jsontemplate
    res = jsontemplate.render(d.stem, d.cfg, str(out), size)
    if not res.get("ok"):
        return res
    remember(d)
    if d.profile.get("also_jpg") and out.suffix.lower() not in (".jpg", ".jpeg"):
        from PIL import Image
        from Template_Generator import pilrender
        res["jpg"] = pilrender.save_jpg(Image.open(out), str(out.with_suffix(".jpg")))
    try:
        res["txt"] = g.yd.write(d.stem, d.profile, described_cfg(d), res.get("output") or str(out))
    except Exception:
        import traceback
        res["warning"] = _("description not written:") + "\n" + traceback.format_exc()
    return res


def pillow_ready(stem: str) -> bool:
    """This template's kit (Template_Generator/kits/<stem>) exists and matches its .xcf."""
    if is_json(stem):
        return True
    try:
        from Template_Generator import kit
        return kit.kit_fresh(stem)
    except Exception:
        return False


def kit_busy(stem: str) -> bool:
    t = _kit_jobs.get(stem)
    return bool(t and t.is_alive())


def prepare_kit(stem: str, done=lambda res: None):
    """Export the template's kit in GIMP in the background (a few minutes, once per .xcf change)."""
    import threading
    if kit_busy(stem):
        return

    def job():
        try:
            from Template_Generator import kit
            res = kit.export(stem)
        except Exception as e:
            res = {"ok": False, "error": str(e)}
        done(res)
    t = threading.Thread(target=job, daemon=True, name=f"kit {stem}")
    _kit_jobs[stem] = t
    t.start()


def _render_pillow(d: Draft, g, acts, out: Path, size, upscaler, progress) -> dict:
    """The card from the template's kit with Pillow, its .jpg copy and its description (like RUNNER)."""
    from Template_Generator import pilrender
    want_jpg = out.suffix.lower() in (".jpg", ".jpeg")
    res = pilrender.render(d.stem, acts, str(out), size, upscaler, progress)
    if not res.get("ok"):
        return res
    if d.profile.get("also_jpg") and not want_jpg:
        from PIL import Image
        res["jpg"] = pilrender.save_jpg(Image.open(out), str(out.with_suffix(".jpg")))
    try:
        res["txt"] = g.yd.write(d.stem, d.profile, described_cfg(d), res.get("output") or str(out))
    except Exception:
        import traceback
        res["warning"] = _("description not written:") + "\n" + traceback.format_exc()
    if res.get("warnings"):
        res["warning"] = (res.get("warning", "") + "\n" + "\n".join(res["warnings"])).strip()
    remember(d)
    return res


def last_output(d: Draft) -> str:
    """The picture to show for this template: the one just made, else the file Generate would replace,
    else (numbered names: thumbnails, Starward) the newest one made."""
    if d.made and Path(d.made).exists():
        return d.made
    out = output_path(d)
    if not d.profile.get("numbered") or d.out.strip():
        return str(out) if out.exists() else ""
    base = re.sub(r"_\d+$", "", out.stem)
    pat = re.compile(re.escape(base) + r"_(\d+)$", re.IGNORECASE)
    try:
        made = [f for f in out.parent.iterdir() if pat.match(f.stem) and f.suffix.lower() in (".png", ".jpg")]
    except OSError:
        return ""
    return str(max(made, key=lambda f: f.stat().st_mtime)) if made else ""


def cut_off(path: str) -> int:
    """Percent of the picture's height that is fully transparent at the bottom (a render cut short when
    the GPU runs out of memory), 0 if none."""
    try:
        from PIL import Image
        im = Image.open(path)
        if "A" not in im.getbands():
            return 0
        a = im.getchannel("A")
        w, h = a.size
        empty = 0
        for y in range(h - 1, -1, -max(1, h // 200)):
            if a.crop((0, y, w, y + 1)).getextrema()[1] > 0:
                break
            empty = h - y
        return round(100 * empty / h) if empty > h * 0.02 else 0
    except Exception:
        return 0


def remember(d: Draft):
    """The card's values become the Template Generator's last settings for this template (as its own
    Generate does), so it opens on them."""
    g = generator()
    s = g.settings()
    s.setdefault("configs", {})[d.stem] = d.cfg
    s["tab"] = d.stem
    g.save_settings(s)


def open_in_generator(d: Draft | None = None):
    g = generator()
    if d is not None:
        remember(d)
        write_values(d)
    bat = g.dir / "Template Generator.bat"
    if bat.exists():
        subprocess.Popen(["cmd", "/c", str(bat)], cwd=str(g.dir), creationflags=0x08000000)
    else:
        os.startfile(g.dir)
