"""Template engine.

Pure-Python part (no GIMP needed): reads the layer catalog, turns a config
into a list of actions ("plan"), and describes them for checking.
Template_Abyss_HD has its own rules (LAYOUT, build_plan); the other templates
are described in profiles.py and handled by Model / generic_plan.
GIMP part (gimp_main): runs inside gimp-console to build the catalog or to
apply a plan and export the image. The .xcf itself is never saved.
"""
import html
import json
import os
import re
import subprocess
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
# Where the templates are edited and saved in GIMP. A template is read from here; the
# copy next to this script is only a backup, used when the file is not found here.
SOURCE_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Template GIMP")


def template_path(stem):
    """The .xcf of a template: the one in SOURCE_DIR, else the backup copy in HERE."""
    src = os.path.join(SOURCE_DIR, stem + ".xcf")
    return src if os.path.isfile(src) else os.path.join(HERE, stem + ".xcf")


def is_backup(xcf):
    """True if this template path is the backup copy (not the GIMP source folder)."""
    return os.path.normcase(os.path.dirname(os.path.abspath(xcf))) == os.path.normcase(HERE)
SLOTS = ("L", "M", "R")
SLOT_LABELS = {"L": "Left", "M": "Middle", "R": "Right"}
SIDE_LABELS = SLOT_LABELS  # sides of "place" fields (profiles.py)
# side a picture of a "place" field is made for: suffix _L, _M or _R ("Acheron_L";
# GIMP may add " #1" to a duplicate's name: "SW999_R #1")
SIDE_SUFFIX_RE = re.compile(r"(_)([LMR])(?= #\d+$|$)")
SYNC_LEVELS = ("I", "II", "III")
NONE = "(none)"

# --- Positions and layer names taken from the template. Edit here if the template changes.
LAYOUT = {
    # Valkyrie portraits are centred horizontally on these x values (y is kept).
    "portrait_center_x": {"L": 326, "M": 960, "R": 1603},
    "weapon_xy": {"L": (64, 927), "M": (698, 927), "R": (1341, 927)},
    "stigmata_xy": {"L": (196, 927), "M": (830, 927), "R": (1473, 927)},
    # the circle under each weapon's sync number (one per slot, "#n" copies): shown only with a sync number
    "sync_circle": "Sync Weapon",
    "rank_text": {"L": "SSS", "M": "S2", "R": "SS"},
    "atk_text": {"L": "ATK 1757", "M": "ATK 1647", "R": "ATK 1680 #1"},
    "boss_info_text": "QUA 520D",
    "score_text": "818+",
    "astral_name_text": "ASTRAL OP",
    # Astral Op ranks with no layer of their own: this text layer of "AstralRanks", given the rank as its text
    "astral_rank_texts": {"S": "SS #1"},
    # Boss name: typed, like Memorial (profiles.MA_HD "boss_name"). This text layer of the
    # "Boss Name" group gets the name (the group's other layers are hidden), sized
    # 19/16/13 to fit and left-aligned (centred vertically) on the name bar
    # (Back_Cadre_Boss_2), right of the boss type icon.
    "boss_name_text": "Herrscher of the Rimestar",
    "boss_name_fit": {"area": (1726, 210, 192, 45), "sizes": [19, 16, 13],
                      "unit": 4669 / 19, "align": "left"},
}
GROUPS = {
    "valk": "Valkyries", "weapon": "Weapons", "stigmata": "Stigmata",
    "sync": "Weapon Sync", "boss": "Boss", "boss_name": "Boss Name",
    "astral": "AstralOps", "astral_rank": "AstralRanks", "states": "States",
    "gear_type": "Gear Type",
}
# Boss states -> name prefixes of the layers to show in the "States" group.
STATES = {
    "Ice": ("ice",), "Lightning": ("lightning",), "Fire": ("fire",),
    "Physical": ("phys",), "Bleed": ("bleed",),
}
WEAPON_TILES = {"5*": "TuilesArmes5*", "6*": "TuilesArmes6*"}

# Output sizes offered in the interface (width, height); None = template size.
OUTPUT_SIZES = {
    "Template size": None,
    "1080p (1920×1080)": (1920, 1080),
    "1440p (2560×1440)": (2560, 1440),
    "4K (3840×2160)": (3840, 2160),
    "8K (7680×4320)": (7680, 4320),
}
UPSCALERS = {
    "gimp": "GIMP (NoHalo, built in)",
    "ai": "AI anime (Real-ESRGAN, sharper)",
}
REALESRGAN_DIR = os.path.join(HERE, "tools", "realesrgan")
REALESRGAN_EXE = os.path.join(REALESRGAN_DIR, "realesrgan-ncnn-vulkan.exe")


def ai_available():
    return os.path.exists(REALESRGAN_EXE)

TYPE_RE = re.compile(r"^(QUA|MECH|BIO|SD|PSY|IMG)( Blur)? ([LMR])$")
BOSS_TYPE_RE = re.compile(r"^Boss (QUA|MECH|BIO|SD|PSY|IMG)( Blur)?$")


def norm(name):
    return re.sub(r"\s+", " ", name.replace("_", " ")).strip()


def base_code(name):
    """'FoV #3' -> 'FoV' (GIMP adds #n to duplicate layer names)."""
    return re.sub(r"\s*#\d+$", "", name).strip()


def markup_text(markup):
    return html.unescape(re.sub(r"<[^>]+>", "", markup or ""))


# ----------------------------------------------------------------- catalog
def catalog_path(xcf):
    stem = os.path.splitext(os.path.basename(xcf))[0]
    return os.path.join(HERE, f".catalog_{stem}.json")  # kept here, not in SOURCE_DIR


# bump when the catalog gets new information, so older catalogs are read again
CATALOG_VERSION = 3


def samples_dir(xcf):
    """Folder of the colour samples (small images of coloured texts) of a template."""
    stem = os.path.splitext(os.path.basename(xcf))[0]
    return os.path.join(HERE, f".samples_{stem}")


def sample_spec(profile):
    """[(text layer, its colour layer or None)] for every text of a field with a Hue
    control (fields listing their layers by name): GIMP saves a small image of each
    one's coloured letters while reading the template, for the colour preview."""
    ov = profile.get("overlays", {})
    out = []
    for f in profile.get("fields", {}).values():
        if not f.get("hue"):
            continue
        ls = f.get("layers", [])
        names = [n for ns in ls.values() for n in ns] if isinstance(ls, dict) else list(ls)
        if not names and f.get("group"):  # texts of a group: those with a colour layer
            names = list(ov)
        out += [(n, ov.get(n)) for n in names]
    return out


def region_key(f):
    """Name of a "place" field's regions in the catalog: its region layer, or its
    block layers joined ("regions": {side: layer})."""
    r = f["regions"]
    return thumb_key(dict.fromkeys(r.values())) if isinstance(r, dict) else r


def region_layer(f, side):
    """Layer holding the block of `side` of a "place" field."""
    r = f["regions"]
    return r.get(side) if isinstance(r, dict) else r


def place_spec(profile):
    """[{group, regions, layers, seeds}] of the "place" fields: GIMP measures each region
    (one block of its region layer, found from its seed point) and where the pictures
    of the group are, while reading the template."""
    return [{"group": f["group"], "regions": region_key(f), "seeds": f["seeds"],
             "layers": {s: region_layer(f, s) for s in f["seeds"]}}
            for f in profile.get("fields", {}).values() if f["kind"] == "place"]


def hue_entries(f):
    """Controls of a "hue_layers" field: [[layer, ...]] (several layers share one)."""
    return [list(e) if isinstance(e, (list, tuple)) else [e] for e in f["layers"]]


def thumb_key(layers):
    return " + ".join(layers)


def thumb_spec(profile):
    """One entry per Hue control of the "hue_layers" fields ([layer, ...]): GIMP saves
    a small picture of those layers (as they look, filters applied) for its preview."""
    return [e for f in profile.get("fields", {}).values() if f["kind"] == "hue_layers"
            for e in hue_entries(f)]


def catalog_complete(data, profile):
    """False if the catalog lacks what this profile needs (read the template again)."""
    regs = data.get("regions", {})
    if any(p["regions"] not in regs for p in place_spec(profile)):
        return False
    names = Catalog(data).by_name
    return all(thumb_key(e) in data.get("thumbs", {}) for e in thumb_spec(profile)
               if any(n in names for n in e))


def load_catalog(xcf):
    p = catalog_path(xcf)
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        cat = json.load(f)
    if cat.get("xcf_mtime") != os.path.getmtime(xcf):
        return None  # template changed since the catalog was built
    if cat.get("version", 1) < CATALOG_VERSION:
        return None
    return cat


class Catalog:
    def __init__(self, data):
        self.data = data
        self.top = data["layers"]
        self.by_name = {}
        self.parent = {}

        def walk(items, parent):
            for it in items:
                self.by_name[it["name"]] = it
                self.parent[it["name"]] = parent
                walk(it.get("children", []), it["name"])
        walk(self.top, None)

    def group(self, key):
        g = self.by_name.get(GROUPS[key])
        return g["children"] if g else []

    def names(self, key):
        return [c["name"] for c in self.group(key)]

    def children(self, group_name):
        g = self.by_name.get(group_name)
        return g.get("children", []) if g else []

    def is_text(self, name):
        it = self.by_name.get(name, {})
        return "text" in it or "markup" in it

    def types(self):
        found = []
        for it in self.top:
            m = TYPE_RE.match(norm(it["name"]))
            if m and m.group(1) not in found:
                found.append(m.group(1))
        return found

    def text(self, name):
        it = self.by_name.get(name)
        if not it:
            return ""
        return it.get("text") or markup_text(it.get("markup"))


def nearest_slot(value, anchors):
    return min(SLOTS, key=lambda s: abs(anchors[s] - value))


