"""The Card page's slot columns: pick characters, bosses and gear as pictures from the library.

A template gets this page when a Template_Generator/modes/<MODE>/mode.json names it ("template"). Each of its
"columns" is a slot: a + (or the picture chosen) that opens a grid of the library's entries of that kind, then,
for kinds with a type, the type (the entry's own type pre-selected; a type chosen for an entry that had none is
remembered in the library). Under it: its gear (weapon, stigmata: pre-filled from the entry's defaults in the
library), its typed fields and toggles. Everything is written into the template's usual settings (the draft's
cfg) at the paths the mode.json gives, so Generate, the description and the output work as before.

Rows ("rows": [{label, columns}]) stack bands of columns; "card": fields for the whole card, under them.
Mixed into TemplatePage; drawn at the top of the form (it scrolls with it), above the sections it doesn't replace.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from Template_Generator.library.lib import GAMES, Library, safe

from . import cardstep as cs
from studio.i18n import _, N_, ngettext
from studio.look import DIM, FAINT, GOLD, GOLD_HEX, WHITE, YELLOW, YELLOW_INK

MODES = Path(__file__).resolve().parent.parent / "Template_Generator" / "modes"
NONE = "(none)"
_pool = ThreadPoolExecutor(max_workers=4)
_thumbs: dict = {}            # (game, rel) -> Image | False
_loading: set = set()
_lock = threading.Lock()
_specs: dict = {}             # stem -> (mtime, spec)
_libs: dict = {}              # game -> (mtime, Library)


# ------------------------------------------------------------------ data
spec_for_raw = cs.spec_for  # lives in cardstep (the render needs it without the page)
_shown_specs: dict = {}      # id(spec) -> (language, spec with its labels translated)

# the labels the Template_Generator/modes/*/mode.json files give their columns and fields (translated where drawn)
MODE_LABELS = (
    N_("ATK"),
    N_("Across"),
    N_("Across (boss)"),
    N_("Astral Op"),
    N_("Boss"),
    N_("Bosses"),
    N_("Characters"),
    N_("Characters shown"),
    N_("Curve"),
    N_("Difficulty"),
    N_("Down"),
    N_("Down (boss)"),
    N_("Fight 1 (top row)"),
    N_("Fight 2 (middle row)"),
    N_("Fight 3 (bottom row)"),
    N_("Flip"),
    N_("Flip (boss)"),
    N_("Game mode"),
    N_("King"),
    N_("Left"),
    N_("Logo"),
    N_("Looks"),
    N_("Middle"),
    N_("Name"),
    N_("Rank"),
    N_("Right"),
    N_("Score"),
    N_("Score colour"),
    N_("Shadow"),
    N_("Size"),
    N_("Sync"),
    N_("Template logo"),
    N_("Title"),
    N_("Up / Down"),
    N_("Weather"),
    N_("Zoom"),
    N_("Zoom (boss)"),
)


def _translated(o):
    if isinstance(o, dict):
        return {k: (_(v) if k == "label" and isinstance(v, str) and v else _translated(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [_translated(v) for v in o]
    return o


def spec_for(stem: str):
    """cardstep.spec_for with the labels of the mode.json translated into the interface language (display only)."""
    raw = spec_for_raw(stem)
    if raw is None or cs.is_json(stem):
        return raw
    from studio import i18n
    got = _shown_specs.get(id(raw))
    if not got or got[0] != i18n.current() or got[2] is not raw:
        got = _shown_specs[id(raw)] = (i18n.current(), _translated(raw), raw)
    return got[1]


def library(game: str) -> Library | None:
    f = GAMES / game / "library.json"
    try:
        mt = f.stat().st_mtime
    except OSError:
        return None
    got = _libs.get(game)
    if not got or got[0] != mt:
        try:
            got = _libs[game] = (mt, Library.load(game))
        except (OSError, ValueError):
            return got[1] if got else None
    return got[1]


def get(cfg: dict, path: str):
    line = None
    if "#" in path:
        path, line = path.split("#")
    d = cfg
    for part in path.split("."):
        if not isinstance(d, dict):
            return ""
        d = d.get(part, "")
    if line is not None:
        lines = (str(d or "") + "\n").split("\n")
        i = int(line)
        return lines[0] if i == 0 else "\n".join(lines[1:]).strip("\n")
    return d


def put(cfg: dict, path: str, value):
    line = None
    if "#" in path:
        path, line = path.split("#")
    parts = path.split(".")
    d = cfg
    for part in parts[:-1]:
        d = d.setdefault(part, {})
    if line is not None:
        lines = (str(d.get(parts[-1], "")) + "\n").split("\n")
        first, rest = lines[0], "\n".join(lines[1:]).strip("\n")
        first, rest = (value, rest) if line == "0" else (first, value)
        value = first + ("\n" + rest if rest else "")
    d[parts[-1]] = value
    if parts[-1] == "text" and "show" in d:              # a text layer of the form: shown when it says something
        d["show"] = bool(str(value).strip())


def group_of(path: str) -> str:
    """The template's layer group a 'set' path chooses in: slots.L.valk -> valk, boss.image -> boss."""
    parts = path.split(".")
    return parts[0] if parts[-1] == "image" else parts[-1]


# ------------------------------------------------------------------ where a column's choice lives
# A column (or a gear tile) says where its picture goes, one of:
#   "set": "slots.L.valk"                  a path in the settings (Superstring card's own form)
#   "field": "valk", "slot": "TL"          a field of the template's form (profiles.py): pick / variant / place
#                                           (the picture goes to that side) / toggles (several pictures: "multi")
def clean_picture(im: Image.Image, white_to_alpha: bool = False) -> Image.Image:
    """A picture as it goes into the library: RGBA, a plain white background made see-through (only when it has
    no transparency of its own and its corners are white; like GIMP's Color to Alpha, so soft glows keep
    their colour), and the empty margins cut off."""
    import numpy as np
    im = im.convert("RGBA")
    a = np.asarray(im).astype(np.float32)
    if white_to_alpha and a[..., 3].min() == 255:
        h, w = a.shape[:2]
        corners = a[[0, 0, h - 1, h - 1], [0, w - 1, 0, w - 1], :3]
        if corners.min() >= 235:
            rgb = a[..., :3]
            alpha = ((255 - rgb) / 255).max(axis=2)                  # 0 where white
            safe_a = np.maximum(alpha, 1e-6)[..., None]
            rgb = 255 - (255 - rgb) / safe_a
            a = np.dstack([np.clip(rgb, 0, 255), alpha * 255])
            im = Image.fromarray(a.round().astype(np.uint8), "RGBA")
    box = im.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
    return im.crop(box) if box else im


def _insert(d, ref, create=False):
    """cfg["_insert"][key]: a library picture put into the card by the render (see insert_actions)."""
    ins = d.cfg.setdefault("_insert", {}) if create else (d.cfg.get("_insert") or {})
    return ins.setdefault(ref["insert"]["key"], {}) if create else (ins.get(ref["insert"]["key"]) or {})


def _upload(d, col, create=False) -> dict:
    """cfg["_upload"][column id]: a character uploaded in this column (see cardstep.upload_actions)."""
    if not col.get("upload"):
        return {}
    ups = d.cfg.setdefault("_upload", {}) if create else (d.cfg.get("_upload") or {})
    if create:
        return ups.setdefault(col["id"], {})
    up = ups.get(col["id"]) or {}
    if up.get("pic") and not (GAMES / (up.get("game") or "") / "pictures" / up["pic"]).exists():
        return {}                                        # its picture was deleted: as if nothing was uploaded
    return up


def _field(d, ref):
    return d.model.fields.get(ref["field"], {}) if d.model is not None and ref.get("field") else {}


PIC_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")

# words of downloaded file names that are not the character's name
_FILE_NOISE = {"render", "renders", "hoyo", "transparent", "transparents", "upscayl", "upscaled", "standard",
               "copy", "copie", "de", "final", "png", "jpg", "hd", "4k", "2x", "4x", "art", "official", "splash"}


def _guess_name(stem: str) -> str:
    """A name from a file name: 'Silverwolf_Render11_Hoyo-transparents (1)' -> 'Silverwolf'."""
    words = [w for w in re.split(r"[\s_\-()\[\].,]+", str(stem or "")) if w]
    keep = [w for w in words if not re.search(r"\d", w) and w.lower() not in _FILE_NOISE]
    keep = keep[:4]
    return " ".join(w if w != w.lower() else w[:1].upper() + w[1:] for w in keep)


def _owner_matches(items: list, stem: str, guess: str) -> list:
    """Library entries this picture is likely of (its file name holds their name / short / id), best first."""
    fold = lambda t: re.sub(r"[^a-z]", "", str(t or "").lower())
    hay = fold(stem) + " " + fold(guess)
    out = []
    for it in items:
        keys = {fold(it.get(k)) for k in ("name", "short", "id")} - {""}
        hit = max((len(k) for k in keys if len(k) >= 3 and (k in hay or (guess and k == fold(guess)))), default=0)
        if hit or (guess and cs.same_boss(guess, it.get("name", ""))):
            out.append((-hit, it.get("name", ""), it))
    return [it for *_x, it in sorted(out, key=lambda x: (x[0], x[1]))]


def _piece_mark(stem: str, order) -> re.Match | None:
    """Where a piece of a set is named in a file name: "(T)", or "_T" / "-T" / " T" on its own (the last one)."""
    ls = "|".join(map(re.escape, order))
    found = list(re.finditer(rf"\(\s*({ls})\s*\)|(?<=[_\-\s])({ls})(?=[_\-\s.]|$)", stem))
    return found[-1] if found else None


def _set_name(stem: str, m: re.Match) -> str:
    """The set's name: the file name without its piece mark and "(Icon)", "_" as spaces."""
    s = stem[:m.start()] + stem[m.end():]
    s = re.sub(r"\(\s*icon\s*\)", "", s, flags=re.I).replace("_", " ")
    return re.sub(r"\s+", " ", s).strip(" -_()")