def match_code(cat, key, code):
    """Layer in group `key` whose base code equals `code` (first one)."""
    for n in cat.names(key):
        if base_code(n) == code:
            return n
    return NONE


def boss_name_layer(cat):
    """The text layer that gets the typed boss name (LAYOUT, else the group's first)."""
    names = cat.names("boss_name")
    if LAYOUT["boss_name_text"] in names:
        return LAYOUT["boss_name_text"]
    return next((n for n in names if cat.is_text(n)), None)


def config_from_catalog(cat):
    """Read the choices currently visible in the template."""
    vis = lambda key: [c for c in cat.group(key) if c["visible"]]
    first = lambda key: (vis(key) or [{"name": NONE}])[0]["name"]
    shown_name = first("boss_name")
    cfg = {
        "boss": {"image": first("boss"),
                 "name": cat.text(shown_name) if shown_name != NONE else "",
                 "name_size": "Auto", "type": "",
                 "info": cat.text(LAYOUT["boss_info_text"]),
                 "states": [s for s, prefixes in STATES.items()
                            if any(c["visible"] and norm(c["name"]).lower().startswith(p)
                                   for c in cat.group("states") for p in prefixes)]},
        "astral": {"image": first("astral"), "rank": first("astral_rank"),
                   "name": cat.text(LAYOUT["astral_name_text"])},
        "score": cat.text(LAYOUT["score_text"]),
        "weapon_tiles": next((k for k, v in WEAPON_TILES.items()
                              if cat.by_name.get(v, {}).get("visible")), "6*"),
        "slots": {s: {"valk": NONE, "weapon": NONE, "stigmata": NONE, "type": "",
                      "rank": cat.text(LAYOUT["rank_text"][s]),
                      "atk": cat.text(LAYOUT["atk_text"][s]).replace("ATK", "").strip(),
                      "sync": "I"} for s in SLOTS},
        "hue": {},  # {layer: shift} of the Hue controls (profiles: Template_Abyss_HD)
    }
    for it in cat.top:
        m = BOSS_TYPE_RE.match(norm(it["name"]))
        if m and it["visible"]:
            cfg["boss"]["type"] = m.group(1)
        m = TYPE_RE.match(norm(it["name"]))
        if m and it["visible"]:
            cfg["slots"][m.group(3)]["type"] = m.group(1)
    pc = LAYOUT["portrait_center_x"]
    for c in vis("valk"):
        cfg["slots"][nearest_slot(c["x"] + c["w"] / 2, pc)]["valk"] = c["name"]
    for key, anchors in (("weapon", LAYOUT["weapon_xy"]), ("stigmata", LAYOUT["stigmata_xy"])):
        ax = {s: anchors[s][0] for s in SLOTS}
        for c in vis(key):
            cfg["slots"][nearest_slot(c["x"], ax)][key] = c["name"]
    wx = {s: LAYOUT["weapon_xy"][s][0] for s in SLOTS}
    for c in vis("sync"):
        cfg["slots"][nearest_slot(c["x"], wx)]["sync"] = base_code(c["name"])
    return cfg


# -------------------------------------------------------------------- plan
def build_plan(cat, cfg):
    """Return (actions, warnings). Actions: ('show', name, bool), ('move', name, x, y),
    ('text', name, value)."""
    acts, warn = [], []
    slots = cfg["slots"]

    def show_only(key, chosen):
        g = GROUPS[key]
        if g in cat.by_name:
            acts.append(("show", g, True))
        for n in cat.names(key):
            acts.append(("show", n, n in chosen))

    # Boss
    show_only("boss", [cfg["boss"]["image"]])
    name_layer, name = boss_name_layer(cat), cfg["boss"]["name"].strip()
    show_only("boss_name", [name_layer] if name else [])
    if name_layer is None:
        warn.append(f"No text layer in group '{GROUPS['boss_name']}' for the boss name.")
    elif name:
        size = str(cfg["boss"].get("name_size") or "Auto")
        acts.append(("fit_text", name_layer, cfg["boss"]["name"],
                     dict(LAYOUT["boss_name_fit"], area=list(LAYOUT["boss_name_fit"]["area"]),
                          size=None if size == "Auto" else int(size))))
    for it in cat.top:
        m = BOSS_TYPE_RE.match(norm(it["name"]))
        if m:
            acts.append(("show", it["name"], m.group(1) == cfg["boss"]["type"]))
    acts.append(("text", LAYOUT["boss_info_text"], cfg["boss"]["info"]))
    states = [c["name"] for c in cat.group("states")
              if any(norm(c["name"]).lower().startswith(p)
                     for s in cfg["boss"]["states"] for p in STATES[s])]
    show_only("states", states)

    # Astral Op
    show_only("astral", [cfg["astral"]["image"]])
    rank = cfg["astral"]["rank"]
    rank_layer = LAYOUT["astral_rank_texts"].get(rank, rank)
    show_only("astral_rank", [rank_layer])
    if rank_layer != rank:
        acts.append(("text", rank_layer, rank))
    acts.append(("text", LAYOUT["astral_name_text"], cfg["astral"]["name"]))
    acts.append(("text", LAYOUT["score_text"], cfg["score"]))
    for k, v in WEAPON_TILES.items():
        if v in cat.by_name:
            acts.append(("show", v, k == cfg["weapon_tiles"]))

    # Team slots
    for key in ("valk", "weapon", "stigmata"):
        chosen = [slots[s][key] for s in SLOTS if slots[s][key] != NONE]
        dup = {n for n in chosen if chosen.count(n) > 1}
        for n in dup:
            warn.append(f"'{n}' is used in more than one slot: a layer can only be in one place.")
        show_only(key, chosen)
    wx = {s: LAYOUT["weapon_xy"][s][0] for s in SLOTS}
    sync_layers = {(nearest_slot(c["x"], wx), base_code(c["name"])): c["name"]
                   for c in cat.group("sync")}
    synced = {s for s in SLOTS if slots[s].get("sync")              # weapon_up: a weapon uploaded in the Card page
              and (slots[s]["weapon"] != NONE or slots[s].get("weapon_up"))}
    show_only("sync", [sync_layers.get((s, slots[s]["sync"])) for s in synced])
    for it in cat.top:                                             # the circle under the number: with it
        if base_code(it["name"]) == LAYOUT["sync_circle"]:
            acts.append(("show", it["name"], nearest_slot(it["x"], wx) in synced))

    for s in SLOTS:
        sl, lab = slots[s], SLOT_LABELS[s]
        if sl["valk"] == NONE:
            warn.append(f"{lab}: no valkyrie selected.")
        else:
            it = cat.by_name[sl["valk"]]
            x = round(LAYOUT["portrait_center_x"][s] - it["w"] / 2)
            acts.append(("move", sl["valk"], x, it["y"]))
            code = base_code(sl["valk"])
            for key in ("weapon", "stigmata"):
                if sl[key] == NONE:
                    warn.append(f"{lab}: no {key} selected.")
                elif base_code(sl[key]) != code:
                    warn.append(f"{lab}: {key} '{sl[key]}' does not match valkyrie '{code}'.")
        for key, anchor in (("weapon", "weapon_xy"), ("stigmata", "stigmata_xy")):
            if sl[key] != NONE:
                acts.append(("move", sl[key], *LAYOUT[anchor][s]))
        if not sl["type"]:
            warn.append(f"{lab}: no type selected.")
        acts.append(("text", LAYOUT["rank_text"][s], sl["rank"]))
        acts.append(("text", LAYOUT["atk_text"][s], f"ATK {sl['atk']}".strip()))
    for it in cat.top:
        m = TYPE_RE.match(norm(it["name"]))
        if m:
            acts.append(("show", it["name"], m.group(1) == slots[m.group(3)]["type"]))
    for n, h in (cfg.get("hue") or {}).items():
        if int(h or 0):
            acts.append(("hue", n, int(h), {}))

    missing ={a[1] for a in acts if a[1] not in cat.by_name}
    for n in sorted(missing):
        warn.append(f"Layer '{n}' not found in the template; it will be skipped.")
    acts = [a for a in acts if a[1] not in missing]
    return acts, warn


def describe_plan(cat, acts):
    """Only what differs from the template as saved."""
    lines = []
    for a in acts:
        it = cat.by_name[a[1]]
        where = f"{cat.parent[a[1]]} / {a[1]}" if cat.parent[a[1]] else a[1]
        if a[0] == "show" and it["visible"] != a[2]:
            lines.append(f"{'SHOW' if a[2] else 'hide'}  {where}")
        elif a[0] == "move" and (it["x"], it["y"]) != (a[2], a[3]):
            lines.append(f"MOVE  {where}: ({it['x']}, {it['y']}) -> ({a[2]}, {a[3]})")
        elif a[0] == "text" and cat.text(a[1]) != a[2]:
            lines.append(f"TEXT  {where}: {cat.text(a[1])!r} -> {a[2]!r}")
        elif a[0] == "fit_text":
            size = a[3].get("size") or "auto size"
            lines.append(f"TEXT  {where}: {cat.text(a[1])!r} -> {a[2]!r} "
                         f"({size}, {'left-aligned' if a[3].get('align') == 'left' else 'centred'})")
        elif a[0] == "boost_pattern":
            lines.append(f"STRIPES  {where} [{', '.join(a[3]['slots'])}] -> {a[2]}%")
        elif a[0] == "recolor":
            lines.append(f"COLOUR  {where} [{a[3].get('slot', '')}] -> {a[2]}")
        elif a[0] == "overlay":
            o = a[3]
            if o["copy"] or o["hue"]:
                lines.append(f"COLOUR  {where}: colour layer '{a[2]}'"
                             + (" (a copy)" if o["copy"] else "")
                             + (f", hue {o['hue']:+d}°" if o["hue"] else ""))
        elif a[0] == "hue":
            lines.append(f"HUE  {where}: {a[2]:+d}°"
                         + (f" (colour of '{a[3]['text']}')" if a[3].get("text") else ""))
        elif a[0] == "place":
            o = a[3]
            side = SIDE_LABELS.get(o["side"], o["side"])
            if o.get("mirror") is not None:
                lines.append(f"MIRROR  {where}: flipped into the {side} block, "
                             f"renamed '{o['rename']}'")
            moved = f", moved by ({o['move'][0]:+d}, {o['move'][1]:+d})" if any(o["move"]) else ""
            lines.append(f"MASK  {where}: cut to the {side} block of '{a[2]}'{moved}")
    order = {"SHOW": 0, "MOVE": 1, "MIRROR": 2, "MASK": 2, "TEXT": 3, "COLOUR": 4, "HUE": 5,
             "STRIPES": 6, "hide": 7}
    return sorted(lines, key=lambda l: order[l.split()[0]])


# ------------------------------------------------- generic (profile) templates
DUP_WARNING = "is used in more than one slot"  # the GUI blocks generation on these


def nearest_anchor(anchors, x, y):
    return min(anchors, key=lambda s: (anchors[s][0] - x) ** 2 + (anchors[s][1] - y) ** 2)


class Model:
    """A profile (see profiles.py) resolved against a template's catalog."""

    def __init__(self, cat, profile):
        self.cat, self.profile = cat, profile
        self.fields = {fid: self._resolve(f) for fid, f in profile.get("fields", {}).items()}
        self.sections = [dict(s) for s in profile.get("sections", [])]
        self._add_other_layers(auto=profile.get("auto", False))
        # slots of each field = every slot a section shows it in
        for f in self.fields.values():
            f["slots"] = []
        for sec in self.sections:
            for fid, _ in sec["rows"]:
                for s in sec.get("slots", [""]):
                    if s not in self.fields[fid]["slots"]:
                        self.fields[fid]["slots"].append(s)

    # -- resolving
    def _scope(self, f):
        return self.cat.children(f["scope"]) if f.get("scope") else self.cat.top

    def _layers(self, f):
        if "group" in f:
            return [c["name"] for c in self.cat.children(f["group"])]
        if "regex" in f:
            rx = re.compile(f["regex"])
            return [it["name"] for it in self._scope(f) if rx.search(it["name"])]
        return [n for n in f.get("layers", []) if n in self.cat.by_name]

    def _resolve(self, f):
        f = dict(f)
        kind = f["kind"]
        if kind in ("pick", "one_of", "toggles", "texts", "place"):
            f["options"] = self._layers(f)
        elif kind == "hue_layers":  # "groups": the layers of each control that exist
            f["groups"] = [(thumb_key(e), [n for n in e if n in self.cat.by_name])
                           for e in hue_entries(f)]
            f["options"] = [n for _, ns in f["groups"] for n in ns]
        elif kind == "variant":
            rx = re.compile(f["regex"])
            items = self._scope(f)
            fam = {}
            for i, it in enumerate(items):
                m = rx.search(it["name"])
                if not m:
                    continue
                key = (m.group(1), m.group(2) if rx.groups > 1 else "")
                names = fam.setdefault(key, [])
                names.append(it["name"])
                nxt = items[i + 1]["name"] if i + 1 < len(items) else ""
                if f.get("pair_next") and f["pair_next"] in nxt and not rx.search(nxt):
                    names.append(nxt)
            f["family"] = fam
        elif kind == "text":
            f["layers"] = {s: [n for n in ns if n in self.cat.by_name]
                           for s, ns in f["layers"].items()}
        elif kind == "fit_text":
            f["options"] = self._layers({"group": f["group"]}) if f.get("group") else []
            f["layers"] = {s: n for s, n in f["layers"].items() if n in self.cat.by_name}
        return f

    # -- "place" fields: pictures put in one block (side) of a region layer
    def regions(self, fid):
        """{side: [x1, y1, x2, y2]} of the blocks of the field's region layer."""
        return self.cat.data.get("regions", {}).get(region_key(self.fields[fid]), {})

    def place_home(self, fid, name):
        """Side the picture is placed for in the template: its name's suffix (_L, _M,
        _R), else the block nearest to the middle of what shows of it (its pixels, cut
        by its mask). None if unknown."""
        m = SIDE_SUFFIX_RE.search(name)
        if m:
            return m.group(2)
        regs = self.regions(fid)
        b = self.cat.data.get("bounds", {}).get(name)
        if not regs or not b:
            return None
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        return min(regs, key=lambda s: ((regs[s][0] + regs[s][2]) / 2 - cx) ** 2
                   + ((regs[s][1] + regs[s][3]) / 2 - cy) ** 2)

    def place_shift(self, fid, name, side):
        """(dx, dy) moving the picture from its home block to `side` (block centres)."""
        regs, home = self.regions(fid), self.place_home(fid, name)
        if not home or home == side or side not in regs:
            return 0, 0
        a, b = regs[home], regs[side]
        return (round((b[0] + b[2] - a[0] - a[2]) / 2),
                round((b[1] + b[3] - a[1] - a[3]) / 2))

    def place_mirror(self, fid, name, side):
        """For a picture named _L put on the right (or _R on the left): (axis x, dy,
        new name). The picture is flipped around the vertical line half way between the
        two blocks, which lands it in the other block as it was framed in its own, and
        it takes the other side's suffix. None when no mirror is needed."""
        m = SIDE_SUFFIX_RE.search(name)
        regs = self.regions(fid)
        if not m or {m.group(2), side} != {"L", "R"} or not {"L", "R"} <= set(regs):
            return None
        a, b = regs[m.group(2)], regs[side]
        axis = (a[0] + a[2] + b[0] + b[2]) / 4
        dy = round((b[1] + b[3] - a[1] - a[3]) / 2)
        new = name[:m.start(2)] + side + name[m.end(2):]
        return axis, dy, new

    def variant_options(self, fid, slot):
        fam = self.fields[fid]["family"]
        return sorted({o for (o, s) in fam if s == slot}, key=str.lower)

    def hue_target(self, text_layer):
        """Layer a Hue shift of this text is applied to: its colour layer (overlay), or
        the text itself if it has a colour; None for plain black / white text."""
        o = self.profile.get("overlays", {}).get(text_layer)
        if o and o in self.cat.by_name:
            return o
        it = self.cat.by_name.get(text_layer, {})
        colors = re.findall(r'foreground="(#[0-9a-fA-F]{6})', it.get("markup") or "")
        if not colors and it.get("color"):
            colors = [it["color"]]
        return text_layer if any(_has_hue(c) for c in colors) else None

    def always_hidden(self):
        """Layers never shown: "always_hidden", and the top-level layers whose name
        matches "always_hidden_regex"."""
        names = list(self.profile.get("always_hidden", []))
        rx = self.profile.get("always_hidden_regex")
        if rx:
            names += [it["name"] for it in self.cat.top if re.search(rx, it["name"])]
        return list(dict.fromkeys(names))

    def used_layers(self):
        used = set()
        for f in self.fields.values():
            used.update(f.get("options", []))
            if "group" in f:
                used.add(f["group"])
            if f.get("scope"):
                used.add(f["scope"])
            if f.get("regions"):  # reference layer(s) of a "place" field
                r = f["regions"]
                used.update(r.values() if isinstance(r, dict) else [r])
            for names in f.get("family", {}).values():
                used.update(names)
            if f["kind"] == "text":
                for names in f["layers"].values():
                    used.update(names)
            if f["kind"] == "fit_text":
                used.update(f["layers"].values())
        rc = self.profile.get("recolor")
        if rc:
            used.update(rc["layers"])
        used.update(self.always_hidden())
        # colour layers follow their text (shown / hidden with it)
        used.update(self.profile.get("overlays", {}).values())
        return used

    def _add_other_layers(self, auto):
        """Everything at the top level not covered by a field, so nothing is out of reach."""
        used = self.used_layers()
        rest = [it for it in self.cat.top if it["name"] not in used]
        if auto:
            for it in rest:
                if it["group"] and it.get("children"):
                    fid = "_group_" + it["name"]
                    self.fields[fid] = {"kind": "toggles", "group": it["name"],
                                        "options": [c["name"] for c in it["children"]]}
                    self.sections.append({"title": f"{it['name']} (tick the ones to show)",
                                          "rows": [(fid, "")]})
            used = self.used_layers()
            rest = [it for it in self.cat.top if it["name"] not in used]
        texts = [it["name"] for it in rest if self.cat.is_text(it["name"])]
        others = [it["name"] for it in rest if not self.cat.is_text(it["name"])]
        if texts:
            self.fields["_texts"] = {"kind": "texts", "options": texts}
            self.sections.append({"title": "Other text layers", "rows": [("_texts", "")],
                                  "advanced": not auto})
        if others:
            self.fields["_layers"] = {"kind": "toggles", "options": others}
            self.sections.append({"title": "Other layers (tick the ones to show)",
                                  "rows": [("_layers", "")], "advanced": not auto})

    # -- config
    def config_from_catalog(self):
        cat, cfg = self.cat, {}
        vis = lambda n: cat.by_name.get(n, {}).get("visible", False)
        for fid, f in self.fields.items():
            kind = f["kind"]
            if kind == "pick":
                val = {s: NONE for s in f["slots"]}
                for n in f["options"]:
                    if not vis(n):
                        continue
                    it = cat.by_name[n]
                    s = nearest_anchor(f["anchors"], it["x"], it["y"]) if f.get("anchors") else ""
                    if val.get(s) == NONE:
                        val[s] = n
                cfg[fid] = val
            elif kind == "variant":
                val = {s: NONE for s in f["slots"]}
                for (o, s), names in f["family"].items():
                    if s in val and val[s] == NONE and any(vis(n) for n in names):
                        val[s] = o
                cfg[fid] = val
            elif kind == "one_of":
                cfg[fid] = next((n for n in f["options"] if vis(n)), NONE)
            elif kind == "toggles":  # a hidden group hides everything in it
                group_on = vis(f["group"]) if f.get("group") else True
                cfg[fid] = [n for n in f["options"] if vis(n) and group_on]
            elif kind == "text":
                cfg[fid] = {s: {"show": vis(ns[0]) if ns else False,
                                "text": cat.text(ns[0]) if ns else ""}
                            for s, ns in f["layers"].items()}
            elif kind == "texts":
                cfg[fid] = {n: {"show": vis(n), "text": cat.text(n)} for n in f["options"]}
            elif kind == "fit_text":
                cfg[fid] = {s: {"text": cat.text(n), "size": "Auto"}
                            for s, n in f["layers"].items()}
            elif kind == "place":  # shown pictures on the side they are placed for
                group_on = vis(f["group"])
                cfg[fid] = {n: (self.place_home(fid, n) or NONE)
                            if vis(n) and group_on else NONE for n in f["options"]}
            elif kind == "hue_layers":
                cfg[fid] = {n: 0 for n in f["options"]}
            if kind in ("text", "texts") and f.get("hue"):
                for v in cfg[fid].values():
                    v["hue"] = 0
        return cfg

    def merge(self, cfg):
        """A saved config laid over the template's current state (unknown keys dropped)."""
        out = self.config_from_catalog()
        for fid, v in (cfg or {}).items():
            if fid == "_insert" and isinstance(v, dict):    # pictures put in from outside the template (King)
                out[fid] = v
                continue
            if fid not in out:
                continue
            if isinstance(out[fid], dict) and isinstance(v, dict):
                for k, vv in v.items():
                    if k in out[fid] and type(out[fid][k]) is type(vv):
                        out[fid][k] = vv
            elif type(out[fid]) is type(v):
                out[fid] = v
        return out

    def validate(self, cfg):
        errs = []
        for fid, f in self.fields.items():
            if fid not in cfg:
                continue
            if f["kind"] == "pick":
                for s, n in cfg[fid].items():
                    if n != NONE and n not in f["options"]:
                        errs.append(f"'{n}' is not a layer of group '{f['group']}'.")
            elif f["kind"] == "one_of":
                if cfg[fid] != NONE and cfg[fid] not in f["options"]:
                    errs.append(f"'{cfg[fid]}' is not one of the choices.")
            elif f["kind"] == "place":
                for n, side in cfg[fid].items():
                    if side != NONE and side not in f["seeds"]:
                        errs.append(f"'{n}': unknown side '{side}'.")
        return errs

    # -- plan
    def build_plan(self, cfg):
        acts, warn = [], []
        cat = self.cat
        # slots holding a picture uploaded in the Card page (cfg["_upload"], keyed by slot) count as filled
        self._uploaded = {(u.get("field"), u.get("slot") or k) for k, u in (cfg.get("_upload") or {}).items()
                          if isinstance(u, dict) and u.get("pic")}             # (field, slot)
        for fid, f in self.fields.items():
            kind, val = f["kind"], cfg.get(fid)
            if val is None:
                continue
            if kind == "pick":
                chosen = [n for n in val.values() if n != NONE]
                for n in sorted({n for n in chosen if chosen.count(n) > 1}):
                    warn.append(f"'{n}' {DUP_WARNING}: a layer can only be in one place.")
                acts.append(("show", f["group"], True))
                acts += [("show", n, n in chosen) for n in f["options"]]
                if f.get("anchors"):
                    an = f["anchors"]
                    for s, n in val.items():
                        if n == NONE or s not in an:
                            continue
                        it = cat.by_name[n]
                        o = an[nearest_anchor(an, it["x"], it["y"])]
                        acts.append(("move", n, it["x"] + an[s][0] - o[0],
                                     it["y"] + an[s][1] - o[1]))
            elif kind == "variant":
                # "only_with": hidden in slots where that field is left empty
                dep = cfg.get(f.get("only_with"), {})
                for (o, s), names in f["family"].items():
                    on = val.get(s) == o and (dep.get(s) != NONE
                                              or (f.get("only_with"), s) in getattr(self, "_uploaded", ()))
                    acts += [("show", n, on) for n in names]
            elif kind == "one_of":
                acts += [("show", n, n == val) for n in f["options"]]
            elif kind == "toggles":
                if f.get("group"):
                    acts.append(("show", f["group"], bool(val)))
                    if not val:  # group hidden: leave its layers as they are
                        continue
                acts += [("show", n, n in val) for n in f["options"]]
            elif kind == "text":
                for s, ns in f["layers"].items():
                    if s in val:
                        acts += [("text", n, val[s]["text"]) for n in ns]
            elif kind == "texts":
                for n in f["options"]:
                    if n in val:
                        acts.append(("show", n, val[n]["show"]))
                        acts.append(("text", n, val[n]["text"]))
            elif kind == "fit_text":
                if f.get("group"):
                    acts.append(("show", f["group"], True))
                used = [f["layers"][s] for s in val if s in f["layers"]]
                acts += [("show", n, n in used) for n in f["options"]]
                for s, v in val.items():
                    if s not in f["layers"]:
                        continue
                    size = v.get("size", "Auto")
                    if not v["text"].strip():
                        acts.append(("show", f["layers"][s], False))
                        continue
                    acts.append(("fit_text", f["layers"][s], v["text"],
                                 {"area": list(f["areas"][s]), "sizes": list(f["sizes"]),
                                  "unit": f["unit"], "align": f.get("align", "center"),
                                  "size": None if size in ("", "Auto") else int(size)}))
            elif kind == "place":
                acts += self._place_actions(fid, f, val, warn)
            elif kind == "hue_layers":
                for n in f["options"]:
                    if int(val.get(n) or 0):
                        acts.append(("hue", n, int(val[n]), {}))
        acts += self._recolor_actions(cfg)
        # reference layers (e.g. a colour palette) never go in the image
        acts += [("show", n, False) for n in self.always_hidden()]
        acts = [a for a in acts if a[1] in cat.by_name
                # unchanged text is left alone so its styling is never touched
                and not (a[0] == "text" and a[2] == cat.text(a[1]))]
        # done last: after the texts are set (the letters' masks are made from them)
        acts += self._overlay_actions(cfg, acts) + self._hue_actions(cfg)
        for a in acts:
            if a[0] == "text" and _styled_parts(cat.by_name[a[1]].get("markup")) > 1:
                warn.append(f"Text '{a[1]}' has several styles; the new text will use "
                            "one style only.")
        return acts, warn

    def _place_actions(self, fid, f, val, warn):
        """Shown pictures: moved from the block they are placed for to the chosen one,
        then masked to that block (the excess cut off)."""
        sides = f.get("side_labels", SIDE_LABELS)
        regs = self.regions(fid)
        acts = [("show", f["group"], True)]
        acts += [("show", n, val.get(n, NONE) != NONE) for n in f["options"]]
        per_side = {}
        for n in f["options"]:
            side = val.get(n, NONE)
            if side == NONE:
                continue
            per_side.setdefault(side, []).append(n)
            if side not in regs:
                warn.append(f"'{n}': block '{sides.get(side, side)}' was not found in "
                            f"'{region_layer(f, side)}'; the picture is shown without a "
                            "new mask.")
                continue
            opts = {"side": side, "seed": list(f["seeds"][side])}
            mirror = self.place_mirror(fid, n, side)
            if mirror:  # _L to the right / _R to the left: flipped, not slid
                opts.update(move=[0, mirror[1]], mirror=mirror[0], rename=mirror[2])
                if mirror[2] in self.cat.by_name:
                    warn.append(f"'{n}' is mirrored to the {sides.get(side, side)} side, but "
                                f"'{mirror[2]}' already exists (made for that side): you may "
                                "prefer it.")
            else:
                opts["move"] = list(self.place_shift(fid, n, side))
            acts.append(("place", n, region_layer(f, side), opts))
        for side, ns in per_side.items():
            if len(ns) > 1:
                warn.append(f"{f['group']}: {len(ns)} pictures on the {sides.get(side, side)} "
                            f"side ({', '.join(ns)}).")
        return acts

    def overlays(self):
        return {t: o for t, o in self.profile.get("overlays", {}).items()
                if t in self.cat.by_name and o in self.cat.by_name}

    def _text_hues(self, cfg):
        """{text layer: hue shift} for the texts of fields with a Hue control."""
        hues = {}
        for fid, f in self.fields.items():
            if not f.get("hue") or f["kind"] not in ("text", "texts") or fid not in cfg:
                continue
            if f["kind"] == "text":
                pairs = [(n, v) for s, v in cfg[fid].items() for n in f["layers"].get(s, [])]
            else:
                pairs = [(n, cfg[fid][n]) for n in f["options"] if n in cfg[fid]]
            for n, v in pairs:
                hues[n] = int(v.get("hue") or 0)
        return hues

    def _overlay_actions(self, cfg, acts):
        """Colour layers of the texts that are shown. A colour layer shared by several
        shown texts is used by the first one and copied for the others, so each text
        gets its own letters and its own hue."""
        cat, overlays = self.cat, self.overlays()
        if not overlays:
            return []
        visible = {t: cat.by_name[t]["visible"] for t in overlays}
        changed = set()
        for a in acts:
            if a[1] in overlays and a[0] == "show":
                visible[a[1]] = a[2]
            elif a[1] in overlays and a[0] == "text":
                changed.add(a[1])
        hues = self._text_hues(cfg)
        # a colour layer serving several texts may hold the letters of another one
        targets = list(overlays.values())
        shared = {o for o in targets if targets.count(o) > 1}
        claimed, out = {}, []
        for t, o in overlays.items():
            if not visible[t]:
                continue
            copy = o in claimed
            claimed.setdefault(o, t)
            # letters remade when the text changed, when the colour layer is shared, or
            # when a layer has no mask yet ("mask" missing from an old catalog: assume
            # the template has them)
            remask = (copy or o in shared or t in changed
                      or not cat.by_name[o].get("mask", True)
                      or not cat.by_name[t].get("mask", True))
            hue = hues.get(t, 0)
            if copy or remask or hue:
                out.append(("overlay", t, o, {"copy": copy, "remask": remask, "hue": hue}))
        # copies first, so they are taken before the original gets its own hue
        out.sort(key=lambda a: not a[3]["copy"])
        shows = [("show", o, o in claimed) for o in dict.fromkeys(overlays.values())]
        return shows + out

    def _hue_actions(self, cfg):
        """Hue shifts of coloured texts that have no colour layer (those with one are
        shifted by their "overlay" action)."""
        overlays = self.overlays()
        acts = []
        for n, hue in self._text_hues(cfg).items():
            if hue and n not in overlays and self.hue_target(n) == n:
                acts.append(("hue", n, hue, {"text": n}))
        return acts

    def _recolor_actions(self, cfg):
        rc = self.profile.get("recolor")
        if not rc or rc["field"] not in cfg:
            return []
        acts = []
        empty = rc.get("empty", {})  # {"color": ..., "fields": [...]}: slot left empty
        boosts = {}  # stripe opacity -> [(slot, rect)]
        for s, opt in cfg[rc["field"]].items():
            color = rc["colors"].get(opt)
            if empty and any(cfg.get(fid, {}).get(s) == NONE and (fid, s) not in getattr(self, "_uploaded", ())
                             for fid in empty.get("fields", [])):
                color = empty["color"]
            rect = rc["rects"].get(s)
            if not color or not rect:
                continue
            for layer, how in rc["layers"].items():
                top, bottom = how.get("grow", (0, 0))
                x, y, w, h = rect
                acts.append(("recolor", layer, color,
                             {"slot": s, "mode": how.get("mode", "fill"),
                              "rect": [x, y - top, w, h + top + bottom],
                              "palette": rc.get("palette", [])}))
            # stronger stripes for the types whose colour hides them
            pat = rc.get("pattern")
            if pat and color != empty.get("color") and opt in pat["opacity"]:
                boosts.setdefault(pat["opacity"][opt], []).append((s, list(rect)))
        for opacity, slots in sorted(boosts.items()):
            acts.append(("boost_pattern", pat["layer"], opacity,
                         {"base": pat["base"], "slots": [s for s, _ in slots],
                          "rects": [r for _, r in slots]}))
        return acts