def gear_set(files: list, pieces: dict) -> tuple:
    """A set made of pieces (stigmata: T, M, B), from one of its files (the others found next to it, same name with
    the other mark) or from all of them: (picture, set name, "") or (None, "", what is wrong). The pieces are
    fitted in pieces["size"] each, side by side in pieces["order"], pieces["gap"] apart."""
    order = pieces.get("order", ["T", "M", "B"])
    found, name = {}, ""
    for f in files:
        p = Path(f)
        m = _piece_mark(p.stem, order)
        if m is None:
            continue
        name = name or _set_name(p.stem, m)
        found[m.group(1) or m.group(2)] = p
        if len(files) == 1:                                 # the others: next to it, with the other marks
            for o in order:
                mark = f"({o})" if m.group(1) else o
                stem = p.stem[:m.start()] + mark + p.stem[m.end():]
                got = next((q for q in [p.with_name(stem + p.suffix)] + [p.with_name(stem + e) for e in PIC_EXTS]
                            if q.is_file()), None)
                if got:
                    found[o] = got
    if not found:
        return None, "", "no piece mark"
    missing = [o for o in order if o not in found]
    if missing:
        return None, name, _("{name}: no {missing} piece found next to it.").format(name=name, missing=" / ".join(missing))
    w, h = pieces.get("size", [128, 112])
    gap = pieces.get("gap", 4)
    out = Image.new("RGBA", (len(order) * w + (len(order) - 1) * gap, h), (0, 0, 0, 0))
    for i, o in enumerate(order):
        try:
            im = Image.open(found[o]).convert("RGBA")
        except (OSError, ValueError):
            return None, name, _("{name}: not a picture.").format(name=found[o].name)
        k = min(w / im.width, h / im.height)                # fitted in its cell, shape kept
        if k != 1:
            im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
        out.alpha_composite(im, (i * (w + gap) + (w - im.width) // 2, (h - im.height) // 2))
    return out, name, ""


def _tile_aspect(u) -> float:
    """w / h of an upload column's tile (its "size", or its "box"); 0 if unknown."""
    tile = u.get("size") or (u.get("box") or [0, 0, 0, 0])[2:]
    return tile[0] / tile[1] if tile and tile[1] else 0


def _framing(u) -> dict:
    """{size, up}: how the template's own pictures frame a face (mode.json upload "face")."""
    f = u.get("face")
    return {k: f[k] for k in ("size", "up") if k in f} if isinstance(f, dict) else {}


def _default_area(size, aspect) -> list:
    """The area offered before the user draws one: as big as fits, centred across, at the top."""
    W, H = size
    w = min(W, H * aspect)
    h = w / aspect
    return [(W - w) / 2, 0, (W + w) / 2, h]


class SlotForm:
    sf_pick: dict | None = None
    sf_note: str = ""                    # said once the pick is done (the face search of a "face" slot)
    sf_all: bool = False                 # picker: also show what is not in this template
    sf_classic: set = set()

    def sf_active(self, d) -> dict | None:
        if d is None or d.stem in self.sf_classic:
            return None
        spec = spec_for(d.stem)
        return spec if spec and library(spec.get("game", "")) else None

    @staticmethod
    def sf_columns(spec) -> list:
        return [c for r in spec.get("rows", [{"columns": spec.get("columns", [])}]) for c in r["columns"]]

    @staticmethod
    def sf_visible(d, spec, item) -> bool:
        """False for a column / field whose layer a "when" of the template hides (json templates: e.g. the teams a
        lower difficulty doesn't have). Its values stay in the config, just not shown nor required."""
        when = item.get("show_when")
        if not when:
            return True
        from Template_Generator import jsontemplate
        return jsontemplate.visible(spec["template"], d.cfg, when)

    # -- pictures (loaded in the background, then the page repaints)
    def sf_thumb(self, lib: Library, rel: str, px: int, crop=None):
        key = (lib.game, rel, tuple(crop)) if crop else (lib.game, rel)     # (crop: an area kept, 0..1)
        base = _thumbs.get(key)
        if base is None:
            with _lock:
                if key not in _loading:
                    _loading.add(key)
                    _pool.submit(self._sf_load, lib, key)
            return None
        if isinstance(base, float):                     # could not be read: tried again after a few seconds
            if time.time() - base < 3:
                return False
            _thumbs.pop(key, None)
            return self.sf_thumb(lib, rel, px, crop)
        sk = (key, px)
        im = _thumbs.get(sk)
        if im is None:
            s = min(px / base.width, px / base.height)
            im = _thumbs[sk] = base.resize((max(1, round(base.width * s)), max(1, round(base.height * s))),
                                           Image.LANCZOS)
        return im

    def _sf_load(self, lib, key):
        try:
            if len(key) > 2:                            # the area kept of it, from a bigger copy (sharper)
                from Template_Generator import facecrop
                im = lib.thumb(key[1], 1024)
                if im is not None:
                    im = facecrop.cut(im, [v * im.size[i % 2] for i, v in enumerate(key[2])])
                    im.thumbnail((256, 256), Image.LANCZOS)
            else:
                im = lib.thumb(key[1], 256)
        except Exception:
            im = None
        finally:
            with _lock:
                _loading.discard(key)
        _thumbs[key] = im if im is not None else time.time()
        self.calls.put(self.redraw_later)

    def _sf_pic(self, p, lib, rel, box, crop=None):
        x0, y0, x1, y1 = box
        b0, b1 = self.tg_band
        if self.tg_dry or y1 <= b0 or y0 >= b1:
            return
        im = self.sf_thumb(lib, rel, p.K(min(x1 - x0, y1 - y0)), crop)
        if im:
            px, py = p.K((x0 + x1) / 2) - im.width // 2, p.K((y0 + y1) / 2) - im.height // 2
            top, bottom = max(0, p.K(b0) - py), min(im.height, p.K(b1) - py)   # only the part inside the band
            if bottom - top < 2:
                return
            if top or bottom < im.height:
                im = im.crop((0, top, im.width, bottom))
            p.composite(im, px, py + top)

    def _sf_icon(self, p, x, y, code, size, fill):
        if self._vis(y - size, y + size):
            p.icon(x, y, code, size, fill)

    # -- layers <-> library pictures
    def sf_names(self, d) -> dict:
        """{file-safe layer name: layer name} of the template (GIMP keeps layer names unique)."""
        key = (d.stem, id(d.cat))
        got = getattr(self, "_sf_names", None)
        if not got or got[0] != key:
            got = self._sf_names = (key, {safe(n): n for n in d.cat.by_name})
        return got[1]

    def sf_options(self, d, ref) -> set:
        """The layers this column can show."""
        f = _field(d, ref)
        if not f:
            return set(d.cat.names(group_of(ref["set"])))
        if f.get("kind") == "variant":
            return {l for (o, s), ls in f.get("family", {}).items() if s == ref.get("slot", "") for l in ls}
        return set(f.get("options") or [])

    def sf_layers(self, d, ref) -> list:
        """The layers chosen now (an uploaded character: its picture)."""
        if _upload(d, ref).get("pic"):
            return [_upload(d, ref)["pic"]]
        if ref.get("insert"):
            pic = _insert(d, ref).get("pic")
            return [pic] if pic else []
        f = _field(d, ref)
        kind = f.get("kind")
        if not f:
            v = get(d.cfg, ref["set"])
            return [v] if v and v != NONE else []
        cur = d.cfg.get(ref["field"])
        slot = ref.get("slot", "")
        if kind == "place":
            return [l for l, side in (cur or {}).items() if side == slot]
        if kind == "toggles":
            return list(cur or [])
        v = (cur or {}).get(slot) if isinstance(cur, dict) else cur
        if not v or v == NONE:
            return []
        if kind == "variant":
            return list(f.get("family", {}).get((v, slot), []))
        return [v]

    def sf_put(self, d, ref, layer, remove=False):
        if ref.get("insert"):
            slot = _insert(d, ref, create=True)
            if layer:
                slot.update(pic=layer, game=self.sf_active(d)["game"], seed=ref["insert"].get("seed"))
                slot.pop("cleared", None)
                for k, v in ref["insert"].get("defaults", {}).items():
                    slot.setdefault(k, v)
            else:
                slot.pop("pic", None)
                slot["cleared"] = True                          # removed on purpose: not pre-filled again
            return
        if ref.get("upload"):                                   # a layer (or nothing) instead of an upload
            (d.cfg.get("_upload") or {}).pop(ref["id"], None)
            if ref["upload"].get("mark"):
                put(d.cfg, ref["upload"]["mark"], False)
        f = _field(d, ref)
        kind = f.get("kind")
        slot = ref.get("slot", "")
        if not f:
            return put(d.cfg, ref["set"], layer or NONE)
        cur = d.cfg.setdefault(ref["field"], {} if kind != "toggles" else [])
        if kind == "place":
            for l, side in list(cur.items()):
                if side == slot:
                    cur[l] = NONE
            if layer:
                cur[layer] = slot
        elif kind == "toggles":
            if remove:
                if layer in cur:
                    cur.remove(layer)
            elif layer and layer not in cur:
                cur.append(layer)
        elif kind == "variant":
            opt = next((o for (o, s), ls in f.get("family", {}).items() if s == slot and layer in ls), None)
            cur[slot] = opt or NONE
        else:
            cur[slot] = layer or NONE

    def sf_put_upload(self, d, col, rel, game):
        """The column shows an uploaded picture: the template's own layer for it is taken off."""
        self.sf_put(d, col, None)
        if _field(d, col).get("kind") == "toggles":            # several pictures (Thumbnail): the upload replaces them
            d.cfg[col["field"]] = []
        up = _upload(d, col, create=True)
        up.clear()
        up.update(col["upload"].get("defaults", {}))
        up.update(pic=rel, game=game)
        if col["upload"].get("mark"):                          # the template knows a picture is there (weapon sync)
            put(d.cfg, col["upload"]["mark"], True)
        if col["upload"].get("area_only") and col["upload"].get("face") is not None:
            self._sf_face_area(d, col)

    def _sf_face_area(self, d, col):
        """A slot that shows its picture cut around the face (template.json "face"): the area is found and kept in
        the card's settings (_upload.<slot>.crop); the picture file itself is never changed."""
        from Template_Generator import jsontemplate
        up = _upload(d, col)
        up.pop("crop", None)
        aspect = _tile_aspect(col["upload"])
        if not aspect:
            return
        self.message = _("Finding the face…")
        try:
            self.redraw()
            self.update_idletasks()
        except Exception:
            pass
        try:
            area = jsontemplate.face_area(up.get("game") or "", up["pic"], aspect, _framing(col["upload"]))
        except Exception:
            area = None
        self.message = ""
        if area:
            up["crop"] = area
            self.sf_note = _("{name}: cut around the face (Re-crop to change it).").format(name=Path(up['pic']).stem)

    def _sf_show_note(self):
        """After a pick: what the face search found, as the page's message (tg_changed clears the message)."""
        note, self.sf_note = self.sf_note, ""
        if note:
            self.message = note

    def sf_delete_entry(self, d, spec, it):
        """Any entry of the picker: its pictures of this template's style go to the Recycle Bin (columns showing
        one are emptied); the entry itself goes too once it has no picture left."""
        lib = library(spec["game"])
        it = next((i for i in lib.items if i.get("id") == it.get("id") and i.get("kind") == it.get("kind")), it)
        style = spec.get("style", "")
        rels = list(it.get("pictures", {}).get(style, [])) or \
            [r for ps in it.get("pictures", {}).values() for r in ps]            # none of this style: all of them
        for col in (x for c in self.sf_columns(spec) for x in [c] + c.get("gear", [])):
            if _upload(d, col).get("pic") in rels:
                self.sf_put(d, col, None)
        failed = 0
        for rel in rels:
            st = next((k for k, ps in it.get("pictures", {}).items() if rel in ps), None)
            if st is None or not lib.recycle_picture(it, st, rel):
                failed += 1
        gone = not any(it.get("pictures", {}).values())
        if gone and it in lib.items:
            lib.recycle_item(it)
        try:
            lib.save()
        except OSError as e:
            self.message = _("⚠ library.json could not be saved: {error}").format(error=e)
            return self.redraw_later()
        name = it.get("short") or it.get("name", "")
        self.tg_changed(d)
        if failed:
            self.message = ngettext("⚠ {n} picture of {name} could not be moved to the Recycle Bin.",
                                    "⚠ {n} pictures of {name} could not be moved to the Recycle Bin.",
                                    failed).format(n=failed, name=name)
        elif gone:
            self.message = ngettext("{name}: {n} picture moved to the Recycle Bin, entry removed from the library.",
                                    "{name}: {n} pictures moved to the Recycle Bin, entry removed from the library.",
                                    len(rels)).format(name=name, n=len(rels))
        else:
            self.message = ngettext("{name}: {n} picture moved to the Recycle Bin (its other styles stay).",
                                    "{name}: {n} pictures moved to the Recycle Bin (its other styles stay).",
                                    len(rels)).format(name=name, n=len(rels))

    def sf_delete_upload(self, d, spec, col):
        """The column's uploaded picture goes to the Recycle Bin and leaves the Library; the column is emptied."""
        up = _upload(d, col)
        rel, game = up.get("pic"), up.get("game") or spec["game"]
        lib = library(game)
        it = next(((i, st) for i in lib.items for st, ps in i.get("pictures", {}).items() if rel in ps), None)
        if it is None or not lib.recycle_picture(*it, rel):
            self.message = _("⚠ The picture could not be moved to the Recycle Bin.")
            return self.redraw_later()
        if not any(it[0].get("pictures", {}).values()):       # an entry left without pictures goes too
            lib.recycle_item(it[0])
        try:
            lib.save()
        except OSError as e:
            self.message = _("⚠ library.json could not be saved: {error}").format(error=e)
        self.sf_put(d, col, None)
        self.tg_changed(d)
        self.message = _("{name}: moved to the Recycle Bin.").format(name=Path(rel).name)
        self.redraw_later()

    def sf_upload_pics(self, d, spec, col, it) -> list[str]:
        """The pictures of entry it that can be uploaded in this column, newest first (the first is the default)."""
        if not col.get("upload") or it is None:
            return []
        pics = list(it.get("pictures", {}).get(spec.get("style", ""), []))
        if spec.get("any_style") or col["upload"].get("auto") is not None:
            # a template.json slot / placed by its face: any picture, a layer's too, of another style too
            # (added as "default"…), its own style first
            pics += [r for ps in it.get("pictures", {}).values() for r in ps if r not in pics]
            return pics
        if pics and Path(pics[0]).stem in self.sf_names(d):   # its newest is one of the template's layers
            return []
        return [r for r in pics if Path(r).stem not in self.sf_names(d)]

    def sf_upload_pic(self, d, spec, col, it) -> str | None:
        """The picture of entry it to upload in this column: its newest of the style, when that is not a layer."""
        pics = self.sf_upload_pics(d, spec, col, it)
        return pics[0] if pics else None

    def sf_pictures(self, d, spec, ref, it) -> list[tuple[str, str]]:
        """Every picture of entry it the column can show: ("up", picture) to upload, or (layer, picture)."""
        if it is None:
            return []
        ups = self.sf_upload_pics(d, spec, ref, it)
        return [("up", r) for r in ups] if ups else list(self.sf_candidates(d, spec, ref, it))

    def sf_candidates(self, d, spec, ref, it) -> list:
        """(layer, picture) of entry it that this column can show, best first."""
        if ref.get("insert"):                                 # any picture of it; its own style first
            pics = it.get("pictures", {})
            style = spec.get("style", "")
            return [(r, r) for r in pics.get(style, []) + [r for st, ps in pics.items() if st != style for r in ps]]
        names, opts = self.sf_names(d), self.sf_options(d, ref)
        out = []
        for rel in it.get("pictures", {}).get(spec.get("style", ""), []):
            layer = names.get(Path(rel).stem)
            if layer and layer in opts:
                out.append((layer, rel))
        side = ref.get("slot", "")
        if _field(d, ref).get("kind") == "place" and side:          # a picture made for that side first
            out.sort(key=lambda lr: not lr[0].endswith("_" + side))
        return out

    def sf_entry(self, d, lib, spec, kind, ref):
        """[(entry, picture, layer)] chosen in this column."""
        if ref.get("insert"):
            pic = _insert(d, ref).get("pic")
            if not pic:
                return []
            it = next((i for i in lib.of_kind(kind) for ps in i.get("pictures", {}).values() if pic in ps), None)
            return [(it, pic if (lib.path(pic)).exists() else None, pic)]
        pic = _upload(d, ref).get("pic")
        if pic:
            it = next((i for i in lib.of_kind(kind) for ps in i.get("pictures", {}).values() if pic in ps), None)
            return [(it, pic if lib.path(pic).exists() else None, pic)]
        idx = {}
        for it in lib.of_kind(kind):
            for rel in it.get("pictures", {}).get(spec.get("style", ""), []):
                idx.setdefault(Path(rel).stem, (it, rel))
        out = []
        for layer in self.sf_layers(d, ref):
            it, rel = idx.get(safe(layer), (None, None))
            if not any(o[0] is it and it is not None for o in out):
                out.append((it, rel, layer))
        return out

    # -- choosing
    def sf_open(self, d, spec, col, gear=None):
        lib = library(spec["game"])
        kind = (gear or col)["kind"]
        one = lib.one(kind).lower()
        vowel = one[:1] in "aeiou"
        if gear:
            title = f"{col['label']}: {one}"
        elif col.get("multi"):
            title = (_("{label}: add an {thing}") if vowel else _("{label}: add a {thing}")).format(
                label=col['label'], thing=one)
        else:
            title = (_("{label}: choose an {thing}") if vowel else _("{label}: choose a {thing}")).format(
                label=col['label'], thing=one)
        self.sf_pick = {"stem": d.stem, "col": col, "gear": gear, "kind": kind, "step": "item", "item": None,
                        "scroll": 0, "title": title, "q": "", "focus": True}
        self.slide(1)
        self.redraw_later()

    def sf_close(self):
        if self.sf_pick is not None:
            self.sf_pick = None
            self.slide(-1)
            self.redraw_later()

    def _sf_done(self, d):
        self.sf_pick = None
        self.tg_changed(d)
        self.slide(-1)

    def sf_choose(self, d, spec, it, pick=None):
        """Entry it chosen. With several pictures of it (outfits, crops), the next step shows them: pick = the
        one clicked there, ("up", picture) or (layer, picture); "first" = its default one without asking."""
        pk = self.sf_pick
        lib = library(spec["game"])
        col, gear = pk["col"], pk["gear"]
        ref = gear or col
        if it is None:
            for layer in (self.sf_layers(d, ref) if not col.get("multi") else []):
                self.sf_put(d, ref, None)
            if not self.sf_layers(d, ref):
                self.sf_put(d, ref, None)
            return self._sf_done(d)
        pics = self.sf_pictures(d, spec, ref, it)
        if pick is None and len(pics) > 1:
            pk.update(step="pic", item=it, scroll=0)
            self.slide(1)
            return self.redraw_later()
        if pick in (None, "first"):
            pick = pics[0] if pics else None
        if pick is None:
            self.message = _("⚠ {name}: no picture of it in this template.").format(name=it['name'])
            return self.redraw_later()
        up = pick[1] if pick[0] == "up" else None
        layer = None
        if up:                                                   # a new picture: put in by the render
            self.sf_put_upload(d, ref, up, spec["game"])
        else:
            layer = pick[0]
            self.sf_put(d, ref, layer)
        if not gear:
            if col.get("value"):
                self._sf_set_value(d, col["value"], it["name"])
            if col.get("name"):
                text = it.get("short") if col.get("name_from") == "short" else (
                    it.get("short") or it.get("name", "")) if col.get("name_from") == "shown" else (
                    it["name"] if it.get("name") and it["name"] != it.get("short") else "")
                if text:
                    put(d.cfg, col["name"], text)
            for g in (col.get("gear", []) if layer else []):
                if g["kind"] in lib.kinds.get(it["kind"], {}).get("defaults", []):
                    self._sf_gear_default(d, lib, spec, it, g, layer)
            if col.get("type") and lib.kinds.get(it["kind"], {}).get("typed") and lib.types:
                pk.update(step="type", item=it)
                return self.redraw_later()
        if up and (ref.get("upload") or {}).get("auto") is not None and self.sf_face(d, spec, ref, only_unknown=True):
            return
        u = ref.get("upload") or {}
        if up and u.get("area_only") and u.get("face") is not None and not _upload(d, ref).get("crop"):
            self.sf_pick = None                                  # no face found: the user draws the area, as Memorial
            self.tg_changed(d)
            self.sf_recrop(d, spec, col, gear)
            self.message = _("No face found: draw the area to keep on the picture, or click the face.")
            return
        self._sf_done(d)
        self._sf_show_note()

    # -- a description value tied to the column ({king}): set by the pick, and the pick pre-filled from it
    def _sf_value(self, d, key) -> str:
        if d.values.get(key):
            return d.values[key]
        try:
            game = d.profile["description"]["game"]
            got = cs.generator().yd.load().get("Values", {}).get(game, {}).get(key, "")
            if not got:                             # never typed: the game's suggestion (gamedata.json)
                from . import gamedata
                got = gamedata.suggest(game).get(key, "")
            return got
        except Exception:
            return ""

    def _sf_set_value(self, d, key, text):
        if not text or text == self._sf_value(d, key):
            return
        d.values[key] = text
        try:
            cs.generator().yd.set_value(d.profile["description"]["game"], key, text)
        except Exception:
            pass

    def sf_prefill(self, d, spec, lib, col):
        """Nothing chosen yet: the entry named like the value ({king} from the recordings or last time)."""
        if not col.get("value") or self.sf_layers(d, col) or (col.get("insert") and _insert(d, col).get("cleared")):
            return
        name = self._sf_value(d, col["value"])
        it = next((i for i in lib.of_kind(col["kind"]) if name and cs.same_boss(name, i["name"])), None)
        cands = self.sf_candidates(d, spec, col, it) if it else []
        if cands:
            self.sf_put(d, col, cands[0][0])

    # -- a new picture straight from the page (a new King every round)
    def sf_new(self, d, spec, how):
        from tkinter import filedialog
        from PIL import ImageGrab
        pk = self.sf_pick
        lib = library(spec["game"])
        col = pk["gear"] or pk["col"]                          # (a gear can take uploads too)
        name = self._sf_value(d, col["value"]) if col.get("value") else ""
        pieces = (col.get("upload") or {}).get("pieces")
        if how == "file":
            one = lib.one(pk["kind"]).lower()
            f = filedialog.askopenfilename(parent=self, title=(_("Picture of the {thing} (one of its {pieces} pieces)").format(
                                               thing=one, pieces=" / ".join(pieces.get("order", []))) if pieces
                                                  else _("Picture of the {thing}").format(thing=one)),
                                           filetypes=[(_("Pictures"), "*.png *.jpg *.jpeg *.webp *.bmp")])
            if not f:
                return
            if pieces and self._sf_new_set(d, spec, [f], pieces):
                return
            try:
                im = Image.open(f)
                im.load()
            except (OSError, ValueError):
                self.message = _("⚠ {name}: not a picture.").format(name=Path(f).name)
                return self.redraw_later()
            name = name or Path(f).stem
        else:
            try:
                im = ImageGrab.grabclipboard()
            except Exception:
                im = None
            if isinstance(im, list):
                if pieces and self._sf_new_set(d, spec, [x for x in im if Path(x).suffix.lower() in PIC_EXTS],
                                               pieces):
                    return
                f = next((x for x in im if Path(x).suffix.lower() in PIC_EXTS), None)
                im = Image.open(f) if f else None
                name = name or (Path(f).stem if f else "")
            if im is None:
                self.message = _("⚠ No picture in the clipboard (copy one: right-click → Copy image).")
                return self.redraw_later()
        self._sf_ask_owner(d, spec, clean_picture(im), name, "", face=True)

    # -- a new picture: whose is it? (an entry of the Library, or a new one under the name typed)
    def _sf_ask_owner(self, d, spec, im, name, note, face):
        pk = self.sf_pick
        lib = library(spec["game"])
        guess = _guess_name(name)
        pk.update(step="owner", scroll=0, new={"im": im, "name": guess, "note": note, "face": face,
                                               "matches": _owner_matches(lib.of_kind(pk["kind"]), name, guess)})
        self.message = ""
        self.slide(1)
        self.redraw_later()

    def sf_owner(self, d, spec, it):
        """The new picture goes to entry it (None: a new entry under the name typed), then is placed as before."""
        pk = self.sf_pick
        new = pk.pop("new")
        im, name = new["im"], (new["name"] or "").strip()
        if it is None and not name:
            pk["new"] = new
            self.message = _("⚠ Type its name first (or pick one of the Library).")
            return self.redraw_later()
        if it is None:
            lib = library(spec["game"])
            it = lib.new_item(pk["kind"], name)
        name = it["name"]
        col = pk["gear"] or pk["col"]
        u = col.get("upload") or {}
        aspect = _tile_aspect(u)
        if new["face"] and u.get("face") and aspect and not u.get("area_only"):   # cut around the face now
            from Template_Generator import facecrop
            self.message = _("Finding the face…")
            self.redraw()
            self.update_idletasks()
            box = facecrop.face_frame(im, aspect, **_framing(u))
            if box is None:                                    # not found: the user draws the area
                pk.update(step="crop", crop={"im": im, "name": name, "item": it, "aspect": aspect, "rel": None,
                                             "box": _default_area(im.size, aspect)})
                self.message = _("No face found: draw the area to keep on the picture, or click the face.")
                return self.redraw_later()
            return self._sf_save_new(d, spec, im, name, box, " " + _("Face cropped (Re-crop to change it)."), it)
        return self._sf_save_new(d, spec, im, name, None, new["note"], it)

    def _sf_new_set(self, d, spec, files, pieces) -> bool:
        """A set of pieces (stigmata) added from its files: True when handled (saved, or why not shown). A
        file with no piece mark in its name is left to the plain upload (a picture of the whole set)."""
        im, name, err = gear_set(files, pieces)
        if err == "no piece mark":
            return False
        if im is None:
            self.message = "⚠ " + err
            self.redraw_later()
            return True
        self._sf_ask_owner(d, spec, im, name, " " + _("Made of its {pieces} pieces.").format(pieces=" / ".join(pieces.get("order", []))), face=False)
        return True

    def _sf_save_new(self, d, spec, im, name, box, note, it=None):
        """A new picture into the Library (cut to box, its uncut original kept in _full/ for Re-crop) and into
        the column."""
        from Template_Generator import facecrop
        pk = self.sf_pick
        lib = library(spec["game"])
        col = pk["gear"] or pk["col"]                          # (a gear can take uploads too)
        if it is None:
            it = next((i for i in lib.of_kind(pk["kind"]) if name and cs.same_boss(name, i["name"])), None)
        elif it not in lib.items:                              # (the Library was read again meanwhile)
            it = next((i for i in lib.items if i.get("id") == it.get("id")), None) or lib.new_item(pk["kind"], name)
        if it is None:
            it = lib.new_item(pk["kind"], name or lib.one(pk["kind"]))
        stem = name or lib.one(pk["kind"])
        if col.get("upload"):                                  # never named like a layer of the template
            stem += " (new)"
        rel = lib.add_picture(it, spec.get("style", "") or "default", facecrop.cut(im, box) if box else im, stem)
        if box:
            full = lib.path(rel).parent / "_full" / lib.path(rel).name
            full.parent.mkdir(exist_ok=True)
            im.convert("RGBA").save(full)
        pics = it["pictures"][spec.get("style", "") or "default"]
        pics.remove(rel)
        pics.insert(0, rel)                                    # the newest one is the one used
        try:
            lib.save()
        except OSError as e:
            self.message = _("⚠ library.json could not be saved: {error}").format(error=e)
        pk["step"] = "item"
        self.sf_choose(d, spec, it, "first")         # the new picture: no need to ask
        if box:
            _upload(d, col, True)["area"] = [round(v) for v in box]        # where Re-crop starts
        self.message = _("{name}: new picture saved in the Library.").format(name=it['name']) + note

    # -- the area of an upload kept: found around the face, or drawn by the user (step "crop")
    def sf_recrop(self, d, spec, col, gear=None):
        """Re-crop the column's uploaded picture from its uncut original (or from itself when there is none)."""
        up = _upload(d, gear or col)
        lib = library(up.get("game") or spec["game"])
        path = lib.path(up["pic"])
        full = path.parent / "_full" / path.name
        try:
            im = Image.open(full if full.exists() else path)
            im.load()
        except OSError:
            self.message = _("⚠ The picture could not be read.")
            return self.redraw_later()
        u = (gear or col)["upload"]
        aspect = _tile_aspect(u)
        self.sf_open(d, spec, col, gear)
        if u.get("area_only"):                                 # the area is a setting: drawn on the picture itself
            if full.exists():
                try:
                    im = Image.open(path)
                    im.load()
                except OSError:
                    pass
            W, H = im.size
            box = [v * (W, H)[i % 2] for i, v in enumerate(up["crop"])] if up.get("crop") else None
            self.sf_pick.update(step="crop", crop={"im": im, "name": "", "aspect": aspect, "rel": up["pic"],
                                                   "game": up.get("game") or spec["game"], "area_only": True,
                                                   "box": box or _default_area(im.size, aspect)})
            self.message = _("Draw the area to keep on the picture, or click the face.")
            return
        box = up.get("area") if full.exists() else None       # the area used last
        if box is None and u.get("face"):
            from Template_Generator import facecrop
            box = facecrop.face_frame(im, aspect, **_framing(u))
        self.sf_pick.update(step="crop", crop={"im": im, "name": "", "aspect": aspect, "rel": up["pic"],
                                               "game": up.get("game") or spec["game"],
                                               "box": box or _default_area(im.size, aspect)})
        self.message = _("Draw the area to keep on the picture, or click the face.")

    # -- the face of a picture placed by its face (mode.json upload "auto"), drawn by the user when not found
    def sf_face(self, d, spec, col, only_unknown=False) -> bool:
        """Open the face step for the column's picture (only_unknown: only when no face is known for it, as after
        a pick). True when opened."""
        from Template_Generator import autoplace
        up = _upload(d, col)
        if not up.get("pic"):
            return False
        lib = library(up.get("game") or spec["game"])
        game_dir = lib.path(up["pic"]).parents[len(Path(up["pic"]).parts)]
        if only_unknown:
            self.message = _("Looking for the face…")
            self.redraw()
            self.update_idletasks()
        rel = autoplace.source(game_dir, up["pic"])           # the whole picture the placement works from
        e = autoplace.entry(game_dir, rel) or {}
        if only_unknown and (e.get("face") or e.get("by") == "user"):    # known, or answered "no face"
            if not e.get("face"):
                self.message = ""
            elif e.get("by") == "face":
                self.message = _("{name}: placed by its face (found by itself: Face to correct it).").format(
                    name=Path(up['pic']).stem)
            else:
                self.message = _("{name}: placed by its face.").format(name=Path(up['pic']).stem)
            return False
        got = autoplace.working(game_dir, rel)                # (a smaller copy: huge renders read slowly)
        if got is None:
            return False
        im, f = got
        if self.sf_pick is None:
            self.sf_open(d, spec, col)
        W, H = im.size
        s = min(W, H) / 4
        box = [v * f for v in e["face"]] if e.get("face") else \
            [W / 2 - s / 2, H / 4 - s / 2, W / 2 + s / 2, H / 4 + s / 2]
        self.sf_pick.update(step="crop", crop={"mode": "face", "im": im, "f": f, "rel": rel, "game_dir": game_dir,
                                               "aspect": 0, "box": list(box), "name": "",
                                               "opens": e.get("opens") or "M"})
        self.message = (_("No face found: draw a box around the face (the head, for a monster), and say which way "
                         "it looks.") if not e.get("face") else _("Move the face box, or change which way it looks."))
        self.redraw_later()
        return True

    def sf_face_done(self, d, box):
        from Template_Generator import autoplace
        cr = self.sf_pick["crop"]
        f = cr.get("f", 1.0)                                   # back to the picture's own pixels
        autoplace.set_entry(cr["game_dir"], cr["rel"], [v / f for v in box] if box else None, cr["opens"])
        self._sf_done(d)
        self.message = (_("{name}: face kept (placed by it).") if box else
                        _("{name}: face kept (no face: the picture covers its block).")).format(
            name=Path(cr['rel']).stem)

    # -- the placement set by hand (Adjust): the picture dragged / zoomed / flipped in its block, kept per block
    def sf_adjust(self, d, spec, col):
        if col.get("insert"):                                  # the King: the area it fills (a render, once)
            self.message = _("Finding the King's area…")
            self.redraw()
            self.update_idletasks()
            pl = cs.insert_placement(d, col)
        else:
            pl = cs.auto_placement(d, col)
        if pl is None:
            self.message = _("⚠ The template's kit isn't ready yet: Generate once, then Adjust.")
            return self.redraw_later()
        from Template_Generator import autoplace
        got = (pl["im"], pl["ks"]) if "im" in pl else \
            autoplace.working(pl["game_dir"], pl["rel"])       # (a smaller copy: huge renders read slowly)
        if got is None:
            return
        small, ks = got
        if self.sf_pick is None:
            self.sf_open(d, spec, col)
        self.sf_pick.update(step="adjust", adj={**{k: pl[k] for k in ("scale", "pos", "flip", "rel", "game_dir",
                                                                        "block", "key", "by")},
                                                "rotate": float(pl.get("rotate") or 0),
                                                "pos": list(pl["pos"]), "im": small, "ks": ks})
        side_name = {"L": _("left"), "M": _("middle"), "R": _("right")}
        first = ""
        if pl["by"] == "hand":
            first = _("Placed by hand earlier.") + " "
        elif pl["by"] == "moved":
            mirrored = {pl.get("from"), col.get("slot")} == {"L", "R"}
            first = (_("Your placement from the {side} block, mirrored.") if mirrored
                     else _("Your placement from the {side} block.")).format(
                side=side_name.get(pl.get("from"), _("other"))) + " "
        self.message = first + _("Drag the picture, − / + for the size, the arrows to turn it, Flip, then Keep this.")
        self.redraw_later()

    def sf_adj_zoom(self, f: float):
        """The Adjust step's picture bigger / smaller around the block's middle."""
        a = self.sf_pick["adj"]
        ys, xs = np.nonzero(a["block"])
        cx, cy = (xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2
        a["scale"] *= f
        a["pos"] = [cx - (cx - a["pos"][0]) * f, cy - (cy - a["pos"][1]) * f]
        self.redraw_later()

    def sf_adjust_done(self, d, keep: bool | None):
        """keep True: the placement is kept for this picture in this block; None: back to automatic."""
        from Template_Generator import autoplace
        a = self.sf_pick["adj"]
        if keep:                                               # what is kept = what was drawn (screen zoom check)
            dr = a.get("drawn")
            if dr and dr["key"] == (dr["key"][0], dr["key"][1], a["scale"], tuple(a["pos"]), a["flip"], a["rotate"]):
                seen_scale = dr["pw"] / dr["full_w"] / dr["dev"]
                seen_pos = [dr["vx0"] + dr["ox"] / dr["dev"], dr["vy0"] + dr["oy"] / dr["devy"]]
                if abs(seen_scale / a["scale"] - 1) > 0.01 or max(abs(u - v) for u, v in zip(seen_pos, a["pos"])) > 2:
                    a["scale"], a["pos"] = seen_scale, seen_pos
        if keep is not None:
            autoplace.set_placed(a["game_dir"], a["rel"], a["key"],
                                 {"scale": a["scale"], "pos": a["pos"], "flip": a["flip"],
                                  "rotate": a["rotate"]} if keep else None)
        self._sf_done(d)
        self.message = {True: _("Placement kept: used for this picture in this block from now on."),
                        False: _("Back to the automatic placement."), None: ""}[keep]

    def _sf_adjust_view(self, p, box, d, spec, pk):
        """The block (yellow outline) and around it, the picture where it goes: full inside the block, faint
        outside it. Drag = move, wheel = size."""
        a = pk["adj"]
        m = a["block"]
        x0, y0, x1, y1 = box
        side = 230
        ax1 = x1 - side - 20
        ys, xs = np.nonzero(m)
        bx0, by0, bx1, by1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        mx, my = (bx1 - bx0) * 0.3, (by1 - by0) * 0.3          # some of what is around the block
        vx0, vy0 = max(0, bx0 - mx), max(0, by0 - my)
        vx1, vy1 = min(m.shape[1], bx1 + mx), min(m.shape[0], by1 + my)
        s = min((ax1 - x0) / (vx1 - vx0), (y1 - y0) / (vy1 - vy0))
        dw, dh = (vx1 - vx0) * s, (vy1 - vy0) * s
        px, py = x0 + (ax1 - x0 - dw) / 2, y0 + (y1 - y0 - dh) / 2
        W, H = p.K(dw), p.K(dh)
        # Screen zoom safeguard: one factor, measured on what is shown (device pixels of the view per template
        # pixel), for the picture, its place, the block and the drag. At 125 / 150 % it is not rounded, and the
        # picture can't be drawn at another size than the one kept.
        dev = W / (vx1 - vx0)
        devy = H / (vy1 - vy0)
        key = (W, H, a["scale"], tuple(a["pos"]), a["flip"], a["rotate"])
        if a.get("shown_key") != key:
            view = Image.new("RGBA", (W, H), (16, 12, 36, 255))
            pic = a["im"].transpose(Image.FLIP_LEFT_RIGHT) if a["flip"] else a["im"]
            k = a["scale"] / a["ks"] * dev
            pw, ph = max(1, round(pic.width * k)), max(1, round(pic.height * k))
            pic = pic.resize((pw, ph), Image.BILINEAR)
            ox, oy = round((a["pos"][0] - vx0) * dev), round((a["pos"][1] - vy0) * devy)
            a["drawn"] = {"dev": dev, "devy": devy, "pw": pw, "ox": ox, "oy": oy, "vx0": vx0, "vy0": vy0,
                          "full_w": a["im"].width / a["ks"], "key": key}
            if a["rotate"]:                                   # as the render: around its middle
                pic = pic.rotate(a["rotate"], Image.BILINEAR, expand=True)
                ox, oy = ox + (pw - pic.width) // 2, oy + (ph - pic.height) // 2
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            layer.alpha_composite(pic, (max(ox, 0), max(oy, 0)), (max(-ox, 0), max(-oy, 0)))
            inside = Image.fromarray((m[int(vy0):int(vy1), int(vx0):int(vx1)] * 255).astype(np.uint8)).resize(
                (W, H), Image.BILINEAR)
            faint = layer.copy()
            faint.putalpha(layer.getchannel("A").point(lambda v: v * 0.3))
            view.alpha_composite(faint)
            full = layer.copy()
            full.putalpha(Image.fromarray(np.minimum(np.asarray(layer.getchannel("A")), np.asarray(inside))))
            view.alpha_composite(full)
            edge = inside.filter(ImageFilter.FIND_EDGES).point(lambda v: 255 if v > 40 else 0)
            view.paste(Image.new("RGBA", (W, H), YELLOW + (255,)), (0, 0), edge)
            a["shown"], a["shown_key"] = view, key
        p.composite(a["shown"], p.K(px), p.K(py))
        a["view"] = (px, py, s, vx0, vy0)
        self.drags.append(((px, py, px + dw, py + dh), PicDrag(a, dev / p.k, self)))   # (drags: in page units)
        tx, ty = ax1 + 20, y0 + 4
        for line in (_("Drag the picture to move it."), _("− / + or the mouse wheel: smaller / bigger."),
                     _("The arrows or Shift + mouse wheel: turn it."),
                     _("Kept for this picture in this block (other cards too).")):
            p.text(tx, ty, line, 9, fill=DIM, width=side, lines=3)
            ty += p.text_h(line, 9, "", side, 3) + 6
        ty = max(ty, y0 + 90)

        def turn(deg):
            a["rotate"] = round((a["rotate"] + deg + 180) % 360 - 180, 2)
            self.redraw_later()
        half = (side - 10) / 2
        for row in (((_("−  smaller"), lambda: self.sf_adj_zoom(1 / 1.05), "zo"),
                     (_("bigger  +"), lambda: self.sf_adj_zoom(1.05), "zi")),
                    (("↺  5°", lambda: turn(5), "rl"), ("5°  ↻", lambda: turn(-5), "rr"))):
            for i, (label, fn, k) in enumerate(row):
                bx = tx + i * (half + 10)
                b = (bx, ty, bx + half, ty + 40)
                hot = self.hover_key == f"sf-adj-{k}"
                p.pill(b, (255, 255, 255, 70 if hot else 30), False)
                p.text(bx + half / 2, ty + 20, label, 11, "semi", fill=WHITE, anchor="center")
                self.hits.append((b, fn, f"sf-adj-{k}"))
            ty += 46
        p.text(tx + side / 2, ty + 8, (_("Turned {deg:g}° ↺").format(deg=a['rotate']) if a["rotate"] > 0
                                       else _("Turned {deg:g}° ↻").format(deg=-a['rotate']))
               if a["rotate"] else _("Not turned"), 9,
               fill=DIM, anchor="center")
        ty += 28
        for label, fn, k, main in ((_("Keep this"), lambda: self.sf_adjust_done(d, True), "keep", True),
                                   (_("Flip"), lambda: (a.update(flip=not a["flip"]), self.redraw_later()), "flip",
                                    False),
                                   (_("Automatic"), lambda: self.sf_adjust_done(d, False), "auto", False)):
            b = (tx, ty, tx + side, ty + 40)
            hot = self.hover_key == f"sf-adj-{k}"
            p.pill(b, YELLOW + (255,) if main else (255, 255, 255, 70 if hot else 30), False)
            p.text(tx + side / 2, ty + 20, label, 11, "semi", fill=YELLOW_INK if main else WHITE, anchor="center")
            self.hits.append((b, fn, f"sf-adj-{k}"))
            ty += 52

    def sf_crop_done(self, d, spec, box=None):
        """Use the area (box in picture pixels; None = the whole picture)."""
        from Template_Generator import facecrop
        pk = self.sf_pick
        cr = pk["crop"]
        if cr.get("mode") == "face":
            return self.sf_face_done(d, box)
        im = cr["im"]
        if cr.get("area_only"):                                # kept in the settings, the picture stays as it is
            up = _upload(d, pk["gear"] or pk["col"], True)
            if box:
                W, H = im.size
                up["crop"] = [round(min(max(v / (W, H)[i % 2], -1.0), 2.0), 5) for i, v in enumerate(box)]
            else:
                up["crop"] = None                              # the whole picture, on purpose
            self._sf_done(d)
            self.message = _("{name}: re-cropped.").format(name=Path(cr["rel"]).name)
            return
        if cr["rel"] is None:                                  # a new upload
            return self._sf_save_new(d, spec, im, cr["name"], box, " " + _("Area cropped.") if box else "", cr.get("item"))
        lib = library(cr["game"])
        path = lib.path(cr["rel"])
        full = path.parent / "_full" / path.name
        if not full.exists():                                  # the uncut picture is kept for later re-crops
            full.parent.mkdir(exist_ok=True)
            im.convert("RGBA").save(full)
        (facecrop.cut(im, box) if box else im.convert("RGBA")).save(path)
        up = _upload(d, pk["gear"] or pk["col"], True)
        if box:
            up["area"] = [round(v) for v in box]
        else:
            up.pop("area", None)
        self._sf_done(d)
        self.message = _("{name}: re-cropped.").format(name=path.name)

    def sf_crop_click(self, pk, x, y):
        """A click on the picture: that point becomes the face (the area keeps its size)."""
        from Template_Generator import facecrop
        cr = pk["crop"]
        x0, y0, x1, y1 = cr["box"]
        if cr.get("mode") == "face":                           # the face box moves there
            w, h = x1 - x0, y1 - y0
            cr["box"] = [x - w / 2, y - h / 2, x + w / 2, y + h / 2]
            return self.redraw_later()
        h = y1 - y0
        u = (pk["gear"] or pk["col"]).get("upload") or {}
        up = _framing(u).get("up", 0.58)
        size = _framing(u).get("size", 1.45)
        fh = h / size
        cr["box"] = facecrop.frame((x - fh / 2, y - fh / 2, fh, fh), cr["im"].size, cr["aspect"], size, up)
        self.redraw_later()

    def sf_cycle(self, d, spec, ref, it, layer, step):
        """The next picture of the same entry (another outfit / crop)."""
        pics = self.sf_pictures(d, spec, ref, it)
        if pics and pics[0][0] == "up":                     # uploaded pictures: the next one replaces it
            rels = [r for _k, r in pics]
            cur = _upload(d, ref).get("pic")
            if len(rels) > 1:
                new = rels[(rels.index(cur) + step) % len(rels)] if cur in rels else rels[0]
                self.sf_put_upload(d, ref, new, spec["game"])
                self.tg_changed(d)
                self._sf_show_note()
            return
        cands = [l for l, _r in pics]
        if layer in cands and len(cands) > 1:
            new = cands[(cands.index(layer) + step) % len(cands)]
            if _field(d, ref).get("kind") == "toggles":
                self.sf_put(d, ref, layer, remove=True)
            self.sf_put(d, ref, new)
            self.tg_changed(d)

    def _sf_gear_default(self, d, lib, spec, it, g, layer):
        other = lib.get(g["kind"], it.get(g["kind"], "")) if it.get(g["kind"]) else None
        cands = self.sf_candidates(d, spec, g, other) if other else []
        new = cands[0][0] if cands else ""
        if not new and "set" in g:                          # no default in the library: same code as the character
            eng = cs.generator().eng
            new = eng.match_code(d.cat, group_of(g["set"]), eng.base_code(layer))
        self.sf_put(d, g, new if new and new != NONE else None)

    def sf_type(self, d, spec, t):
        pk = self.sf_pick
        it, col = pk["item"], pk["col"]
        put(d.cfg, col["type"], t)
        lib = library(spec["game"])
        if it is not None and not it.get("type"):         # remembered: pre-selected next time
            it["type"] = t
            try:
                lib.save()
            except OSError:
                pass
        msg = self.message                                  # ("new picture saved… Face cropped." stays)
        self._sf_done(d)
        if msg and not self.message:
            self.message = msg

    def sf_missing(self, d) -> list[str]:
        spec = self.sf_active(d)
        if not spec:
            return []
        out = []
        for col in self.sf_columns(spec):
            if not self.sf_visible(d, spec, col):
                continue
            if col.get("required", not col.get("multi")) and not self.sf_layers(d, col):
                out.append(_("{label}: not chosen").format(label=col['label']))
            for f in col.get("fields", []):
                if f.get("when") and not get(d.cfg, f["when"]):
                    continue
                if not self.sf_visible(d, spec, f):
                    continue
                if f.get("required") and not str(get(d.cfg, f["key"]) or "").strip():
                    out.append(_("{label}: empty").format(label=f"{col['label']} {f['label']}"))
        for row in spec.get("rows", []):                    # a row's own fields (on its title line)
            if not any(self.sf_visible(d, spec, c) for c in row["columns"]):
                continue
            for f in row.get("fields", []):
                if self.sf_visible(d, spec, f) and f.get("required") and not str(get(d.cfg, f["key"]) or "").strip():
                    out.append(_("{label}: empty").format(label=f"{row.get('label', '')} {f['label']}".strip()))
        for f in spec.get("card", []):
            if not self.sf_visible(d, spec, f):
                continue
            if f.get("required") and not str(get(d.cfg, f["key"]) or "").strip():
                out.append(_("{label}: empty").format(label=f['label']))
        return out

    def _sf_crop_view(self, p, box, d, spec, pk):
        """The picture with the area kept (drag to draw another, click = the face there, wheel = size), and the
        buttons."""
        from studio.canvaspage import AreaDrag
        cr = pk["crop"]
        im = cr["im"]
        x0, y0, x1, y1 = box
        side = 230
        ax1 = x1 - side - 20
        s = min((ax1 - x0) / im.width, (y1 - y0) / im.height)
        dw, dh = im.width * s, im.height * s
        px, py = x0 + (ax1 - x0 - dw) / 2, y0 + (y1 - y0 - dh) / 2
        key = (p.K(dw), p.K(dh))
        if cr.get("shown_key") != key:
            cr["shown"], cr["shown_key"] = im.convert("RGBA").resize(key, Image.BILINEAR), key
        p.composite(cr["shown"], p.K(px), p.K(py))
        bx0, by0, bx1, by1 = (px + v * s if i % 2 == 0 else py + v * s for i, v in enumerate(cr["box"]))
        shade = (10, 8, 30, 150)                                # outside the area: darker
        for r in ((px, py, px + dw, by0), (px, by1, px + dw, py + dh), (px, by0, bx0, by1), (bx1, by0, px + dw, by1)):
            if r[2] > r[0] and r[3] > r[1]:
                p.rect(r, shade)
        for r in ((bx0, by0, bx1, by0 + 2), (bx0, by1 - 2, bx1, by1), (bx0, by0, bx0 + 2, by1), (bx1 - 2, by0, bx1, by1)):
            p.rect(r, YELLOW + (255,))
        pk["crop_view"] = (px, py, s)

        def done(a, b, c, e):
            cr["box"] = [(a - px) / s, (b - py) / s, (c - px) / s, (e - py) / s]
            self.redraw_later()
        self.drags.append(((px, py, px + dw, py + dh),
                           AreaDrag((px, py, px + dw, py + dh), cr["aspect"], done,
                                    lambda x, y: self.sf_crop_click(pk, (x - px) / s, (y - py) / s))))
        tx = ax1 + 20
        ty = y0 + 4
        face = cr.get("mode") == "face"
        help_ = ((_("Drag a box around the face (the head, for a monster): it is sized and placed in the block by it."),
                  _("Click: the box moves there."), _("Mouse wheel: bigger / smaller.")) if face else
                 (_("Drag on the picture to draw the area to keep."), _("Click a face: the area moves to it."),
                  _("Mouse wheel: bigger / smaller.")))
        for line in help_:
            p.text(tx, ty, line, 9, fill=DIM, width=side, lines=3)
            ty += p.text_h(line, 9, "", side, 3) + 6
        if face:                                                # which way it looks: mirrored to look to the middle
            ty += 4
            p.text(tx, ty, _("It looks"), 9, "semi", fill=WHITE)
            ty += 18
            ty = self._sf_pills(p, tx, ty, side, ["L", "M", "R"], cr["opens"],
                                lambda v: (cr.update(opens=v), self.redraw_later()), "sf-crop-opens", False,
                                labels={"L": _("Left"), "M": _("Front"), "R": _("Right")}) + 6
        ty = max(ty, y0 + 90)
        for label, fn, k, main in (((_("Use this face"), lambda: self.sf_crop_done(d, spec, list(cr["box"])), "use", True),
                                    (_("No face"), lambda: self.sf_crop_done(d, spec, None), "whole", False)) if face else
                                   ((_("Use this area"), lambda: self.sf_crop_done(d, spec, list(cr["box"])), "use", True),
                                    (_("Whole picture"), lambda: self.sf_crop_done(d, spec, None), "whole", False))):
            b = (tx, ty, tx + side, ty + 40)
            hot = self.hover_key == f"sf-crop-{k}"
            p.pill(b, YELLOW + (255,) if main else (255, 255, 255, 70 if hot else 30), False)
            p.text(tx + side / 2, ty + 20, label, 11, "semi", fill=YELLOW_INK if main else WHITE, anchor="center")
            self.hits.append((b, fn, f"sf-crop-{k}"))
            ty += 52

    def sf_wheel(self, e) -> bool:
        if self.sf_pick is None:
            return False
        if self.sf_pick.get("step") == "adjust":               # the picture bigger / smaller, around the view's middle
            a = self.sf_pick["adj"]
            if e.state & 0x0001:                               # Shift + wheel: turn it, 1° a notch
                a["rotate"] = round((a["rotate"] + (1 if e.delta > 0 else -1) + 180) % 360 - 180, 2)
                self.redraw_later()
                return True
            self.sf_adj_zoom(1.05 if e.delta > 0 else 1 / 1.05)  # wheel, or a touchpad pinch (Ctrl + wheel)
            return True
        if self.sf_pick.get("step") == "crop":                 # the area bigger / smaller, around its centre
            cr = self.sf_pick["crop"]
            x0, y0, x1, y1 = cr["box"]
            f = 0.9 if e.delta > 0 else 1 / 0.9
            W, H = cr["im"].size
            w, h = (x1 - x0) * f, (y1 - y0) * f
            if w > W or h > H:
                k = min(W / w, H / h)
                w, h = w * k, h * k
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            cr["box"] = [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]
            self.redraw_later()
            return True
        self.sf_pick["scroll"] = max(0, self.sf_pick["scroll"] + (1 if e.delta < 0 else -1))
        self.redraw_later()
        return True

    # ------------------------------------------------------------------ drawing (inside the form's scroll)
    def sf_draw(self, p, x0, y0, x1, d, spec, dry=False) -> float:
        """Every row of slot columns, then the card-wide fields; returns the height. "card_top" (template.json
        "form_top"): the card-wide fields and the Classic form / Open the Library buttons come first, at the top."""
        lib = library(spec["game"])
        top = bool(spec.get("card_top"))
        y = y0
        card = [f for f in spec.get("card", []) if self.sf_visible(d, spec, f)]
        if top:
            bw = self._sf_buttons(p, x1, y, d, dry)
            y = self._sf_card_fields(p, x0, y, x1 - bw - 24, d, card, dry) if card else y + 34
        rows = spec.get("rows") or [{"label": "", "columns": spec.get("columns", [])}]
        for row in rows:
            cols = [c for c in row["columns"] if self.sf_visible(d, spec, c)]
            if not cols:
                continue
            head = [f for f in row.get("fields", []) if self.sf_visible(d, spec, f)]
            if head:                                # the row's title, its own fields beside it (team name, score)
                y = self._sf_row_head(p, x0, y, x1, d, row, head, dry)
            elif row.get("label"):
                if not dry:
                    self._t(p, x0 + 2, y, row["label"].upper(), 9, "semi", fill=GOLD_HEX)
                y += 22
            if not dry:
                for c in cols:
                    self.sf_prefill(d, spec, lib, c)
            gap = 12
            n = max(len(cols), row.get("min_columns", 0), spec.get("min_columns", 0))
            cw = (x1 - x0 - gap * (n - 1)) / n
            hgt = max(self._sf_col(p, x0, y, cw, d, spec, lib, c, dry=True) for c in cols)
            if not dry:
                for i, c in enumerate(cols):
                    cx = x0 + i * (cw + gap)
                    self._rr(p, (cx, y, cx + cw, y + hgt), 14, (255, 255, 255, 13))
                    self._sf_col(p, cx, y, cw, d, spec, lib, c)
            y += hgt + 12
        if card and not top:
            y = self._sf_card_fields(p, x0, y, x1, d, card, dry)
        # back to the old form / the library
        if not dry:
            lw = self._sf_buttons(p, x1, y, d, dry) if not top else -8     # (+ their gap)
            self._t(p, x0, y + 13, _("Click a picture (or +) to choose from the library; ‹ › under it = another picture "
                                     "of the same one."), 8, fill=FAINT, anchor="w", width=x1 - 22 - lw - x0, lines=1)
        y += 34
        return y - y0

    def _sf_buttons(self, p, x1, y, d, dry) -> float:
        """Classic form and Open the Library, right-aligned at x1; returns the width they take."""
        lw = p.tw(_("Classic form"), 9, "semi") + 40
        lw2 = p.tw(_("Open the Library"), 9, "semi") + 40
        if not dry:
            self._small_pill(p, (x1 - lw, y, x1, y + 26), _("Classic form"),
                             lambda: (self.sf_classic.add(d.stem), self.redraw_later()), "sf-classic")
            self._small_pill(p, (x1 - 8 - lw - lw2, y, x1 - 8 - lw, y + 26), _("Open the Library"),
                             lambda: self.winfo_toplevel().switch("library"), "sf-lib")
        return lw + 8 + lw2

    def _sf_card_fields(self, p, x0, y, x1, d, card, dry) -> float:
        """The card-wide fields on one line (pills sized to their options, texts sharing what is left)."""
        x = x0
        for i, f in enumerate(card):
            lw = p.tw(f["label"], 9) + 10
            opts = self._sf_opts(d, f)
            fw = (sum(max(30, p.tw(str(f.get("labels", {}).get(o, o)), 8, "semi") + 14) + 4 for o in opts)
                  if opts else 160)
            if f.get("width") == "rest":        # a text taking what the row has left (shared with the next ones)
                rest = [g for g in card[i:] if g.get("width") == "rest"]
                lws = sum(p.tw(g["label"], 9) + 10 for g in rest)
                fw = max(160, (x1 - x - lws - 24 * (len(rest) - 1)) / len(rest))
            if not dry:
                self._t(p, x, y + 12, f["label"], 9, fill=DIM, anchor="w")
            self._sf_field(p, x + lw, y, fw, d, f, f"sf:card:{f['key']}", dry)
            x += lw + fw + 24
        return y + 34

    def _sf_row_head(self, p, x0, y, x1, d, row, head, dry) -> float:
        """A row's title line: its label, then its fields (label + entry / pills) sharing the rest of the line."""
        lab = row.get("label", "").upper()
        lw = p.tw(lab, 9, "semi") + 18 if lab else 0
        if not dry and lab:
            self._t(p, x0 + 2, y + 14, lab, 9, "semi", fill=GOLD_HEX, anchor="w")
        x, gap = x0 + lw, 18
        labels = [p.tw(f["label"] + (" *" if f.get("required") else ""), 8) + 8 for f in head]
        fw = max(60.0, (x1 - x - sum(labels) - gap * (len(head) - 1)) / len(head))
        bottom = y + 28
        for f, flw in zip(head, labels):
            if not dry:
                star = f.get("required") and not str(get(d.cfg, f["key"]) or "").strip()
                self._t(p, x, y + 14, self.fit(f["label"] + (" *" if star else ""), 8, "", flw), 8, fill=DIM,
                        anchor="w")
            bottom = max(bottom, self._sf_field(p, x + flw, y, fw, d, f, f"sf:head:{f['key']}", dry))
            x += flw + fw + gap
        return bottom + 8

    @staticmethod
    def sf_fields(col) -> list:
        """The column's fields; an upload column also gets Look (its look of filters.json, another one, or none),
        shown once it holds a picture."""
        fields = list(col.get("fields", []))
        up = col.get("upload")
        if up:
            from Template_Generator import filters
            looks = [n for n, v in filters.load().get("looks", {}).items() if not n.startswith("_") and isinstance(v, dict)]
            default = up.get("look") or "None"
            fields.append({"key": f"_upload.{col['id']}.look", "label": _("Look"),
                           "options": [""] + [n for n in looks if n != up.get("look")] + (["None"] if up.get("look") else []),
                           "labels": {"": _("{name} (template)").format(name=default) if default != "None"
                                      else _("None (template)"), "None": _("None")},
                           "when": f"_upload.{col['id']}.pic"})
        return fields

    def _sf_opts(self, d, f):
        if f.get("toggle"):
            return ["On", "Off"]
        if f.get("options"):                    # the values, in order (their names on the pills: "labels")
            return list(f["options"])
        if f.get("pills"):
            return list(f["pills"])
        if f.get("layers"):
            return list(d.cat.names(f["layers"]))
        if f.get("options_from") and d.model is not None:
            return list(d.model.fields.get(f["options_from"], {}).get("options") or [])
        return None

    def _sf_field(self, p, x, y, w, d, f, key, dry) -> float:
        if f.get("toggle"):                     # a "toggles" field's layer (e.g. the template's own logo): On / Off
            cur = get(d.cfg, f["key"])
            cur = cur if isinstance(cur, list) else []
            on = f["toggle"] in cur

            def flip(v, cur=cur):
                if (v == "On") != on:
                    put(d.cfg, f["key"], cur + [f["toggle"]] if v == "On" else [n for n in cur if n != f["toggle"]])
                    self.tg_changed(d)
            return self._sf_pills(p, x, y, w, ["On", "Off"], "On" if on else "Off", flip, key, dry,
                                  labels={"On": _("On"), "Off": _("Off")})
        opts = self._sf_opts(d, f)
        if opts:
            cur = str(get(d.cfg, f["key"]) or f.get("default", ""))      # (not set yet: the default)
            if f["key"].endswith(".look"):          # a look saved under its old name (filters.ALIASES) shows as chosen
                from Template_Generator.filters import canon
                cur = canon(cur)
            return self._sf_pills(p, x, y, w, opts, cur,                  # "deselect": the chosen one again = none
                                  lambda v: (put(d.cfg, f["key"], "" if f.get("deselect") and str(v) == cur else v),
                                             self.tg_changed(d)), key, dry, labels=f.get("labels"))
        if f.get("hue"):
            if not dry and self._vis(y, y + 30):
                val = get(d.cfg, f["key"]) or 0
                hue = None                                    # "<field>.<slot>.hue": the colour of that text layer
                parts = f["key"].split(".")
                if d.model is not None and len(parts) == 3 and parts[2] == "hue":
                    mf = d.model.fields.get(parts[0], {})
                    layers = (mf.get("layers") or {}).get(parts[1]) if isinstance(mf.get("layers"), dict) else None
                    if layers:
                        hue = self._hue_info(d, mf, layers[0])
                self._hue(p, x, y, w, int(val) if str(val).lstrip("-").isdigit() else 0,
                          lambda v: (put(d.cfg, f["key"], v), self.tg_changed(d)), f"{d.stem}|sf|{f['key']}",
                          color=hue[1] if hue else None, enabled=hue[0] if hue else True)
            return y + 30
        if not dry:
            if f.get("lines"):                  # a text of several lines, typed as "line 1 / line 2"
                self.tg_entry(f"{d.stem}|sf|{f['key']}", (x, y, x + w, y + 28),
                              str(get(d.cfg, f["key"]) or "").replace("\n", " / "),
                              lambda t: (put(d.cfg, f["key"], t.replace(" / ", "\n")), self.tg_changed(d)))
            else:
                self.tg_entry(f"{d.stem}|sf|{f['key']}", (x, y, x + w, y + 28), str(get(d.cfg, f["key"]) or ""),
                              lambda t: (put(d.cfg, f["key"], t), self.tg_changed(d)))
        return y + 28

    def _sf_col(self, p, x, y0, w, d, spec, lib, col, dry=False) -> float:
        pad = 12
        X, X1 = x + pad, x + w - pad
        y = y0 + 12
        chosen = self.sf_entry(d, lib, spec, col["kind"], col)
        if not dry:
            self._t(p, X, y, self.fit(col["label"].upper(), 9, "semi", X1 - X - 50), 9, "semi", fill=GOLD_HEX)
            t = get(d.cfg, col["type"]) if col.get("type") else ""
            if t and t != NONE:
                tw = p.tw(t, 8, "semi") + 14
                self._rr(p, (X1 - tw, y - 1, X1, y + 17), 9, (255, 255, 255, 40))
                self._t(p, X1 - tw / 2, y + 8, t, 8, "semi", fill=GOLD_HEX, anchor="center")
        y += 24
        if col.get("multi"):
            y = self._sf_multi(p, X, y, X1, d, spec, lib, col, chosen, dry)
        else:
            ph = min(col.get("height", 170), w * 0.9)
            pb = (X, y, X1, y + ph)
            key = f"sf:{col['id']}"
            it, rel, layer = chosen[0] if chosen else (None, None, None)
            if not dry:
                hot = self.hover_key == key
                self._rr(p, pb, 12, (255, 255, 255, 34 if hot else 16))
                if rel:
                    up = _upload(d, col)
                    self._sf_pic(p, lib, rel, (X + 4, y + 4, X1 - 4, y + ph - 4),
                                 up.get("crop") if up.get("pic") == rel else None)
                elif layer:
                    self._t(p, (X + X1) / 2, y + ph / 2, self.fit(layer, 8, "", X1 - X - 10), 8, fill=FAINT,
                            anchor="center")
                else:
                    self._sf_icon(p, (X + X1) / 2, y + ph / 2, "add", 22, DIM)
                self._hit(pb, lambda: self.sf_open(d, spec, col), key)
            y += ph + 6
            if not dry:
                name = (it.get("short") or it["name"]) if it else (_("not in the library") if layer else "—")
                more = it is not None and len(self.sf_pictures(d, spec, col, it)) > 1
                self._t(p, (X + X1) / 2, y + 9, self.fit(name, 9, "semi", X1 - X - (44 if more else 0)), 9, "semi",
                        fill=WHITE if it else FAINT, anchor="center")
                if more:
                    for step, ic, bx in ((-1, "left", X + 10), (1, "right", X1 - 10)):
                        k = f"sf:{col['id']}:cyc{step}"
                        self._sf_icon(p, bx, y + 9, ic, 8, WHITE if self.hover_key == k else DIM)
                        self._hit((bx - 11, y - 2, bx + 11, y + 20),
                                  lambda s=step: self.sf_cycle(d, spec, col, it, layer, s), k)
            y += 24
        if col.get("gear"):
            gw = (X1 - X - 6 * (len(col["gear"]) - 1)) / len(col["gear"])
            for i, g in enumerate(col["gear"]):
                gx = X + i * (gw + 6)
                gh = g.get("height", 64)
                gb = (gx, y, gx + gw, y + gh)
                gk = f"sf:{col['id']}:{g['kind']}"
                if not dry:
                    got = self.sf_entry(d, lib, spec, g["kind"], g)
                    git, grel, glayer = got[0] if got else (None, None, None)
                    self._rr(p, gb, 10, (255, 255, 255, 34 if self.hover_key == gk else 14))
                    if grel:
                        self._sf_pic(p, lib, grel, (gx + 4, y + 3, gx + gw - 4, y + gh - 20))
                    else:
                        self._sf_icon(p, gx + gw / 2, y + (gh - 20) / 2 + 2, "add", 12, FAINT)
                    self._t(p, gx + gw / 2, y + gh - 10, self.fit(git["short"] if git else (glayer or lib.one(
                        g["kind"])), 7, "", gw - 8), 7, fill=DIM, anchor="center")
                    self._hit(gb, lambda g=g: self.sf_open(d, spec, col, g), gk)
            y += max(g.get("height", 64) for g in col["gear"]) + 8
        for f in self.sf_fields(col):
            if f.get("when") and not get(d.cfg, f["when"]):
                continue
            if not dry:
                star = f.get("required") and not str(get(d.cfg, f["key"]) or "").strip()
                self._t(p, X, y, f["label"] + (" *" if star else ""), 8, fill=DIM)
            y += 17
            y = self._sf_field(p, X, y, X1 - X, d, f, f"sf:{col['id']}:{f['key']}", dry) + 8
        for g in [None] + [g for g in col.get("gear", []) if g.get("upload")]:
            ref = g or col
            if not _upload(d, ref).get("pic"):                # an uploaded picture: re-cropped, or thrown away
                continue
            what = lib.one(g['kind']) if g else ""
            del_label = _("Delete picture ({thing})").format(thing=what) if g else _("Delete picture")
            if (ref.get("upload") or {}).get("auto") is not None:     # placed by its face: the face can be redrawn
                buttons = [(_("Adjust"), lambda r=ref: self.sf_adjust(d, spec, r), "adjust", "crop"),
                           (_("Face"), lambda r=ref: self.sf_face(d, spec, r), "face", "crop")]
                if Path(_upload(d, ref)["pic"]).stem not in self.sf_names(d):   # (a template's own picture stays)
                    buttons.append((del_label, lambda r=ref: self.sf_delete_upload(d, spec, r),
                                    "del-up", "delete"))
            else:
                buttons = ([] if g else [(_("Re-crop"), lambda g=g: self.sf_recrop(d, spec, col, g), "recrop",
                                          "crop")]
                           ) + [(del_label, lambda r=ref: self.sf_delete_upload(d, spec, r), "del-up",
                                 "delete")]
            if not dry:
                x = X
                for label, fn, key, ic in buttons:
                    lw = min(X1 - x, p.tw(label, 9, "semi") + 48)              # as _small_pill draws it
                    if x > X and x + lw > X1:                                  # no room: next line
                        x, y = X, y + 26 + 6
                    self._small_pill(p, (x, y, x + lw, y + 26), label, fn, f"sf:{ref['id']}:{key}", ic)
                    x += lw + 8
            elif sum(p.tw(b[0], 9, "semi") + 48 for b in buttons) + 8 * (len(buttons) - 1) > X1 - X:
                y += 26 + 6
            y += 26 + 8
        if col.get("insert") and not col["insert"].get("box") and _insert(d, col).get("pic"):   # the King: by hand
            if not dry:
                lw = min(X1 - X, p.tw(_("Adjust"), 9, "semi") + 48)
                self._small_pill(p, (X, y, X + lw, y + 26), _("Adjust"), lambda: self.sf_adjust(d, spec, col),
                                 f"sf:{col['id']}:adjust", "crop")
            y += 26 + 8
        tg = col.get("toggles")
        if tg:
            if not dry:
                self._t(p, X, y, tg["label"], 8, fill=DIM)
            y += 17
            cur = get(d.cfg, tg["key"]) or []
            if not isinstance(cur, list):
                cur = []

            def toggle(v):
                lst = get(d.cfg, tg["key"])
                if not isinstance(lst, list):
                    lst = []
                    put(d.cfg, tg["key"], lst)
                lst.remove(v) if v in lst else lst.append(v)
                self.tg_changed(d)
            y = self._sf_pills(p, X, y, X1 - X, tg["options"], cur, toggle, f"sf:{col['id']}:tg", dry,
                               multi=True) + 8
        return y + 4 - y0

    def _sf_multi(self, p, X, y, X1, d, spec, lib, col, chosen, dry) -> float:
        """Several pictures (ticked layers): a click on one takes it away, + adds one."""
        S, gap = col.get("tile", 76), 6
        per = max(1, int((X1 - X + gap) // (S + gap)))
        tiles = chosen + [None]
        for i, c in enumerate(tiles):
            r, k = divmod(i, per)
            tx, ty = X + k * (S + gap), y + r * (S + 18 + gap)
            b = (tx, ty, tx + S, ty + S)
            key = f"sf:{col['id']}:m{i}"
            if dry:
                continue
            hot = self.hover_key == key
            self._rr(p, b, 10, (255, 255, 255, 34 if hot else 14))
            if c is None:
                self._sf_icon(p, tx + S / 2, ty + S / 2, "add", 14, DIM)
                self._hit(b, lambda: self.sf_open(d, spec, col), key)
                continue
            it, rel, layer = c
            if rel:
                self._sf_pic(p, lib, rel, (tx + 3, ty + 3, tx + S - 3, ty + S - 3))
            if hot:
                self._sf_icon(p, tx + S - 10, ty + 10, "close", 8, WHITE)
            self._t(p, tx + S / 2, ty + S + 8, self.fit(it.get("short") if it else layer, 7, "", S), 7, fill=DIM,
                    anchor="center")
            self._hit(b, lambda layer=layer: (self.sf_put(d, col, layer, remove=True), self.tg_changed(d)), key)
        rows = (len(tiles) + per - 1) // per
        return y + rows * (S + 18 + gap)

    def _sf_pills(self, p, x, y, w, options, current, fn, key, dry, multi=False, labels=None) -> float:
        """Options wrapped on as many rows as needed; returns the y under them. labels: {value: name shown}."""
        gap, h = 4, 24
        name = lambda o: _(str((labels or {}).get(o, o)))
        rows, row, rw = [], [], 0.0
        for o in options:
            ow = max(30, p.tw(name(o), 8, "semi") + 14)
            if row and rw + gap + ow > w:
                rows.append(row)
                row, rw = [], 0.0
            row.append((o, ow))
            rw += (gap if len(row) > 1 else 0) + ow
        if row:
            rows.append(row)
        for r in rows:
            extra = max(0.0, (w - sum(ow for _o, ow in r) - gap * (len(r) - 1)) / len(r))
            bx = x
            for o, ow in r:
                ww = ow + extra
                b = (bx, y, bx + ww, y + h)
                bx += ww + gap
                if dry or not self._vis(b[1], b[3]):
                    continue
                on = (o in current) if multi else str(o) == str(current)
                hot = self.hover_key == f"{key}:{o}"
                p.pill(b, (255, 255, 255, 235) if on else (255, 255, 255, 58 if hot else 22), False)
                p.text((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, self.fit(name(o), 8, "semi", ww - 4), 8, "semi",
                       fill="#1c1838" if on else WHITE, anchor="center")
                self.hits.append((b, lambda o=o: fn(o), f"{key}:{o}"))
            y += h + gap
        return y - gap

    def _sf_owner_view(self, p, box, d, spec, lib, pk):
        """Step "owner": the new picture on the left; a new entry under a typed name, or one of the Library's
        (likely ones first, gold) to add it to."""
        x0, y0, x1, y1 = box
        new = pk["new"]
        one = lib.one(pk["kind"]).lower()
        pw = 220
        th = new.get("thumb")
        if th is None or th.width > p.K(pw) or max(th.size) < p.K(pw) - 2:
            th = new["im"].copy()
            th.thumbnail((p.K(pw), p.K(pw)))
            new["thumb"] = th = th.convert("RGBA")
        p.composite(th, p.K(x0 + pw / 2) - th.width // 2, p.K(y0 + pw / 2) - th.height // 2)
        X = x0 + pw + 30
        p.text(X, y0 + 4, _("A new {thing}: its name").format(thing=one), 9, fill=DIM)
        bw = 120
        ew = min(360, x1 - X - bw - 12)
        self.tg_entry(f"{d.stem}|sf-owner", (X, y0 + 24, X + ew, y0 + 54), new["name"],
                      lambda text: new.update(name=text), live=True)
        b = (X + ew + 12, y0 + 22, X + ew + 12 + bw, y0 + 56)
        hot = self.hover_key == "sf-owner-new"
        p.pill(b, (YELLOW + (255,)) if hot else (YELLOW + (225,)), False)
        p.text((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, _("Create"), 10, "semi", fill=YELLOW_INK, anchor="center")
        self.hits.append((b, lambda: self.sf_owner(d, spec, None), "sf-owner-new"))
        p.text(X, y0 + 74, (_("Or add it to a {thing} of the Library (likely ones first)") if new["matches"]
                            else _("Or add it to a {thing} of the Library")).format(thing=one),
               9, fill=DIM, width=x1 - X, lines=1)
        likely = new["matches"]
        items = likely + sorted((i for i in lib.of_kind(pk["kind"]) if i not in likely),
                                key=lambda i: i.get("name", "").lower())
        TW, TH, GAP = 112, 140, 10
        gy0 = y0 + 96
        cols = max(1, int((x1 - X + GAP) // (TW + GAP)))
        rows_vis = max(1, int((y1 - gy0 + GAP) // (TH + GAP)))
        rows = (len(items) + cols - 1) // cols
        pk["scroll"] = min(pk["scroll"], max(0, rows - rows_vis))
        for i, it in enumerate(items[pk["scroll"] * cols:(pk["scroll"] + rows_vis) * cols]):
            r, c = divmod(i, cols)
            tx, ty = X + c * (TW + GAP), gy0 + r * (TH + GAP)
            b = (tx, ty, tx + TW, ty + TH)
            key = f"sf-owner:{it.get('id')}"
            hot = self.hover_key == key
            self._rr(p, b, 12, (255, 255, 255, 40 if hot else 16), clip=False)
            if it in likely:
                p.outline(b, 12, GOLD + (255,), 2)
            pic = lib.first_picture(it)
            if pic:
                im = self.sf_thumb(lib, pic, p.K(TW - 16))
                if im:
                    p.composite(im, p.K(tx + TW / 2) - im.width // 2, p.K(ty + 4 + (TW - 16) / 2 + 4) - im.height // 2)
            p.text(tx + TW / 2, ty + TH - 24, self.fit(it.get("short") or it["name"], 9, "semi", TW - 10), 9, "semi",
                   anchor="center")
            n = sum(len(v) for v in it.get("pictures", {}).values())
            p.text(tx + TW / 2, ty + TH - 10, ngettext("{n} picture", "{n} pictures", n).format(n=n), 7, fill=FAINT, anchor="center")
            self.hits.append((b, lambda it=it: self.sf_owner(d, spec, it), key))
        if rows > rows_vis:
            th_ = max(30, (y1 - gy0) * rows_vis / rows)
            t = gy0 + (y1 - gy0 - th_) * pk["scroll"] / max(1, rows - rows_vis)
            p.rect((x1 + 12, t, x1 + 16, t + th_), (255, 255, 255, 70))

    def _sf_pic_view(self, p, box, d, spec, lib, ref, pk):
        """Step "pic": every picture of the entry clicked (outfits, crops); click one to use it."""
        x0, y0, x1, y1 = box
        it = pk["item"]
        pics = self.sf_pictures(d, spec, ref, it)
        cur = _upload(d, ref).get("pic") or next((l for l in self.sf_layers(d, ref)), None)
        TW, TH, GAP = 180, 206, 12
        items = ["back"] + pics
        cols = max(1, int((x1 - x0 + GAP) // (TW + GAP)))
        rows_vis = max(1, int((y1 - y0 + GAP) // (TH + GAP)))
        rows = (len(items) + cols - 1) // cols
        pk["scroll"] = min(pk["scroll"], max(0, rows - rows_vis))
        for i, pic in enumerate(items[pk["scroll"] * cols:(pk["scroll"] + rows_vis) * cols]):
            r, c = divmod(i, cols)
            tx, ty = x0 + c * (TW + GAP), y0 + r * (TH + GAP)
            b = (tx, ty, tx + TW, ty + TH)
            if pic == "back":                                    # back to the whole list
                hot = self.hover_key == "sf-pic-back"
                self._rr(p, b, 12, (255, 255, 255, 40 if hot else 16), clip=False)
                p.icon(tx + TW / 2, ty + TH / 2 - 14, "left", 18, WHITE if hot else DIM)
                p.text(tx + TW / 2, ty + TH / 2 + 20, _("Back to the list"), 9, "semi", fill=WHITE if hot else DIM,
                       anchor="center", width=TW - 16, lines=1)
                self.hits.append((b, lambda: (pk.update(step="item", item=None, scroll=0), self.slide(-1),
                                              self.redraw_later()), "sf-pic-back"))
                continue
            layer, rel = pic
            key = f"sf-pic:{layer}:{rel}"
            hot = self.hover_key == key
            self._rr(p, b, 12, (255, 255, 255, 40 if hot else 16), clip=False)
            if cur in (rel, layer):
                p.outline(b, 12, GOLD + (255,), 2)
            self._sf_pic(p, lib, rel, (tx + 8, ty + 8, tx + TW - 8, ty + TW - 8))
            p.text(tx + TW / 2, ty + TH - 16, self.fit(Path(rel).stem if layer == "up" else layer, 8, "semi",
                                                       TW - 12), 8, "semi", fill=WHITE, anchor="center")
            self.hits.append((b, lambda pic=pic: self.sf_choose(d, spec, it, pic), key))
        if rows > rows_vis:
            th = max(30, (y1 - y0) * rows_vis / rows)
            t = y0 + (y1 - y0 - th) * pk["scroll"] / max(1, rows - rows_vis)
            p.rect((x1 + 12, t, x1 + 16, t + th), (255, 255, 255, 70))

    # -- the picker over the form
    def sf_picker(self, p, box, d, spec):
        lib = library(spec["game"])
        pk = self.sf_pick
        x0, y0, x1, y1 = box
        self.tg_band = (-1e9, 1e9)
        self.hits.append((box, lambda: None, None))
        p.glass(box, 16, tint=(22, 16, 58, 225))
        X, Y = x0 + 24, y0 + 18
        step = pk["step"]
        if step == "item":
            title = pk["title"]
        elif step == "adjust":
            title = _("{label}: placement").format(label=pk['col']['label'])
        elif step == "crop" and pk["crop"].get("mode") == "face":
            title = _("{label}: the face").format(label=pk['col']['label'])
        elif step == "crop":
            title = _("{label}: the area to keep").format(label=pk['col']['label'])
        elif step == "pic":
            title = _("{name}: which picture?").format(name=pk['item']['name'])
        elif step == "owner":
            title = _("New picture: which {thing}?").format(thing=library(spec['game']).one(pk['kind']).lower())
        else:
            title = _("{name}: which type?").format(name=pk['item']['name'])
        p.text(X, Y, title, 13, "semi", width=x1 - X - 80, lines=1)
        p.rect((X + 1, Y + 30, X + 19, Y + 33), YELLOW + (255,))
        cx = x1 - 34
        hot = self.hover_key == "sf-close"
        p.circle(cx, Y + 14, 32, (255, 255, 255, 60 if hot else 30))
        p.icon(cx, Y + 14, "close", 9)
        self.hits.append(((cx - 16, Y - 2, cx + 16, Y + 30), self.sf_close, "sf-close"))
        ref = pk["gear"] or pk["col"]
        if pk["step"] == "item":                                # filter: this template's pictures only
            label = _("This template only")
            fw = p.tw(label, 9, "semi") + 44
            fb = (cx - 32 - fw, Y, cx - 32, Y + 28)
            hot = self.hover_key == "sf-only"
            on = not self.sf_all
            p.pill(fb, (255, 255, 255, 235) if on else (255, 255, 255, 58 if hot else 22), False)
            p.icon(fb[0] + 16, Y + 14, "check" if on else "close", 9, "#1c1838" if on else DIM)
            p.text(fb[0] + 28, Y + 14, label, 9, "semi", fill="#1c1838" if on else WHITE, anchor="w")
            self.hits.append((fb, lambda: (setattr(self, "sf_all", not self.sf_all), pk.update(scroll=0),
                                           self.redraw_later()), "sf-only"))
            # search: typed words filter the entries live (name, short name, id), in every mode's picker
            sw = min(280, max(120, fb[0] - 12 - (X + p.tw(title, 13, "semi") + 24)))
            sb = (fb[0] - 12 - sw, Y, fb[0] - 12, Y + 28)
            p.icon(sb[0] - 14, Y + 14, "search", 9, DIM)
            self.tg_entry("sf-search", sb, pk.get("q", ""), lambda text: pk.update(q=text, scroll=0), live=True)
            if pk.pop("focus", False):
                e = self.tg_entries.get("sf-search", (None,))[0]
                if e is not None:
                    self.after_idle(e.focus_set)
        if pk["step"] == "adjust":
            return self._sf_adjust_view(p, (X, Y + 50, x1 - 24, y1 - 18), d, spec, pk)
        if pk["step"] == "crop":
            return self._sf_crop_view(p, (X, Y + 50, x1 - 24, y1 - 18), d, spec, pk)
        if pk["step"] == "owner":
            return self._sf_owner_view(p, (X, Y + 50, x1 - 24, y1 - 16), d, spec, lib, pk)
        if pk["step"] == "pic":
            return self._sf_pic_view(p, (X, Y + 50, x1 - 24, y1 - 16), d, spec, lib, ref, pk)
        if pk["step"] == "type":
            it = pk["item"]
            cands = self.sf_candidates(d, spec, ref, it)
            if cands:
                self._sf_pic(p, lib, cands[0][1], (X, Y + 50, X + 220, Y + 270))
            cur = it.get("type") or get(d.cfg, pk["col"]["type"])
            tx, ty = X + 250, Y + 70
            p.text(tx, ty - 6, (_("Its type in this card (pre-selected from the library)") if it.get("type")
                                   else _("Its type in this card (remembered in the library)")), 9, fill=DIM)
            ty += 22
            for t in lib.types:
                b = (tx, ty, tx + 120, ty + 44)
                on = t == cur
                hot = self.hover_key == f"sf-t:{t}"
                p.pill(b, YELLOW + (255,) if on else (255, 255, 255, 70 if hot else 30), False)
                p.text(tx + 60, ty + 22, t, 12, "semi", fill=YELLOW_INK if on else WHITE, anchor="center")
                self.hits.append((b, lambda t=t: self.sf_type(d, spec, t), f"sf-t:{t}"))
                tx += 130
                if tx + 120 > x1 - 24:
                    tx, ty = X + 250, ty + 54
            return
        new = ["+file", "+paste"] if ref.get("allow_new") else []
        upcol = ref

        def usable(it):
            return bool(self.sf_candidates(d, spec, ref, it)) or bool(self.sf_upload_pic(d, spec, upcol, it))
        words = _fold(pk.get("q", "")).split()

        def found(it):
            hay = _fold(" ".join(str(it.get(k) or "") for k in ("name", "short", "id")))
            return all(w in hay for w in words)
        entries = [it for it in lib.of_kind(pk["kind"]) if (self.sf_all or usable(it)) and found(it)]
        items = new + ([] if words or (pk["col"].get("multi") and not pk["gear"]) else [None]) + entries
        if words and not entries:
            p.text((X + x1 - 24) / 2, Y + 50 + (150 if new else 0) + 40,
                   (_("Nothing called “{name}”") if self.sf_all else
                    _("Nothing called “{name}” in this template (turn off “This template only” to see the rest)")
                    ).format(name=pk['q'].strip()),
                   10, fill=DIM, anchor="center", width=x1 - 48 - X, lines=2)
        TW, TH, GAP = 112, 140, 10
        gy0 = Y + 50
        cols = max(1, int((x1 - 24 - X + GAP) // (TW + GAP)))
        rows_vis = max(1, int((y1 - 16 - gy0 + GAP) // (TH + GAP)))
        rows = (len(items) + cols - 1) // cols
        pk["scroll"] = min(pk["scroll"], max(0, rows - rows_vis))
        chosen = {id(c[0]) for c in self.sf_entry(d, lib, spec, pk["kind"], ref) if c[0] is not None}
        for i, it in enumerate(items[pk["scroll"] * cols:(pk["scroll"] + rows_vis) * cols]):
            r, c = divmod(i, cols)
            tx, ty = X + c * (TW + GAP), gy0 + r * (TH + GAP)
            b = (tx, ty, tx + TW, ty + TH)
            if isinstance(it, str):                              # add a new picture: from a file / the clipboard
                key = f"sf-{it}"
                hot = self.hover_key == key
                self._rr(p, b, 12, YELLOW + ((90 if hot else 60),), clip=False)
                p.icon(tx + TW / 2, ty + 50, "add" if it == "+file" else "\ue77f", 20, WHITE)
                p.text(tx + TW / 2, ty + TH - 30, _("New picture…") if it == "+file" else _("Paste picture"), 9, "semi",
                       anchor="center")
                p.text(tx + TW / 2, ty + TH - 14, _("from a file") if it == "+file" else "(Ctrl+V)", 7, fill=DIM,
                       anchor="center")
                self.hits.append((b, lambda how=it[1:]: self.sf_new(d, spec, how), key))
                continue
            key = f"sf-i:{it['id'] if it else '-'}"
            cands = self.sf_candidates(d, spec, ref, it) if it else []
            up = self.sf_upload_pic(d, spec, upcol, it) if it else None
            ok = it is None or bool(cands) or bool(up)
            hot = self.hover_key == key and ok
            self._rr(p, b, 12, (255, 255, 255, 40 if hot else 16 if ok else 7), clip=False)
            if it is not None and id(it) in chosen:
                p.outline(b, 12, GOLD + (255,), 2)
            if it is None:
                p.icon(tx + TW / 2, ty + 52, "close", 18, FAINT)
                p.text(tx + TW / 2, ty + TH - 20, _("None"), 9, "semi", fill=DIM, anchor="center")
            else:
                pic = up or (cands[0][1] if cands else lib.first_picture(it))
                if pic:
                    im = self.sf_thumb(lib, pic, p.K(TW - 16))
                    if im:
                        if not ok:
                            im = im.copy()
                            im.putalpha(im.getchannel("A").point(lambda v: v // 4))
                        p.composite(im, p.K(tx + TW / 2) - im.width // 2, p.K(ty + 4 + (TW - 16) / 2 + 4)
                                    - im.height // 2)
                p.text(tx + TW / 2, ty + TH - 24, self.fit(it.get("short") or it["name"], 9, "semi", TW - 10), 9,
                       "semi", fill=WHITE if ok else FAINT, anchor="center")
                p.text(tx + TW / 2, ty + TH - 10, self.fit(it["name"] if ok else _("not in this template"), 7, "",
                                                           TW - 10), 7, fill=FAINT, anchor="center")
                if it.get("type"):
                    tw = p.tw(it["type"], 7, "semi") + 12
                    p.pill((tx + 6, ty + 6, tx + 6 + tw, ty + 22), (12, 10, 32, 200))
                    p.text(tx + 6 + tw / 2, ty + 14, it["type"], 7, "semi", fill=GOLD_HEX, anchor="center")
            if ok:
                self.hits.append((b, lambda it=it: self.sf_choose(d, spec, it), key))
            if it is not None:                                   # any entry: can be thrown away (asks once)
                dk = f"sf-del:{it['id']}"
                armed = pk.get("del") == it["id"]
                if armed:
                    self._rr(p, b, 12, (120, 20, 40, 200), clip=False)
                    p.text(tx + TW / 2, ty + 44, _("Delete?"), 10, "semi", anchor="center")
                    p.text(tx + TW / 2, ty + 62, _("to the Recycle Bin"), 7, fill=DIM, anchor="center", width=TW - 12,
                           lines=1)
                    yb = (tx + 12, ty + 80, tx + TW - 12, ty + 106)
                    p.pill(yb, (220, 50, 70, 255) if self.hover_key == dk + ":yes" else (200, 40, 60, 230))
                    p.text(tx + TW / 2, ty + 93, _("Delete"), 9, "semi", anchor="center")
                    self.hits.append((b, lambda: (pk.pop("del", None), self.redraw_later()), dk + ":no"))
                    self.hits.append((yb, lambda it=it: (pk.pop("del", None), self.sf_delete_entry(d, spec, it)),
                                      dk + ":yes"))
                    continue
                dx, dy = tx + TW - 16, ty + 16
                p.circle(dx, dy, 24, (200, 40, 60, 230) if self.hover_key == dk else (12, 10, 32, 200))
                p.icon(dx, dy, "delete", 8, WHITE)
                self.hits.append(((dx - 12, dy - 12, dx + 12, dy + 12),
                                  lambda i=it["id"]: (pk.update({"del": i}), self.redraw_later()), dk))
        if rows > rows_vis:
            top, bot = gy0, y1 - 16
            th = max(30, (bot - top) * rows_vis / rows)
            t = top + (bot - top - th) * pk["scroll"] / max(1, rows - rows_vis)
            p.rect((x1 - 12, t, x1 - 8, t + th), (255, 255, 255, 70))


def _fold(text: str) -> str:
    """Lower case without accents, for the picker's search ("Mobius" finds "Möbius")."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


class PicDrag:
    """The picture of the Adjust step dragged in its view (self.drags): it moves live, in template pixels."""
    live_repaint = True
    reset = None

    def __init__(self, adj, s, page):
        self.a, self.s, self.page = adj, s, page
        self.start = None

    def press_xy(self, page, x, y):
        self.start = (x, y, list(self.a["pos"]))

    def drag_xy(self, page, x, y):
        if self.start:
            x0, y0, pos = self.start
            self.a["pos"] = [pos[0] + (x - x0) / self.s, pos[1] + (y - y0) / self.s]
            page.redraw_later()

    def drag(self, page, x):
        pass

    def release(self, page):
        self.start = None