def _has_hue(color):
    """'#rrggbb' that is not a grey (black / white / grey have no hue to shift)."""
    rgb = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    return max(rgb) - min(rgb) > 12


def _styled_parts(markup):
    return len([m for m in re.finditer(r">([^<]+)<", markup or "") if m.group(1).strip()])


# ------------------------------------------------------- run GIMP (from GUI)
GIMP_EXES = ("gimp-console-3.exe", "gimp-console-3.0.exe")
# GIMP is optional: template.json templates and prepared kits render with Pillow. Only .xcf templates need it
# (reading their layers, preparing their kit, rendering them before that).
def N_(text):                    # marks a text the app translates where it shows it (studio/i18n.py); no-op here
    return text


GIMP_MISSING = N_("GIMP not found: Fast renderer only")
GIMP_NOT_FOUND = ("GIMP 3 not found: .xcf templates need it (Settings › Folders › GIMP 3 to pick its folder). "
                  "template.json templates render without it.")
USER_SETTINGS = os.path.join(os.path.dirname(HERE), "user_settings.json")   # Honkai Studio's, key "gimp_folder"


def gimp_in(folder):
    """gimp-console-3.exe in a GIMP install folder (or its bin folder), else None."""
    if not folder:
        return None
    if os.path.isfile(folder) and folder.lower().endswith(".exe"):
        return folder
    for sub in ("bin", ""):
        for exe in GIMP_EXES:
            p = os.path.join(folder, sub, exe)
            if os.path.isfile(p):
                return p
    return None


def detect_gimp():
    """GIMP 3 where its installer puts it (for all users or just this one), or on PATH. None if not found."""
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")]
    roots = [os.path.join(r, "GIMP 3") for r in roots if r]
    if os.environ.get("LOCALAPPDATA"):
        roots.append(os.path.join(os.environ["LOCALAPPDATA"], "Programs", "GIMP 3"))
    for r in roots:
        if (p := gimp_in(r)):
            return p
    import shutil
    return next((p for p in map(shutil.which, GIMP_EXES) if p), None)


def find_gimp():
    """gimp-console-3.exe, or None. HONKAI_GIMP (a folder or the .exe) overrides everything (empty value =
    unset), then the folder picked in Settings › Folders, then the usual install places."""
    env = os.environ.get("HONKAI_GIMP")
    if env:
        return gimp_in(env)
    try:
        with open(USER_SETTINGS, encoding="utf-8") as f:
            chosen = json.load(f).get("gimp_folder", "")
    except (OSError, ValueError, AttributeError):
        chosen = ""
    return gimp_in(chosen) or detect_gimp()


def gimp_folder(exe=None):
    """The GIMP install folder (the one holding bin\\) of exe / the GIMP found, "" if none."""
    exe = exe if exe is not None else find_gimp()
    if not exe:
        return ""
    d = os.path.dirname(exe)
    return os.path.dirname(d) if os.path.basename(d).lower() == "bin" else d


def gimp_python():
    """GIMP 3's own python.exe (next to gimp-console), or None."""
    exe = find_gimp()
    p = exe and os.path.join(os.path.dirname(exe), "python.exe")
    return p if p and os.path.isfile(p) else None


def run_gimp(job, timeout=600):
    """Run a job ({'mode': 'catalog'|'render', ...}) in gimp-console. Returns result dict."""
    gimp = find_gimp()
    if not gimp:
        return {"ok": False, "error": GIMP_NOT_FOUND}
    job_file = os.path.join(HERE, ".job.json")
    result_file = os.path.join(HERE, ".result.json")
    job["result"] = result_file
    with open(job_file, "w", encoding="utf-8") as f:
        json.dump(job, f)
    if os.path.exists(result_file):
        os.remove(result_file)
    cmd = (f"import sys; sys.path.insert(0, {HERE!r}); "
           f"import template_engine; template_engine.gimp_main({job_file!r})")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run([gimp, "-i", "--quit", "--batch-interpreter", "python-fu-eval",
                           "-b", cmd], capture_output=True, text=True, timeout=timeout,
                          creationflags=flags, errors="replace")
    if os.path.exists(result_file):
        with open(result_file, encoding="utf-8") as f:
            return json.load(f)
    return {"ok": False, "error": "GIMP did not return a result.\n" + proc.stderr[-3000:]}


def save_jpg(src, dst, quality=95):
    """A .jpg copy of an image (transparent parts on black, as JPEG has no alpha)."""
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    pix = GdkPixbuf.Pixbuf.new_from_file(src)
    if pix.get_has_alpha():
        w, h = pix.get_width(), pix.get_height()
        flat = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, w, h)
        flat.fill(0x000000ff)
        pix.composite(flat, 0, 0, w, h, 0, 0, 1, 1, GdkPixbuf.InterpType.NEAREST, 255)
        pix = flat
    pix.savev(dst, "jpeg", ["quality"], [str(quality)])
    return dst


def render(xcf, actions, output, size=None, upscaler="gimp", progress=lambda msg: None):
    """Render the image; size=(w, h) enlarges it with the chosen upscaler."""
    if not size or upscaler == "gimp":
        progress("Generating in GIMP…" + (f" (then scaling to {size[0]}×{size[1]})" if size else ""))
        return run_gimp({"mode": "render", "xcf": xcf, "actions": actions,
                         "output": output, "size": size})
    if not ai_available():
        return {"ok": False, "error": f"Real-ESRGAN not found:\n{REALESRGAN_EXE}"}
    base = os.path.join(HERE, ".render_base.png")
    progress("Generating in GIMP (1/2)…")
    res = run_gimp({"mode": "render", "xcf": xcf, "actions": actions, "output": base})
    if not res.get("ok"):
        return res
    progress("AI upscaling (2/2)… this can take a minute")
    try:
        ai_upscale(base, output, size)
    except Exception as e:
        return {"ok": False, "error": f"AI upscaling failed:\n{e}"}
    finally:
        if os.path.exists(base):
            os.remove(base)
    return {"ok": True, "output": output}


def _is_blank(pix):
    """True if the image is one flat colour (what Real-ESRGAN writes, without any
    error, when the GPU runs out of memory)."""
    px, rs, n = pix.get_pixels(), pix.get_rowstride(), pix.get_n_channels()
    w, h = pix.get_width(), pix.get_height()
    seen = set()
    for y in range(0, h, max(h // 60, 1)):
        for x in range(0, w, max(w // 60, 1)):
            o = y * rs + x * n
            seen.add(tuple(c // 8 for c in px[o:o + 3]))
            if len(seen) > 1:
                return False
    return True


def ai_upscale(src, dst, size):
    """Real-ESRGAN x4 (anime model), then resize to exactly `size`."""
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf
    big = os.path.join(HERE, ".render_x4.png")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # default tile size first; if the result is blank (GPU short of memory), once
    # more with small tiles, which need much less video memory
    for tile in ("0", "64"):
        proc = subprocess.run([REALESRGAN_EXE, "-i", src, "-o", big,
                               "-n", "realesrgan-x4plus-anime", "-s", "4", "-f", "png",
                               "-t", tile], capture_output=True, text=True,
                              cwd=REALESRGAN_DIR, creationflags=flags, errors="replace",
                              timeout=900)
        if proc.returncode != 0 or not os.path.exists(big):
            raise RuntimeError((proc.stderr or proc.stdout)[-2000:] or "no output produced")
        pix = GdkPixbuf.Pixbuf.new_from_file(big)
        if not _is_blank(pix):
            break
        os.remove(big)
    else:
        raise RuntimeError("Real-ESRGAN produced a blank image: the graphics card is probably "
                           "out of memory. Close other programs that use it (e.g. an image "
                           "generator) and try again, or choose the GIMP upscaler.")
    try:
        if (pix.get_width(), pix.get_height()) != tuple(size):
            pix = pix.scale_simple(size[0], size[1], GdkPixbuf.InterpType.HYPER)
        os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
        ext = os.path.splitext(dst)[1].lower()
        if ext in (".jpg", ".jpeg"):
            pix.savev(dst, "jpeg", ["quality"], ["95"])
        else:
            pix.savev(dst, "png", [], [])
    finally:
        os.remove(big)


# ------------------------------------------------------ inside GIMP only
def gimp_main(job_file):
    with open(job_file, encoding="utf-8") as f:
        job = json.load(f)
    try:
        if job["mode"] == "catalog":
            res = _gimp_catalog(job["xcf"], job.get("samples", []), job.get("places", []),
                                job.get("thumbs", []))
        else:
            res = _gimp_render(job["xcf"], job["actions"], job["output"], job.get("size"))
        res["ok"] = True
    except Exception:
        res = {"ok": False, "error": traceback.format_exc()}
    with open(job["result"], "w", encoding="utf-8") as f:
        json.dump(res, f)


def _load(xcf):
    from gi.repository import Gimp, Gio
    return Gimp.file_load(Gimp.RunMode.NONINTERACTIVE, Gio.File.new_for_path(xcf))


def _gimp_catalog(xcf, samples=(), places=(), thumbs=()):
    img = _load(xcf)

    def walk(items):
        out = []
        for it in items:
            ok, x, y = it.get_offsets()
            d = {"name": it.get_name(), "visible": bool(it.get_visible()), "x": x, "y": y,
                 "w": it.get_width(), "h": it.get_height(), "group": bool(it.is_group()),
                 "mask": it.get_mask() is not None}
            if it.is_text_layer():
                d["text"], d["markup"] = it.get_text(), it.get_markup()
                try:
                    r, g, b, _ = it.get_color().get_rgba()
                    d["color"] = "#%02x%02x%02x" % tuple(round(v * 255) for v in (r, g, b))
                except Exception:
                    pass
            if it.is_group():
                d["children"] = walk(it.get_children())
            out.append(d)
        return out
    data = {"xcf": xcf, "xcf_mtime": os.path.getmtime(xcf), "version": CATALOG_VERSION,
            "width": img.get_width(), "height": img.get_height(),
            "layers": walk(img.get_layers())}
    data["samples"] = _gimp_samples(img, xcf, samples)
    if places:
        data["regions"], data["bounds"] = _gimp_places(img, places)
    if thumbs:
        data["thumbs"] = _gimp_thumbs(img, xcf, thumbs)
    with open(catalog_path(xcf), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    img.delete()
    return {"catalog": catalog_path(xcf)}


def _gimp_samples(img, xcf, spec, height=64):
    """For each (text, colour layer): the colour layer as it looks in the template
    (its filters applied), cut to the text's letters, saved as a small PNG.
    Returns {text: file name in samples_dir(xcf)}."""
    from gi.repository import Gimp, Gio
    d = samples_dir(xcf)
    os.makedirs(d, exist_ok=True)
    for old in os.listdir(d):
        if old.lower().endswith(".png"):
            os.remove(os.path.join(d, old))
    out = {}
    for i, (text, colour) in enumerate(spec):
        t = img.get_layer_by_name(text)
        src = img.get_layer_by_name(colour) if colour else t
        if t is None or src is None:
            continue
        c = src.copy()
        img.insert_layer(c, None, 0)
        try:
            if c.get_mask() is not None:
                c.remove_mask(Gimp.MaskApplyMode.DISCARD)
            try:
                c.merge_filters()  # e.g. the Hue-Saturation filters of the colour layer
            except Exception:
                pass
            img.select_item(Gimp.ChannelOps.REPLACE, t)
            if Gimp.Selection.is_empty(img) or not Gimp.edit_copy([c]):
                continue
            new = Gimp.edit_paste_as_new_image()
            if new is None:
                continue
            if new.get_height() > height:
                new.scale(max(1, round(new.get_width() * height / new.get_height())), height)
            name = f"{i:02d}.png"
            Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, new,
                           Gio.File.new_for_path(os.path.join(d, name)), None)
            new.delete()
            out[text] = name
        finally:
            Gimp.Selection.none(img)
            img.remove_layer(c)
    return out


def _select_region(img, region, seed):
    """Select one block of a region layer (opaque shapes split by transparent gaps):
    the shape around the seed point, its edges as soft as in the layer."""
    from gi.repository import Gimp
    Gimp.context_push()
    try:
        Gimp.context_set_sample_merged(False)
        Gimp.context_set_sample_transparent(True)
        Gimp.context_set_sample_criterion(Gimp.SelectCriterion.ALPHA)
        Gimp.context_set_sample_threshold(0.5)
        Gimp.context_set_antialias(True)
        Gimp.context_set_feather(False)
        img.select_contiguous_color(Gimp.ChannelOps.REPLACE, region, seed[0], seed[1])
    finally:
        Gimp.context_pop()
    img.select_item(Gimp.ChannelOps.INTERSECT, region)


def _sel_bounds(img):
    from gi.repository import Gimp
    b = Gimp.Selection.bounds(img)
    return [b[2], b[3], b[4], b[5]] if b[1] else None


def _gimp_places(img, places):
    """Bounds of each block of the region layers ({layer: {side: [x1, y1, x2, y2]}}) and
    of what shows of each picture of the groups (its pixels cut by its mask, on the
    canvas): {picture: [x1, y1, x2, y2]}."""
    from gi.repository import Gimp
    regions, bounds = {}, {}
    try:
        for p in places:
            if p["regions"] not in regions:
                regions[p["regions"]] = {}
                for side, seed in p["seeds"].items():
                    reg = img.get_layer_by_name(p.get("layers", {}).get(side, p["regions"]))
                    if reg is None:
                        continue
                    _select_region(img, reg, seed)
                    b = _sel_bounds(img)
                    if b:
                        regions[p["regions"]][side] = b
            group = img.get_layer_by_name(p["group"])
            for it in (group.get_children() if group is not None else []):
                img.select_item(Gimp.ChannelOps.REPLACE, it)
                if it.get_mask() is not None:
                    img.select_item(Gimp.ChannelOps.INTERSECT, it.get_mask())
                b = _sel_bounds(img)
                if b:
                    bounds[it.get_name()] = b
    finally:
        Gimp.Selection.none(img)
    return regions, bounds


def _gimp_thumbs(img, xcf, entries, size=(160, 90)):
    """For each Hue control ([layer, ...]): a small picture of its layers together, as
    they look (filters applied, in Normal mode so they show on their own), cropped to
    what they hold and fitted in `size`. Returns {thumb_key(entry): file name in
    samples_dir(xcf)}."""
    from gi.repository import Gimp, Gio
    d = samples_dir(xcf)
    os.makedirs(d, exist_ok=True)
    out = {}
    for i, entry in enumerate(entries):
        srcs = [s for s in (img.get_layer_by_name(n) for n in entry) if s is not None]
        if not srcs:
            continue
        new = Gimp.Image.new(img.get_width(), img.get_height(), Gimp.ImageBaseType.RGB)
        try:
            for src in srcs:  # first of the entry on top
                c = Gimp.Layer.new_from_drawable(src, new)
                new.insert_layer(c, None, len(new.get_layers()))
                c.set_visible(True)
                c.set_mode(Gimp.LayerMode.NORMAL)
                c.set_opacity(100.0)
                try:
                    c.merge_filters()
                except Exception:
                    pass
                if c.get_mask() is not None:
                    c.remove_mask(Gimp.MaskApplyMode.APPLY)
            flat = new.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
            new.select_item(Gimp.ChannelOps.REPLACE, flat)
            b = _sel_bounds(new)
            Gimp.Selection.none(new)
            if b:
                new.crop(b[2] - b[0], b[3] - b[1], b[0], b[1])
            w, h = new.get_width(), new.get_height()
            k = min(size[0] / w, size[1] / h)
            new.scale(max(1, round(w * k)), max(1, round(h * k)))
            name = f"thumb_{i:02d}.png"
            Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, new,
                           Gio.File.new_for_path(os.path.join(d, name)), None)
            out[thumb_key(entry)] = name
        finally:
            new.delete()
    return out


def _place(img, layer, region, opts):
    """Move the picture to its block, then replace its mask with that block."""
    from gi.repository import Gimp
    if opts.get("mirror") is not None:  # flipped into the mirror-image block
        layer = layer.transform_flip_simple(Gimp.OrientationType.HORIZONTAL, False,
                                            float(opts["mirror"])) or layer
    if opts.get("rename"):
        layer.set_name(opts["rename"])
    dx, dy = opts.get("move", (0, 0))
    if dx or dy:
        ox, oy = layer.get_offsets()[1:]
        layer.set_offsets(ox + dx, oy + dy)
    _select_region(img, region, opts["seed"])
    try:
        if layer.get_mask() is not None:
            layer.remove_mask(Gimp.MaskApplyMode.DISCARD)
        layer.add_mask(layer.create_mask(Gimp.AddMaskType.SELECTION))
    finally:
        Gimp.Selection.none(img)


def _set_text_keep_style(layer, value):
    markup = layer.get_markup()
    if markup:
        nodes = [m for m in re.finditer(r">([^<]+)<", markup) if m.group(1).strip()]
        if len(nodes) == 1:
            m = nodes[0]
            layer.set_markup(markup[:m.start(1)] + html.escape(value, quote=False)
                             + markup[m.end(1):])
            return
    layer.set_text(value)


def _remask(img, text_layer, overlay):
    """Colour layer shows through the new letters; the text layer keeps only what is
    outside them (its drop shadow, if it has one)."""
    from gi.repository import Gimp
    img.select_item(Gimp.ChannelOps.REPLACE, text_layer)
    if overlay.get_mask() is not None:
        overlay.remove_mask(Gimp.MaskApplyMode.DISCARD)
    overlay.add_mask(overlay.create_mask(Gimp.AddMaskType.SELECTION))
    Gimp.Selection.invert(img)
    if text_layer.get_mask() is not None:
        text_layer.remove_mask(Gimp.MaskApplyMode.DISCARD)
    text_layer.add_mask(text_layer.create_mask(Gimp.AddMaskType.SELECTION))
    Gimp.Selection.none(img)


def _overlay(img, text_layer, overlay, opts):
    """Colour layer of a text: a copy of it if another text already uses it, letters
    remade from the text if needed, then its hue shift."""
    from gi.repository import Gimp
    layer = overlay
    if opts.get("copy"):
        layer = overlay.copy()
        img.insert_layer(layer, overlay.get_parent(), img.get_item_position(overlay))
        layer.set_visible(True)
    if opts.get("remask"):
        _remask(img, text_layer, layer)
    if opts.get("hue"):
        layer.hue_saturation(Gimp.HueRange.ALL, float(opts["hue"]), 0.0, 0.0, 0.0)


def wrap_options(text, max_lines):
    """The text on 1 line, then split into 2 (or 3) lines as evenly as possible."""
    words = text.split()
    opts = [[" ".join(words)]]
    for n in range(2, max_lines + 1):
        if len(words) < n:
            break
        best = None
        # try every way of cutting the words into n lines; keep the most even one
        def cuts(start, left):
            if left == 1:
                yield [words[start:]]
                return
            for i in range(start + 1, len(words) - left + 2):
                for rest in cuts(i, left - 1):
                    yield [words[start:i]] + rest
        for parts in cuts(0, n):
            lines = [" ".join(p) for p in parts]
            score = max(len(l) for l in lines)
            if best is None or score < best[0]:
                best = (score, lines)
        opts.append(best[1])
    return opts


def _markup_with(markup, text, size_value):
    body = html.escape(text, quote=False)
    if not markup:
        return f'<markup><span size="{size_value}">{body}</span></markup>'
    if re.search(r'size="\d+"', markup):
        markup = re.sub(r'size="\d+"', f'size="{size_value}"', markup, count=1)
    else:
        markup = markup.replace("<markup>", f'<markup><span size="{size_value}">', 1) \
                       .replace("</markup>", "</span></markup>", 1)
    nodes = [m for m in re.finditer(r">([^<]+)<", markup) if m.group(1).strip()]
    if nodes:
        m = nodes[0]
        return markup[:m.start(1)] + body + markup[m.end(1):]
    return markup.replace("</span>", body + "</span>", 1)


def _ink_bounds(img, layer):
    from gi.repository import Gimp
    img.select_item(Gimp.ChannelOps.REPLACE, layer)
    b = Gimp.Selection.bounds(img)
    Gimp.Selection.none(img)
    return (b[2], b[3], b[4], b[5]) if b[1] else None


def _fit_text(img, layer, text, opts):
    """Biggest size (of opts['sizes'], or opts['size']) whose text fits opts['area'],
    on 1-2 lines (3 at the smallest size), centred vertically in the area and,
    horizontally, centred or against its left edge (opts['align'] = 'left')."""
    from gi.repository import Gimp
    ax, ay, aw, ah = opts["area"]
    sizes = [opts["size"]] if opts.get("size") else list(opts["sizes"])
    markup = layer.get_markup()
    left = opts.get("align") == "left"
    layer.set_justification(Gimp.TextJustification.LEFT if left
                            else Gimp.TextJustification.CENTER)
    # measure in a big box in the middle of the canvas (nothing gets cut off there)
    bw, bh = img.get_width() - 40, img.get_height() - 40
    layer.resize(bw, bh)
    layer.set_offsets(20, 20)
    chosen = fallback = None
    for i, s in enumerate(sizes):
        last = i == len(sizes) - 1
        for lines in wrap_options(text, 3 if last else 2):
            layer.set_markup(_markup_with(markup, "\n".join(lines), round(s * opts["unit"])))
            ink = _ink_bounds(img, layer)
            if not ink:
                continue
            w, h = ink[2] - ink[0], ink[3] - ink[1]
            over = max(w - aw, 0) + max(h - ah, 0)
            if fallback is None or over < fallback[0]:
                fallback = (over, s, lines)
            if over == 0:
                chosen = (s, lines)
                break
        if chosen:
            break
    s, lines = chosen or fallback[1:]
    layer.set_markup(_markup_with(markup, "\n".join(lines), round(s * opts["unit"])))
    x1, y1, x2, y2 = _ink_bounds(img, layer)
    ox, oy = layer.get_offsets()[1:]
    layer.set_offsets(round(ox + ax - x1) if left else round(ox + ax + aw / 2 - (x1 + x2) / 2),
                      round(oy + ay + ah / 2 - (y1 + y2) / 2))


def _recolor(img, layer, color, opts):
    """Paint opts['rect'] of the layer in `color`, keeping its shapes (alpha).
    mode 'palette': only pixels that are already one of opts['palette']."""
    import gi
    gi.require_version("Gegl", "0.4")
    from gi.repository import Gimp, Gegl
    x, y, w, h = opts["rect"]
    Gimp.context_push()
    try:
        if opts.get("mode") == "palette":
            Gimp.context_set_sample_threshold(0.12)
            Gimp.context_set_sample_merged(False)
            Gimp.context_set_sample_transparent(False)
            Gimp.context_set_antialias(False)
            for i, c in enumerate(opts.get("palette", [])):
                img.select_color(Gimp.ChannelOps.REPLACE if i == 0 else Gimp.ChannelOps.ADD,
                                 layer, Gegl.Color.new(c))
            img.select_rectangle(Gimp.ChannelOps.INTERSECT, x, y, w, h)
        else:
            img.select_rectangle(Gimp.ChannelOps.REPLACE, x, y, w, h)
        if not Gimp.Selection.is_empty(img):
            locked = layer.get_lock_alpha()
            layer.set_lock_alpha(True)  # keep the shape, change only the colour
            Gimp.context_set_foreground(Gegl.Color.new(color))
            layer.edit_fill(Gimp.FillType.FOREGROUND)
            layer.set_lock_alpha(locked)
    finally:
        Gimp.Selection.none(img)
        Gimp.context_pop()


def _boost_pattern(img, layer, opacity, opts):
    """Make the stripes of `layer` reach `opacity` % inside opts['rects'] only: a copy
    of the layer, just above it and cut to those rectangles, adds what is missing on
    top of the layer's own opacity (opts['base'] %, as in the template)."""
    from gi.repository import Gimp
    base = opts["base"] / 100
    extra = 1 - (1 - opacity / 100) / (1 - base)
    if extra <= 0:
        return
    copy = layer.copy()
    img.insert_layer(copy, layer.get_parent(), img.get_item_position(layer))
    copy.set_opacity(extra * 100)
    try:
        for i, (x, y, w, h) in enumerate(opts["rects"]):
            img.select_rectangle(Gimp.ChannelOps.REPLACE if i == 0 else Gimp.ChannelOps.ADD,
                                 x, y, w, h)
        Gimp.Selection.invert(img)
        copy.edit_clear()
    finally:
        Gimp.Selection.none(img)


def _drop_shadow(layer, sh):
    """GIMP's Filters > Light and Shadow > Drop Shadow (gegl:dropshadow) on layer, merged in; sh: x, y, radius,
    grow_radius, color, opacity (a GIMP preset written as data, e.g. "Score shadow")."""
    from gi.repository import Gimp, Gegl
    f = Gimp.DrawableFilter.new(layer, "gegl:dropshadow", "Drop Shadow")
    c = f.get_config()
    c.set_property("x", float(sh.get("x", 0)))
    c.set_property("y", float(sh.get("y", 0)))
    c.set_property("radius", float(sh.get("radius", 0)))
    c.set_property("grow-radius", int(sh.get("grow_radius", 0)))
    c.set_property("opacity", float(sh.get("opacity", 0.9)))
    c.set_property("color", Gegl.Color.new(sh.get("color", "black")))
    # Clipping "Adjust": make room around the layer for the shadow first
    pad = int(abs(float(sh.get("x", 0))) + abs(float(sh.get("y", 0))) + float(sh.get("radius", 0))
              + int(sh.get("grow_radius", 0))) + 2
    layer.resize(layer.get_width() + 2 * pad, layer.get_height() + 2 * pad, pad, pad)
    f.update()
    layer.append_filter(f)
    layer.merge_filters()


def _insert_in_box(img, path, opts):
    """A picture file fitted inside the box of the layer opts["box"] (its whole size kept, centred, times
    opts["zoom"]), put just above it, with opts["shadow"] if given. For a logo the user adds."""
    from gi.repository import Gimp, Gio
    box = img.get_layer_by_name(opts["box"])
    if box is None or not os.path.isfile(path):
        return
    _, bx, by = box.get_offsets()
    bw, bh = box.get_width(), box.get_height()
    pic = Gimp.file_load_layer(Gimp.RunMode.NONINTERACTIVE, img, Gio.File.new_for_path(path))
    img.insert_layer(pic, box.get_parent(), img.get_item_position(box))
    pic.set_visible(True)
    w, h = pic.get_width(), pic.get_height()
    k = min(bw / w, bh / h) * float(opts.get("zoom", 1.0))
    nw, nh = max(1, round(w * k)), max(1, round(h * k))
    Gimp.context_push()
    Gimp.context_set_interpolation(Gimp.InterpolationType.NOHALO)
    pic.scale(nw, nh, False)
    Gimp.context_pop()
    ax, ay = opts.get("align", (0.5, 0.5))
    fx, fy = opts.get("anchor") or (None, None)   # this point of the picture on the box's align point
    fx, fy = ax if fx is None else fx, ay if fy is None else fy
    pic.set_offsets(round(bx + bw * ax - nw * fx), round(by + bh * ay - nh * fy))
    shadows = opts.get("shadow") or []
    for sh in (shadows if isinstance(shadows, list) else [shadows]):    # several: in order, like a GIMP filter stack
        _drop_shadow(pic, sh)


def _insert_picture(img, path, opts):
    """A picture file put under every layer, filling the see-through area around opts["seed"] (the hole the
    other layers leave, e.g. Anomaly's middle triangle): scaled to cover it (times opts["zoom"]), aligned by
    opts["align"] = (x, y) in 0..1 (0.5, 0.5 = centred), and masked to that area."""
    from gi.repository import Gimp, Gio
    if not os.path.isfile(path):
        return
    tmp = Gimp.Layer.new_from_visible(img, img, "__visible")
    img.insert_layer(tmp, None, 0)
    Gimp.context_push()
    try:
        Gimp.context_set_sample_merged(False)
        Gimp.context_set_sample_transparent(True)
        Gimp.context_set_sample_criterion(Gimp.SelectCriterion.ALPHA)
        Gimp.context_set_sample_threshold(0.5)
        Gimp.context_set_antialias(True)
        Gimp.context_set_feather(False)
        sx, sy = opts.get("seed", (img.get_width() // 2, img.get_height() // 2))
        img.select_contiguous_color(Gimp.ChannelOps.REPLACE, tmp, sx, sy)
    finally:
        Gimp.context_pop()
    b = _sel_bounds(img)
    img.remove_layer(tmp)
    if not b:
        Gimp.Selection.none(img)
        return
    Gimp.Selection.grow(img, 3)                      # under the soft edges of the frame, no seam
    hole = Gimp.Selection.save(img)
    Gimp.Selection.none(img)
    pic = Gimp.file_load_layer(Gimp.RunMode.NONINTERACTIVE, img, Gio.File.new_for_path(path))
    img.insert_layer(pic, None, len(img.get_layers()))
    if opts.get("flip"):
        pic = pic.transform_flip_simple(Gimp.OrientationType.HORIZONTAL, True, 0.0) or pic
    w, h = pic.get_width(), pic.get_height()
    bw, bh = b[2] - b[0], b[3] - b[1]
    k = float(opts["scale"]) if opts.get("scale") else \
        max(bw / w, bh / h) * float(opts.get("zoom", 1.0))     # (scale: placed by hand, Adjust)
    nw, nh = max(1, round(w * k)), max(1, round(h * k))
    Gimp.context_push()
    Gimp.context_set_interpolation(Gimp.InterpolationType.NOHALO)
    pic.scale(nw, nh, False)
    Gimp.context_pop()
    ax, ay = opts.get("align", (0.5, 0.5))
    if opts.get("pos"):
        pic.set_offsets(int(opts["pos"][0]), int(opts["pos"][1]))
    else:
        pic.set_offsets(round(b[0] + (bw - nw) * ax), round(b[1] + (bh - nh) * ay))
    if opts.get("rotate"):                                      # degrees counter-clockwise (GIMP: clockwise)
        import math
        pic = pic.transform_rotate(-math.radians(float(opts["rotate"])), True, 0.0, 0.0) or pic
    pic.resize_to_image_size()
    img.select_item(Gimp.ChannelOps.REPLACE, hole)
    pic.add_mask(pic.create_mask(Gimp.AddMaskType.SELECTION))
    Gimp.Selection.none(img)
    img.remove_channel(hole)


def _upload(img, group, path, opts, region=None):
    """An uploaded picture put at the top of `group` (see pilrender.Scene._a_upload): covering the block of the
    region layer around opts["seed"] and masked to it, or fitted in opts["box"]; zoom, align, flip, shadows."""
    from gi.repository import Gimp, Gio
    if not os.path.isfile(path):
        return
    hole = None
    if opts.get("region"):
        if region is None:
            return
        _select_region(img, region, opts["seed"])
        b = _sel_bounds(img)
        if not b:
            Gimp.Selection.none(img)
            return
        hole = Gimp.Selection.save(img)
        Gimp.Selection.none(img)
    else:
        x, y, w, h = opts["box"]
        b = [x, y, x + w, y + h]
        if opts.get("clip"):                                    # cut to the box
            img.select_rectangle(Gimp.ChannelOps.REPLACE, x, y, w, h)
            hole = Gimp.Selection.save(img)
            Gimp.Selection.none(img)
    pic = Gimp.file_load_layer(Gimp.RunMode.NONINTERACTIVE, img, Gio.File.new_for_path(path))
    img.insert_layer(pic, group if group.is_group() else group.get_parent(), 0)
    if opts.get("flip"):
        pic = pic.transform_flip_simple(Gimp.OrientationType.HORIZONTAL, True, 0.0) or pic
    w, h = pic.get_width(), pic.get_height()
    bw, bh = b[2] - b[0], b[3] - b[1]
    k = (max if hole is not None or opts.get("cover") else min)(bw / w, bh / h) * float(opts.get("zoom", 1.0))
    if opts.get("scale"):                                       # placed already (autoplace: by its face)
        k = float(opts["scale"])
    nw, nh = max(1, round(w * k)), max(1, round(h * k))
    Gimp.context_push()
    Gimp.context_set_interpolation(Gimp.InterpolationType.NOHALO)
    pic.scale(nw, nh, False)
    Gimp.context_pop()
    ax, ay = opts.get("align", (0.5, 0.5))
    if opts.get("pos"):
        pic.set_offsets(int(opts["pos"][0]), int(opts["pos"][1]))
    else:
        pic.set_offsets(round(b[0] + (bw - nw) * ax), round(b[1] + (bh - nh) * ay) + int(opts.get("dy", 0)))
    if opts.get("rotate"):                                      # degrees counter-clockwise (GIMP: clockwise)
        import math
        pic = pic.transform_rotate(-math.radians(float(opts["rotate"])), True, 0.0, 0.0) or pic
    shadows = opts.get("shadow") or []
    for sh in (shadows if isinstance(shadows, list) else [shadows]):
        _drop_shadow(pic, sh)
    if hole is not None:
        pic.resize_to_image_size()
        img.select_item(Gimp.ChannelOps.REPLACE, hole)
        pic.add_mask(pic.create_mask(Gimp.AddMaskType.SELECTION))
        Gimp.Selection.none(img)
        img.remove_channel(hole)


def _gimp_render(xcf, actions, output, size=None):
    from gi.repository import Gimp, Gio
    img = _load(xcf)
    # Look every layer up before changing anything: after a text change, looking a
    # layer up by name can give an object whose mask changes are not rendered.
    names = {a[1] for a in actions} | {a[2] for a in actions
                                       if a[0] in ("remask", "overlay", "place")} | {
        a[3]["region"] for a in actions if a[0] == "upload" and a[3].get("region")}
    layers = {n: img.get_layer_by_name(n) for n in names}
    for a in actions:
        layer = layers.get(a[1])
        if layer is None:
            continue
        if a[0] == "show":
            layer.set_visible(a[2])
        elif a[0] == "move":
            layer.set_offsets(a[2], a[3])
        elif a[0] == "text":
            _set_text_keep_style(layer, a[2])
        elif a[0] == "remask":
            overlay = layers.get(a[2])
            if overlay is not None:
                _remask(img, layer, overlay)
        elif a[0] == "overlay":
            overlay = layers.get(a[2])
            if overlay is not None:
                _overlay(img, layer, overlay, a[3])
        elif a[0] == "fit_text":
            _fit_text(img, layer, a[2], a[3])
        elif a[0] == "recolor":
            _recolor(img, layer, a[2], a[3])
        elif a[0] == "boost_pattern":
            _boost_pattern(img, layer, a[2], a[3])
        elif a[0] == "place":
            region = layers.get(a[2])
            if region is not None:
                _place(img, layer, region, a[3])
        elif a[0] == "upload":
            _upload(img, layer, a[2], a[3], layers.get(a[3].get("region")))
        elif a[0] == "hue":
            # same as GIMP's Hue-Saturation tool, Hue slider only (master range)
            layer.hue_saturation(Gimp.HueRange.ALL, float(a[2]), 0.0, 0.0, 0.0)
    for a in actions:                    # last: the hole they leave is known only once everything is set
        if a[0] == "insert_picture":
            (_insert_in_box if a[3].get("box") else _insert_picture)(img, a[2], a[3])
    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    flat = img.duplicate()
    flat.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
    if size and (size[0], size[1]) != (flat.get_width(), flat.get_height()):
        Gimp.context_push()
        Gimp.context_set_interpolation(Gimp.InterpolationType.NOHALO)
        flat.scale(size[0], size[1])
        Gimp.context_pop()
    Gimp.file_save(Gimp.RunMode.NONINTERACTIVE, flat, Gio.File.new_for_path(output), None)
    flat.delete()
    img.delete()
    return {"output": output}
