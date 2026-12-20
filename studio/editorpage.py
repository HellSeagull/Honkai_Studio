"""Template Editor mode: draw a card template (Template_Generator/templates/<Name>/template.json, see
docs/template-format.md) on its own picture, without GIMP.

Left: the templates, + New template (blank, from a picture, or from a GIMP template as it is set on its tab).
Middle: the card as Generate would make it, with Library pictures in the slots as a preview (‹ › for others); every
layer's box over it. Click a layer to select it, drag it to move it, drag a corner to resize it (snaps to the card's
edges and middle and to the other boxes; hold Alt for no snapping). Right: the layers (top first: ▲ ▼, hide, ✕) and
the selected one's settings, or the template's own (title, game, size, output name) when none is selected.

Every change is written to template.json at once (Undo / Ctrl+Z goes back); the file is watched, so an edit made by
hand shows here. Pictures added go into the template's folder; nothing is deleted for good (a template removed goes
to the Recycle Bin).
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

from PIL import Image

from studio.canvaspage import CanvasPage
from studio.look import DIM, FAINT, GOLD_HEX, WHITE, Paint, ribbon_band
from studio.lookspage import LooksPage
from studio.i18n import N_, _, ngettext
from studio.switcher import draw_switch, mode_name
from studio.watch import watch
from Template_Generator import jsontemplate as jt
from videomaker.launcher import Recordings
from videomaker.tgpage import PANEL_TINT

KINDS = ["character", "boss", "splash", "king", "logo", "weapon", "stigmata", "astral", "mode"]
PRESETS = [("", "—"), ("SUPERSTRING", "Superstring"), ("MEMORIAL", "Memorial"), ("STARWARD", "Starward"),
           ("ANOMALY", "Anomaly"), ("ODYSSEY", "Odyssey")]
FONTS = ["Bahnschrift", "Bahnschrift SemiBold", "Bahnschrift Bold", "Impact", "Segoe UI Black", "Georgia Bold"]
FONT_LABELS = {"Bahnschrift": "Bahnschrift", "Bahnschrift SemiBold": "Bahn. Semi", "Bahnschrift Bold": "Bahn. Bold",
               "Segoe UI Black": "Segoe Black"}
SIZES = {"1920×1080": [1920, 1080], "2560×1440": [2560, 1440], "1280×720": [1280, 720], "3840×2160": [3840, 2160]}
SNAP = 10                            # card px
HANDLE = 7                           # page units


def safe_name(title: str) -> str:
    s = re.sub(r"[^\w\- ]+", "", title).strip().replace(" ", "_")
    return s or "Template"


class BoxDrag:
    """A layer's box moved or resized on the preview (self.drags, like a Slider): a canvas rectangle follows the
    mouse, no repaint; on release the page gets the new box (card px). A press without a move = a click."""

    def __init__(self, page, area):
        self.page, self.box, self.reset = page, area, None
        self.mode = None
        self.start = None

    def press_xy(self, page, x, y):
        self.mode, self.lid, self.orig = page.ed_grab(x, y)
        self.start, self.cur = (x, y), None

    def drag_xy(self, page, x, y):
        if self.mode is None:
            return
        if self.cur is None and abs(x - self.start[0]) + abs(y - self.start[1]) < 3:
            return
        s = page.ed_scale
        dx, dy = (x - self.start[0]) / s, (y - self.start[1]) / s
        bx, by, bw, bh = self.orig
        if self.mode == "move":
            box = [bx + dx, by + dy, bw, bh]
        else:                                        # a corner: "nw", "ne", "sw", "se"
            x0, y0, x1, y1 = bx, by, bx + bw, by + bh
            if "w" in self.mode:
                x0 = min(x1 - 8, x0 + dx)
            if "e" in self.mode:
                x1 = max(x0 + 8, x1 + dx)
            if "n" in self.mode:
                y0 = min(y1 - 8, y0 + dy)
            if "s" in self.mode:
                y1 = max(y0 + 8, y1 + dy)
            box = [x0, y0, x1 - x0, y1 - y0]
        alt = bool(page.ed_alt)
        self.cur, guides = (box, []) if alt else page.ed_snap(box, self.lid, self.mode)
        page.ed_show_drag(self.cur, guides)

    def drag(self, page, x):                         # (Slider interface, unused)
        pass

    def release(self, page):
        page.cv.delete("boxdrag")
        if self.mode is None:
            return
        if self.cur is None:
            page.ed_click(self.lid)
        else:
            page.ed_set_box(self.lid, self.cur)
        self.mode = None


class EditorPage(CanvasPage, tk.Frame):
    notices = Recordings.notices
    fit = Recordings.fit
    # the small widgets of the Looks page
    entry, commit_one, commit_entries = LooksPage.entry, LooksPage.commit_one, LooksPage.commit_entries
    button, pills, icon_btn, slider, colour = (LooksPage.button, LooksPage.pills, LooksPage.icon_btn,
                                               LooksPage.slider, LooksPage.colour)
    _valid, pick_colour = LooksPage._valid, LooksPage.pick_colour
    base, redraw_later = LooksPage.base, LooksPage.redraw_later

    def __init__(self, master):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.hits: list = []
        self.hover_key = None
        self.message = ""
        self._base = None
        self._job = None
        self.entries: dict = {}
        self.keys = []
        stems = jt.stems()
        self.stem = stems[0] if stems else ""
        self.t: dict = copy.deepcopy(jt.load(self.stem)) if self.stem else {}
        self.sel = None                  # the selected layer's id (None: the template itself)
        self.undo: list = []
        self.redo: list = []
        self.adding = ""                 # "new": the New template options
        self.new_opts = {"size": "1920×1080", "game": "HSR", "from": "blank"}
        self.sample = 0                  # which Library pictures fill the slots in the preview
        self.rscroll = 0
        self.lscroll = 0
        self.ed_scale = 1.0
        self.ed_origin = (0, 0)
        self.ed_alt = False
        self._preview = None             # (key, picture)
        self._written = None
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.cv.bind("<KeyPress-Alt_L>", lambda e: setattr(self, "ed_alt", True))
        self.cv.bind("<KeyRelease-Alt_L>", lambda e: setattr(self, "ed_alt", False))
        self.cv.bind("<Control-z>", lambda e: self.do_undo())
        self.cv.bind("<Control-y>", lambda e: self.do_redo())
        self.cv.bind("<Delete>", lambda e: self.remove_layer(self.sel) if self.sel else None)
        for d, (dx, dy) in {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.items():
            self.cv.bind(f"<{d}>", lambda e, dx=dx, dy=dy: self.nudge(dx, dy, 1))
            self.cv.bind(f"<Shift-{d}>", lambda e, dx=dx, dy=dy: self.nudge(dx, dy, 10))
        self.init_canvas_page()
        self._watching = set()
        self.watch_current()

    def save(self):
        self.commit_entries()

    # ------------------------------------------------------------ the file
    def watch_current(self):
        if self.stem and self.stem not in self._watching:
            self._watching.add(self.stem)
            watch(self, jt.folder(self.stem) / jt.FILE, lambda s=self.stem: self.reload(s))

    def reload(self, stem: str):
        """template.json changed on disk: take it, unless it is what this page just wrote."""
        if stem != self.stem:
            return
        try:
            text = (jt.folder(stem) / jt.FILE).read_text(encoding="utf-8")
        except OSError:
            return
        if text == self._written:
            return
        try:
            self.t = json.loads(text)
        except ValueError:
            self.message = _("template.json could not be read (a typo in it?): the last good one stays here.")
            return self.redraw_later()
        if self.sel and not self.layer(self.sel):
            self.sel = None
        self.message = _("template.json changed on disk: read again.")
        self.redraw_later()

    def write(self, msg: str = "", undo=True):
        """template.json written (the state before goes on the Undo list)."""
        if not self.stem:
            return
        f = jt.folder(self.stem) / jt.FILE
        text = json.dumps(self.t, indent=1, ensure_ascii=False)
        try:
            old = f.read_text(encoding="utf-8")
        except OSError:
            old = None
        if old == text:
            return self.redraw_later()
        if undo and old is not None:
            self.undo = (self.undo + [old])[-60:]
            self.redo = []
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(f)
            self._written = text
            self.message = msg
        except OSError as e:
            self.message = _("Not saved: {error}").format(error=e)
        self.redraw_later()

    def do_undo(self):
        if not self.undo:
            self.message = _("Nothing to undo.")
            return self.redraw_later()
        f = jt.folder(self.stem) / jt.FILE
        try:
            self.redo.append(f.read_text(encoding="utf-8"))
        except OSError:
            pass
        self.t = json.loads(self.undo.pop())
        if self.sel and not self.layer(self.sel):
            self.sel = None
        self.write(_("Undone."), undo=False)

    def do_redo(self):
        if not self.redo:
            return
        f = jt.folder(self.stem) / jt.FILE
        try:
            self.undo.append(f.read_text(encoding="utf-8"))
        except OSError:
            pass
        self.t = json.loads(self.redo.pop())
        self.write(_("Redone."), undo=False)

    def open_template(self, stem: str):
        self.commit_entries()
        self.stem, self.sel, self.undo, self.redo, self.rscroll = stem, None, [], [], 0
        self.t = copy.deepcopy(jt.load(stem))
        self._written = None
        self.adding = ""
        self.watch_current()
        self.slide(1)
        self.redraw_later()

    # ------------------------------------------------------------ layers
    def layers(self) -> list:
        return self.t.setdefault("layers", [])

    def layer(self, lid) -> dict | None:
        return next((l for l in self.layers() if l.get("id") == lid), None)

    def new_id(self, base: str) -> str:
        ids = {l.get("id") for l in self.layers()}
        n = 1
        while f"{base}{n}" in ids:
            n += 1
        return f"{base}{n}"

    def card_size(self) -> tuple[int, int]:
        w, h = self.t.get("size", [1920, 1080])
        return int(w), int(h)

    def add_layer(self, kind: str):
        W, H = self.card_size()
        if kind == "slot":
            l = {"id": self.new_id("slot"), "type": "slot", "label": "Picture", "kind": "character",
                 "box": [W // 3, H // 6, W // 3, H * 2 // 3], "fit": "cover", "align": [0.5, 0.5]}
        elif kind == "text":
            l = {"id": self.new_id("text"), "type": "text", "label": "Text", "text": "TEXT",
                 "box": [W // 4, H // 2 - 50, W // 2, 100], "font": "Bahnschrift Bold", "size": 72,
                 "color": "#ffffff", "align": "center", "valign": "middle", "lines": 1}
        else:
            f = filedialog.askopenfilename(parent=self, title=_("Picture for the template"),
                                           filetypes=[(_("Pictures"), "*.png *.jpg *.jpeg *.webp"), (_("All"), "*.*")])
            if not f:
                return
            name = self.copy_in(Path(f))
            with Image.open(jt.folder(self.stem) / name) as im:
                iw, ih = im.size
            s = min(1.0, W / iw, H / ih)
            l = {"id": self.new_id("image"), "type": "image", "file": name,
                 "box": [round((W - iw * s) / 2), round((H - ih * s) / 2), round(iw * s), round(ih * s)],
                 "fit": "stretch"}
        self.layers().append(l)
        self.sel = l["id"]
        self.write(_("{id} added on top. Drag it on the card, or type its box on the right.").format(id=l["id"]))

    def copy_in(self, src: Path) -> str:
        """A picture copied into the template's folder (a new name if one is taken); its file name."""
        dst_dir = jt.folder(self.stem)
        dst_dir.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^\w\-. ]+", "", src.name) or "picture.png"
        dst = dst_dir / name
        n = 1
        while dst.exists() and dst.resolve() != src.resolve():
            dst = dst_dir / f"{Path(name).stem}_{n}{Path(name).suffix}"
            n += 1
        if dst.resolve() != src.resolve():
            shutil.copy2(src, dst)
        return dst.name

    def remove_layer(self, lid):
        l = self.layer(lid)
        if not l:
            return
        self.layers().remove(l)
        for o in self.layers():                    # what named it
            if o.get("name_to") == lid:
                o.pop("name_to")
            if o.get("column") == lid:
                o.pop("column")
        self.sel = None
        self.write(_("{id} removed (Undo brings it back; its picture file stays in the folder).").format(id=lid))

    def move_layer(self, lid, d: int):
        ls = self.layers()
        l = self.layer(lid)
        i = ls.index(l)
        j = i + d
        if 0 <= j < len(ls):
            ls[i], ls[j] = ls[j], ls[i]
            self.write()

    def rename_layer(self, lid, new: str):
        new = re.sub(r"[^\w]+", "_", new.strip())
        if not new or new == lid:
            return
        if self.layer(new):
            self.message = _("{name} is taken.").format(name=new)
            return self.redraw_later()
        for o in self.layers():
            if o.get("id") == lid:
                o["id"] = new
            if o.get("name_to") == lid:
                o["name_to"] = new
            if o.get("column") == lid:
                o["column"] = new
        out = self.t.get("output") or {}
        if out.get("name"):
            out["name"] = out["name"].replace("{" + lid + "}", "{" + new + "}")
        self.sel = new
        self.write(_("Renamed to {name} (and where it was named).").format(name=new))

    def set(self, lid, key, value):
        l = self.layer(lid) if lid else self.t
        if l is None:
            return
        if value is None or value == "":
            l.pop(key, None)
        else:
            l[key] = value
        self.write()

    def nudge(self, dx, dy, n):
        l = self.layer(self.sel)
        try:
            focused = isinstance(self.focus_get(), tk.Entry)
        except (tk.TclError, KeyError):
            focused = False
        if not l or focused:
            return
        b = list(l.get("box", [0, 0, 100, 100]))
        b[0] += dx * n
        b[1] += dy * n
        l["box"] = [round(v) for v in b]
        self.write()

    # ------------------------------------------------------------ the preview and its boxes
    def preview_cfg(self) -> dict:
        """Library pictures of each slot's kind (the n-th ones, n = self.sample), and the texts' defaults."""
        from videomaker.slotform import library
        lib = library(self.t.get("game", ""))
        cfg = {"text": {}, "_upload": {}}
        if lib is None:
            return cfg
        for i, l in enumerate(jt.layers(self.t, "slot")):
            ents = [it for it in lib.of_kind(l.get("kind", "character")) if any((it.get("pictures") or {}).values())]
            if not ents:
                continue
            it = ents[(self.sample + i) % len(ents)]
            rel = next(r for rs in it["pictures"].values() for r in rs)
            cfg["_upload"][l["id"]] = {"pic": rel, "game": self.t.get("game", ""), "zoom": "100%"}
            if l.get("name_to"):
                cfg["text"][l["name_to"]] = it.get("short") or it.get("name", "")
        return cfg

    def preview(self, pw: int, ph: int) -> Image.Image | None:
        if not self.stem:
            return None
        cfg = self.preview_cfg()
        key = (self.stem, json.dumps(self.t, sort_keys=True), json.dumps(cfg, sort_keys=True), pw, ph, jt.mtime(self.stem))
        if self._preview and self._preview[0] == key:
            return self._preview[1]
        stem, t = self.stem, copy.deepcopy(self.t)

        def make():
            jt._cache[stem] = (float("inf"), t)              # draw what's on screen, saved or not
            try:
                card = jt.compose(stem, cfg)
            finally:
                jt._cache.pop(stem, None)
            card.thumbnail((pw, ph), Image.LANCZOS)
            return card
        if self._preview is None:       # the first one opens the Library pictures (seconds): made in the background
            def done(card):
                if card is not None and self._preview is None:
                    self._preview = (key, card)
                    self.redraw_later()
            self.in_background("preview", make, done)
            return None
        card = make()
        self._preview = (key, card)
        return card

    def to_page(self, box) -> tuple:
        s, (ox, oy) = self.ed_scale, self.ed_origin
        x, y, w, h = box
        return ox + x * s, oy + y * s, ox + (x + w) * s, oy + (y + h) * s

    def at(self, x, y) -> str | None:
        """The visible layer under the page point (x, y) with the smallest box (a full-card frame over the slots
        doesn't hide them; pick it in the layer list); the selected one first, so a drag inside it moves it."""
        best = None
        for i, l in enumerate(self.layers()):
            if l.get("hidden") or "box" not in l:
                continue
            x0, y0, x1, y1 = self.to_page(l["box"])
            if x0 <= x <= x1 and y0 <= y <= y1:
                if l["id"] == self.sel:
                    return l["id"]
                area = (x1 - x0) * (y1 - y0)
                if best is None or area <= best[0]:
                    best = (area, l["id"])
        return best[1] if best else None

    def ed_grab(self, x, y):
        """What a press on the preview takes: a corner of the selected box, else the box under it."""
        l = self.layer(self.sel)
        if l and "box" in l:
            x0, y0, x1, y1 = self.to_page(l["box"])
            for name, (cx, cy) in {"nw": (x0, y0), "ne": (x1, y0), "sw": (x0, y1), "se": (x1, y1)}.items():
                if abs(x - cx) <= HANDLE + 3 and abs(y - cy) <= HANDLE + 3:
                    return name, l["id"], list(l["box"])
        lid = self.at(x, y)
        if lid:
            return "move", lid, list(self.layer(lid)["box"])
        return "none", None, [0, 0, 0, 0]

    def ed_click(self, lid):
        self.commit_entries()
        self.sel, self.rscroll = lid, 0
        self.cv.focus_set()
        self.redraw_later()

    def ed_snap(self, box, lid, mode):
        """The box snapped to the card's edges / middle and the other boxes' edges / middles; and the guides."""
        W, H = self.card_size()
        xs, ys = [0, W / 2, W], [0, H / 2, H]
        for o in self.layers():
            if o.get("id") != lid and "box" in o and not o.get("hidden"):
                ox, oy, ow, oh = o["box"]
                xs += [ox, ox + ow / 2, ox + ow]
                ys += [oy, oy + oh / 2, oy + oh]
        x, y, w, h = box
        guides = []

        def best(points, targets):
            found = None
            for p_i, p in enumerate(points):
                for t in targets:
                    d = t - p
                    if abs(d) <= SNAP and (found is None or abs(d) < abs(found[0])):
                        found = (d, t, p_i)
            return found
        if mode == "move":
            fx = best([x, x + w / 2, x + w], xs)
            fy = best([y, y + h / 2, y + h], ys)
            if fx:
                x += fx[0]
                guides.append(("v", fx[1]))
            if fy:
                y += fy[0]
                guides.append(("h", fy[1]))
        else:
            x0, y0, x1, y1 = x, y, x + w, y + h
            if "w" in mode and (f := best([x0], xs)):
                x0 += f[0]
                guides.append(("v", f[1]))
            if "e" in mode and (f := best([x1], xs)):
                x1 += f[0]
                guides.append(("v", f[1]))
            if "n" in mode and (f := best([y0], ys)):
                y0 += f[0]
                guides.append(("h", f[1]))
            if "s" in mode and (f := best([y1], ys)):
                y1 += f[0]
                guides.append(("h", f[1]))
            x, y, w, h = x0, y0, x1 - x0, y1 - y0
        return [round(x), round(y), round(w), round(h)], guides

    def ed_show_drag(self, box, guides):
        k = self.k
        cv = self.cv
        cv.delete("boxdrag")
        x0, y0, x1, y1 = self.to_page(box)
        W, H = self.card_size()
        for kind, v in guides:
            if kind == "v":
                gx = self.to_page([v, 0, 0, H])[0]
                cv.create_line(gx * k, self.ed_origin[1] * k, gx * k, self.to_page([0, H, 0, 0])[1] * k,
                               fill="#4fd2ff", dash=(4, 3), tags=("t", "boxdrag"))
            else:
                gy = self.to_page([0, v, W, 0])[1]
                cv.create_line(self.ed_origin[0] * k, gy * k, self.to_page([W, 0, 0, 0])[0] * k, gy * k,
                               fill="#4fd2ff", dash=(4, 3), tags=("t", "boxdrag"))
        cv.create_rectangle(x0 * k, y0 * k, x1 * k, y1 * k, outline="#ffd84a", width=max(2, round(2 * k)),
                            tags=("t", "boxdrag"))
        cv.create_text(x0 * k + 4, y0 * k - 4, anchor="sw", fill="#ffd84a", font=("Segoe UI", 9),
                       text=f"{box[0]}, {box[1]}   {box[2]} × {box[3]}", tags=("t", "boxdrag"))

    def ed_set_box(self, lid, box):
        l = self.layer(lid)
        if l is None:
            return
        l["box"] = [round(v) for v in box]
        self.sel = lid
        self.write()

    # ------------------------------------------------------------ new / remove a template
    def make_template(self):
        o = self.new_opts
        W, H = SIZES[o["size"]]
        frm = o["from"]
        src = None
        title = "New template"
        if frm == "picture":
            f = filedialog.askopenfilename(parent=self, title=_("Background picture"),
                                           filetypes=[(_("Pictures"), "*.png *.jpg *.jpeg *.webp"), (_("All"), "*.*")])
            if not f:
                return
            src = Path(f)
            title = src.stem
        elif frm.startswith("gimp:"):
            title = f"{frm[5:]} (copy)"
        stem = safe_name(title)
        n = 1
        while (jt.FOLDER / stem).exists():
            n += 1
            stem = f"{safe_name(title)}_{n}"
        folder = jt.FOLDER / stem
        folder.mkdir(parents=True)
        self.stem = stem
        layers = []
        if src is not None:
            name = self.copy_in(src)
            layers.append({"id": "background", "type": "image", "file": name, "box": [0, 0, W, H], "fit": "cover"})
        elif frm.startswith("gimp:"):
            got = self.render_gimp(frm[5:], folder / "background.png")
            if got:
                W, H = got
                layers.append({"id": "background", "type": "image", "file": "background.png", "box": [0, 0, W, H],
                               "fit": "cover"})
        self.t = {"title": title, "game": o["game"], "size": [W, H], "background": "#16123a",
                  "output": {"name": "{title}_{date}", "format": "png", "numbered": True, "jpg_copy": False},
                  "description": False, "layers": layers}
        self.sel, self.undo, self.redo, self.adding = None, [], [], ""
        self._written = None
        if frm.startswith("gimp:") and layers:
            made = _("{stem} made in Template_Generator\\templates. {gimp}, as it is set on its tab, is its background "
                     "picture. Add picture slots and texts with the buttons over the card.").format(stem=stem, gimp=frm[5:])
        else:
            made = _("{stem} made in Template_Generator\\templates. Add picture slots and texts with the buttons "
                     "over the card.").format(stem=stem)
        self.write(made, undo=False)
        self.watch_current()

    def render_gimp(self, stem: str, out: Path) -> tuple | None:
        """A GIMP template as it is set on its tab (Pillow, from its kit) → out. Its size, or None."""
        from videomaker import cardstep as cs
        from Template_Generator import pilrender
        if not cs.pillow_ready(stem):
            self.message = _("{stem} isn't prepared for fast renders yet: open it in Template Generator, choose "
                             "Prepare now (Output), then try again. A blank template was made instead.").format(stem=stem)
            return None
        try:
            d = cs.load_draft(stem)
            errs, acts, _x = cs.check(d)
            if errs:
                raise RuntimeError("; ".join(errs))
            res = pilrender.render(stem, acts, str(out), None, "gimp", lambda m: None)
            if not res.get("ok"):
                raise RuntimeError(res.get("error", "?"))
            with Image.open(out) as im:
                return im.size
        except Exception as e:
            self.message = _("{stem} could not be drawn ({error}); a blank template was made instead.").format(stem=stem, error=e)
            return None

    def recycle_template(self):
        from videomaker.cleanup import has_recycle_bin, recycle
        stem = self.stem
        if not stem:
            return
        where = jt.folder(stem)
        if not messagebox.askyesno(_("Recycle template"), _(
                "Move the template {stem} to the Recycle Bin?\n\nIts whole folder goes: template.json and its "
                "pictures. Restore it from the Recycle Bin to get it back.").format(stem=stem), parent=self):
            return
        done, failed = recycle([where], folders=True)
        if where.exists():                      # failed, skipped (holds a test file) or no Recycle Bin: it stays
            self.message = (_("{stem} stays: its drive has no Recycle Bin, so it would be deleted for good.")
                            if failed and not has_recycle_bin(where)
                            else _("{stem} could not be moved to the Recycle Bin.")).format(stem=stem)
            return self.redraw_later()
        stems = jt.stems()
        self.stem = stems[0] if stems else ""
        self.t = copy.deepcopy(jt.load(self.stem)) if self.stem else {}
        self.sel, self.undo, self.redo = None, [], []
        self.message = _("{stem} moved to the Recycle Bin (restore it from there to get it back).").format(stem=stem)
        self.redraw_later()

    # ------------------------------------------------------------ events
    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key
        return None, None

    def on_click(self, e):
        fn, _ = self.hit(e)
        if fn:
            self.cv.focus_set()
            fn()

    def on_motion(self, e):
        fn, key = self.hit(e)
        cursor = "hand2" if fn and key else ""
        x, y = e.x / self.k, e.y / self.k
        if not fn and self.stem:
            l = self.layer(self.sel)
            if l and "box" in l:
                x0, y0, x1, y1 = self.to_page(l["box"])
                for name, (cx, cy) in {"nw": (x0, y0), "ne": (x1, y0), "sw": (x0, y1), "se": (x1, y1)}.items():
                    if abs(x - cx) <= HANDLE + 3 and abs(y - cy) <= HANDLE + 3:
                        cursor = "size_nw_se" if name in ("nw", "se") else "size_ne_sw"
            if not cursor and self.at(x, y):
                cursor = "fleur"
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, self.box_of(key))

    def on_wheel(self, e):
        d = -1 if e.delta > 0 else 1
        x = e.x / self.k
        if x < 370:
            self.lscroll = max(0, self.lscroll + d)
        else:
            self.rscroll = max(0, self.rscroll + d * 60)
        self.redraw_later()

    def toggle_new(self):
        self.adding = "" if self.adding == "new" else "new"
        self.redraw_later()

    # ------------------------------------------------------------ drawing
    def redraw(self):
        self._job = None
        if self.defer_paint():
            return
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        p = Paint(self.base(W, H), self.k, self._base[0] if self._base else None)
        self.layout(p, W / self.k, H / self.k)
        self.present(p, self._base[1] if self._base else None)

    def layout(self, p: Paint, w: float, h: float):
        draw_switch(self, p, "editor")
        x0 = 128
        p.text(x0 + 2, 34, mode_name("editor"), 30, "semi", fill="#2a1f66")
        p.text(x0, 32, mode_name("editor"), 30, "semi")
        band_w, band_h, by = 640, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        if self.stem:
            W, H = self.card_size()
            parts = [self.t.get("title", self.stem), f"{W}×{H}", ngettext("{n} layer", "{n} layers", len(self.layers())).format(n=len(self.layers()))]
        else:
            parts = [_("No template yet"), _("+ New template, on the left")]
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, self.fit("    ✦    ".join(parts), 11, "semi", band_w - 30), 11,
               "semi", anchor="center")
        py0, py1 = 160, h - 140
        lx0, lx1 = 120, 364
        rx1 = w - 36
        rx0 = rx1 - 390
        self.layout_list(p, lx0, py0, lx1, py1)
        self.layout_card(p, lx1 + 16, py0, rx0 - 16, py1)
        self.layout_side(p, rx0, py0, rx1, py1)
        self.notices(p, w, h, self.message or _("Click a box to select it, drag it to move it, drag a corner to resize "
                                                "it (Alt: no snapping; arrows nudge, Shift+arrows by 10). Ctrl+Z undoes."))

    def layout_list(self, p, x0, y0, x1, y1):
        p.glass((x0, y0, x1, y1), 20, tint=PANEL_TINT)
        X, X1 = x0 + 16, x1 - 16
        y = y0 + 16
        p.text(X, y + 14, self.fit(_("TEMPLATES"), 10, "semi", X1 - X), 10, "semi", fill=GOLD_HEX, anchor="w")
        y += 34
        # rows 32 apart, closer in a short window so what is under the list keeps its room (4 layer rows, or the
        # new-template form with 2 "Start from" choices); the form open in a window too short for both: the list
        # waits until it is closed
        stems = jt.stems()
        form = self.adding == "new"
        room = y1 - y - 42 - (6 + 24 + 22 + 4 * 26 if not form else 18 + 28 + 34 + 18 + 34 + 18 + 2 * 28 + 50)
        rp = max(22, min(32, room / max(1, len(stems))))
        if form and len(stems) * rp > room:
            stems = []
        fs = 10 if rp >= 28 else 9
        for stem in stems:
            on = stem == self.stem
            b = (X - 6, y, X1 + 6, y + rp - 4)
            if on:
                p.pill(b, (255, 255, 255, 40), False)
            title = jt.load(stem).get("title", stem)
            p.text(X, y + (rp - 4) / 2, self.fit(title, fs, "semi" if on else "", X1 - X), fs, "semi" if on else "",
                   fill=WHITE if on else DIM, anchor="w")
            self.hits.append((b, lambda s=stem: self.open_template(s), f"tpl:{stem}"))
            y += rp
        self.button(p, (X, y + 4, X1, y + 30), _("+ New template"), self.toggle_new, "newtpl", on=self.adding == "new")
        y += 42
        if self.adding != "new":
            return self.layer_list(p, X, y + 6, X1, y1)
        o = self.new_opts
        p.text(X, y, _("Size"), 9, fill=DIM)
        y = self.pills(p, X, y + 18, X1 - X, [(k, k.replace("×", "× ")) for k in list(SIZES)[:2]], o["size"],
                       lambda v: (o.__setitem__("size", v), self.redraw_later()), "nsize", h=24) + 4
        y = self.pills(p, X, y, X1 - X, [(k, k) for k in list(SIZES)[2:]], o["size"],
                       lambda v: (o.__setitem__("size", v), self.redraw_later()), "nsize2", h=24) + 10
        p.text(X, y, _("Game"), 9, fill=DIM)
        y = self.pills(p, X, y + 18, X1 - X, [("HI3", "Hi3rd"), ("HSR", "Star Rail")], o["game"],
                       lambda v: (o.__setitem__("game", v), self.redraw_later()), "ngame", h=24) + 10
        p.text(X, y, _("Start from"), 9, fill=DIM)
        y += 18
        from videomaker import cardstep as cs
        try:
            gimp = [s for s in cs.templates() if not cs.is_json(s)]
        except Exception:
            gimp = []
        choices = [("blank", _("A blank card")), ("picture", _("A picture…"))] + [(f"gimp:{s}", s) for s in gimp]
        for val, lab in choices:
            if y + 26 > y1 - 50:
                break
            self.button(p, (X, y, X1, y + 24), lab, lambda v=val: (o.__setitem__("from", v), self.redraw_later()),
                        f"nfrom:{val}", on=o["from"] == val)
            y += 28
        self.button(p, (X, y + 6, X1, y + 34), _("Make it"), self.make_template, "nmake")

    def layout_card(self, p, x0, y0, x1, y1):
        p.glass((x0, y0, x1, y1), 20, tint=PANEL_TINT)
        X, X1 = x0 + 18, x1 - 18
        if not self.stem:
            p.text((x0 + x1) / 2, (y0 + y1) / 2, self.fit(_("Make a template with + New template."), 11, "", x1 - x0 - 30), 11, fill=DIM,
                   anchor="center")
            return
        # tool row (wraps onto more rows when the panel is narrow)
        bx, ty = X, y0 + 14
        for label, fn, key, ok in ((_("+ Picture slot"), lambda: self.add_layer("slot"), "add-slot", True),
                                   (_("+ Text"), lambda: self.add_layer("text"), "add-text", True),
                                   (_("+ Image…"), lambda: self.add_layer("image"), "add-image", True),
                                   (_("Undo"), self.do_undo, "undo", bool(self.undo)),
                                   (_("Redo"), self.do_redo, "redo", bool(self.redo))):
            bw = p.tw(label, 9, "semi") + 26
            if bx > X and bx + bw > X1:
                bx, ty = X, ty + 32
            self.button(p, (bx, ty, bx + bw, ty + 26), label, fn, key, enabled=ok)
            bx += bw + 6
        cap = _("preview pictures")
        cluster = p.tw(cap, 8) + 58 + 12
        if bx > X and bx + cluster > X1:                 # the arrows and their caption on a row of their own
            bx, ty = X, ty + 32
        self.icon_btn(p, X1 - 40, ty + 13, "", lambda: (setattr(self, "sample", self.sample - 1),
                                                        self.redraw_later()), "sample-prev")
        self.icon_btn(p, X1 - 10, ty + 13, "", lambda: (setattr(self, "sample", self.sample + 1),
                                                        self.redraw_later()), "sample-next")
        p.text(X1 - 58, ty + 13, cap, 8, fill=FAINT, anchor="e")
        # the card
        cx0, cy0, cx1, cy1 = X, ty + 40, X1, y1 - 16
        W, H = self.card_size()
        s = min((cx1 - cx0) / W, (cy1 - cy0) / H)
        ox, oy = cx0 + ((cx1 - cx0) - W * s) / 2, cy0 + ((cy1 - cy0) - H * s) / 2
        self.ed_scale, self.ed_origin = s, (ox, oy)
        im = self.preview(p.K(W * s), p.K(H * s))
        if im is not None:
            p.paste(im, ox, oy)
        else:
            p.text(ox + W * s / 2, oy + H * s / 2, _("Drawing the preview…"), 10, fill=DIM, anchor="center")
        area = (ox - HANDLE - 4, oy - HANDLE - 4, ox + W * s + HANDLE + 4, oy + H * s + HANDLE + 4)
        self.drags.append((area, BoxDrag(self, area)))
        k = self.k
        sel = self.sel
        boxes = []
        cx0_, cy0_, cx1_, cy1_ = ox, oy, ox + W * s, oy + H * s
        for l in self.layers():
            if "box" not in l or l.get("hidden"):
                continue
            if l.get("type") == "shape" and l["id"] != sel:      # drawn shapes (panels, glows): framed when selected
                continue
            a, b, c, d = self.to_page(l["box"])                  # kept on the card (glows reach past it)
            boxes.append((l["id"], l.get("type"), (max(a, cx0_), max(b, cy0_), min(c, cx1_), min(d, cy1_))))

        def draw(cv):
            for lid, kind, (a, b, c, d) in boxes:
                if lid == sel:
                    continue
                col = {"slot": "#b388ff", "text": "#4fd2ff", "image": "#8f88b8", "shape": "#6d6799"}.get(kind, "#ffffff")
                cv.create_rectangle(a * k, b * k, c * k, d * k, outline=col, dash=(3, 3), tags=("t",))
            for lid, kind, (a, b, c, d) in boxes:
                if lid != sel:
                    continue
                cv.create_rectangle(a * k, b * k, c * k, d * k, outline="#ffd84a", width=max(2, round(2 * k)),
                                    tags=("t",))
                for hx, hy in ((a, b), (c, b), (a, d), (c, d)):
                    r = HANDLE * k / 2
                    cv.create_rectangle(hx * k - r, hy * k - r, hx * k + r, hy * k + r, fill="#ffd84a",
                                        outline="#1c1838", tags=("t",))
                cv.create_text(a * k + 4, b * k - 4, anchor="sw", fill="#ffd84a", font=("Segoe UI", 9),
                               text=lid, tags=("t",))
        p.ops.append(draw)

    def layer_list(self, p, X, y0, X1, y1):
        """The layers, top first (click: select; up / down, eye, remove); its own wheel scroll."""
        if not self.stem:
            return
        p.text(X, y0 + 8, self.fit(_("LAYERS  (top first)"), 10, "semi", X1 - X), 10, "semi", fill=GOLD_HEX, anchor="w")
        top = y0 + 24
        rows = [(None, "")] + [(l["id"], l.get("type", "")) for l in reversed(self.layers())]
        fits = max(1, int((y1 - 22 - top) // 26))
        self.lscroll = max(0, min(self.lscroll, len(rows) - fits))
        y = top
        for lid, kind in rows[self.lscroll:self.lscroll + fits]:
            on = self.sel == lid
            b = (X - 6, y, X1 + 6, y + 24)
            if on:
                p.pill(b, (255, 255, 255, 40), False)
            hidden = lid and (self.layer(lid) or {}).get("hidden")
            icon = {"slot": "\ue8b9", "text": "\ue8d2", "image": "\ueb9f", "shape": "\ue7f8"}.get(kind, "\ue713")
            p.icon(X + 7, y + 12, icon, 8, FAINT if hidden else WHITE if on else DIM)
            name = lid or _("The template itself")
            nw = X1 - X - 22 - (82 if lid else 0)
            p.text(X + 20, y + 12, self.fit(name, 9, "semi" if on else "", nw), 9, "semi" if on else "",
                   fill=FAINT if hidden else WHITE if on else DIM, anchor="w")
            self.hits.append(((X - 6, y, X + 20 + nw, y + 24), lambda i=lid: self.ed_click(i), f"layer:{lid}"))
            if lid:
                self.icon_btn(p, X1 - 66, y + 12, "\ue70e", lambda i=lid: self.move_layer(i, 1), f"lup:{lid}")
                self.icon_btn(p, X1 - 46, y + 12, "\ue70d", lambda i=lid: self.move_layer(i, -1), f"ldn:{lid}")
                self.icon_btn(p, X1 - 25, y + 12, "\ue7b3" if not hidden else "\ued1a",
                              lambda i=lid, h=hidden: self.set(i, "hidden", None if h else True), f"lhide:{lid}")
                self.icon_btn(p, X1 - 4, y + 12, "\ue711", lambda i=lid: self.remove_layer(i), f"lrm:{lid}")
            y += 26
        if len(rows) > fits:
            p.text(X1, y1 - 4, self.fit(_("wheel: more ({a}-{b} of {n})").format(
                a=self.lscroll + 1, b=min(len(rows), self.lscroll + fits), n=len(rows)), 8, "", X1 - X), 8, fill=FAINT,
                   anchor="se")

    # -- right: the selected layer's settings (or the template's)
    def layout_side(self, p, x0, y0, x1, y1):
        p.glass((x0, y0, x1, y1), 20, tint=PANEL_TINT)
        if not self.stem:
            return
        X, X1 = x0 + 20, x1 - 20
        top = y0 + 14
        y = top - self.rscroll
        vis = lambda yy, hh=28: yy >= top - 2 and yy + hh <= y1 - 22
        sel = self.layer(self.sel)
        if sel is None:
            y = self.template_settings(p, X, y, X1, vis)
        else:
            y = self.layer_settings(p, X, y, X1, sel, vis)
        bottom = y + self.rscroll
        self.rscroll = min(self.rscroll, max(0, bottom - (y1 - 30)))
        if bottom > y1 - 22:
            p.text(X1, y1 - 6, _("mouse wheel: more"), 8, fill=FAINT, anchor="se")

    def label(self, p, X, y, text, vis, X1=None):
        if vis(y, 20):
            p.text(X, y + 4, self.fit(text, 9, "semi", (X1 or X + 350) - X), 9, "semi", fill=DIM)
        return y + 22

    def field(self, p, X, y, X1, label, key, value, apply, vis, w=None):
        if vis(y):
            p.text(X, y + 13, self.fit(label, 9, "", 88), 9, fill=DIM, anchor="w")
            self.entry(key, (X + 92, y, (X + 92 + w) if w else X1, y + 26), value, apply)
        return y + 32

    def pill_row(self, p, X, y, X1, label, options, current, fn, key, vis):
        if vis(y, 26):
            p.text(X, y + 13, self.fit(label, 9, "", 88), 9, fill=DIM, anchor="w")
            self.pills(p, X + 92, y, X1 - X - 92, options, current, fn, key, h=24)
        return y + 30

    def slider_row(self, p, X, y, X1, label, key, value, lo, hi, step, apply, vis, default=None):
        if vis(y, 22):
            return self.slider(p, X, y, X1 - X, label, key, value, lo, hi, step, apply, default)
        return y + 30

    def num(self, text, lo=None):
        v = float(text)
        return max(lo, v) if lo is not None else v

    def template_settings(self, p, X, y, X1, vis) -> float:
        t = self.t
        y = self.label(p, X, y, _("TEMPLATE"), vis)
        y = self.field(p, X, y, X1, _("Title"), "t:title", t.get("title", ""), lambda v: self.set(None, "title", v.strip()),
                       vis)
        y = self.pill_row(p, X, y, X1, _("Game"), [("HI3", "Hi3rd"), ("HSR", "Star Rail")], t.get("game", ""),
                          lambda v: self.set(None, "game", v), "t-game", vis)
        y = self.label(p, X, y + 2, _("Used for (the Card step of this mode's runs)"), vis)
        for i in range(0, len(PRESETS), 3):
            if vis(y, 26):
                self.pills(p, X, y, X1 - X, PRESETS[i:i + 3], t.get("preset", ""),
                           lambda v: self.set(None, "preset", v), f"t-preset:{i}", h=24)
            y += 28
        y += 4
        W, H = self.card_size()
        y = self.field(p, X, y, X1, _("Width"), "t:w", str(W),
                       lambda v: self.set(None, "size", [int(self.num(v, 64)), H]), vis, w=80)
        y = self.field(p, X, y, X1, _("Height"), "t:h", str(H),
                       lambda v: self.set(None, "size", [W, int(self.num(v, 64))]), vis, w=80)
        y = self.colour(p, X, y, X1 - X, _("Background"), "t:bg", t.get("background", "#000000"),
                        lambda c: self.set(None, "background", c)) if vis(y) else y + 34
        out = t.setdefault("output", {})

        def set_out(k, v):
            out[k] = v
            self.write()
        y = self.label(p, X, y + 6, _("OUTPUT"), vis)
        y = self.field(p, X, y, X1, _("File name"), "t:oname", out.get("name", "{title}"),
                       lambda v: set_out("name", v.strip() or "{title}"), vis)
        ids = ", ".join("{" + l["id"] + "}" for l in self.layers() if l.get("type") in ("text", "slot") and not jt._fixed(l))
        note = _("Parts between _ ; {parts}.").format(parts="{title}, {date}" + (", " + ids if ids else ""))
        if vis(y, 30):
            p.text(X + 92, y - 4, note, 8, fill=FAINT, width=X1 - X - 92, lines=2)
        y += p.text_h(note, 8, "", X1 - X - 92, 2) + 4
        y = self.pill_row(p, X, y, X1, _("Numbered"), [(True, _("Yes  (_1, _2…)")), (False, _("No"))],
                          bool(out.get("numbered")), lambda v: set_out("numbered", v), "t-num", vis)
        y = self.pill_row(p, X, y, X1, _("Format"), [("png", "PNG"), ("jpg", "JPG")], out.get("format", "png"),
                          lambda v: set_out("format", v), "t-fmt", vis)
        y = self.pill_row(p, X, y, X1, _(".jpg copy"), [(True, _("Yes")), (False, _("No"))], bool(out.get("jpg_copy")),
                          lambda v: set_out("jpg_copy", v), "t-jpg", vis)
        y = self.pill_row(p, X, y, X1, _("Description"), [(True, _("Write the .txt")), (False, _("No"))],
                          bool(t.get("description")), lambda v: self.set(None, "description", v or None), "t-desc", vis)
        y += 8
        if vis(y):
            half = (X1 - X - 8) / 2
            self.button(p, (X, y, X + half, y + 28), _("Open folder"),
                        lambda: __import__("os").startfile(jt.folder(self.stem)), "t-open")
            self.button(p, (X1 - half, y, X1, y + 28), _("Recycle template"), self.recycle_template, "t-recycle")
        return y + 36

    def box_fields(self, p, X, y, X1, l, vis) -> float:
        b = list(l.get("box", [0, 0, 100, 100]))
        if vis(y):
            p.text(X, y + 13, _("Box"), 9, fill=DIM, anchor="w")
            cw = (X1 - X - 92 - 18) / 4
            for i, name in enumerate("xywh"):
                bx = X + 92 + i * (cw + 6)

                def put(v, i=i):
                    bb = list(self.layer(l["id"]).get("box", b))
                    bb[i] = round(self.num(v, 1 if i >= 2 else None))
                    self.set(l["id"], "box", bb)
                self.entry(f"box:{l['id']}:{i}", (bx, y, bx + cw, y + 26), str(round(b[i])), put)
        y += 30
        if vis(y, 20):
            p.text(X + 92, y - 2, self.fit(_("x, y, width, height (card px)"), 8, "", X1 - X - 92), 8, fill=FAINT)
        return y + 18

    def layer_settings(self, p, X, y, X1, l, vis) -> float:
        lid, kind = l["id"], l.get("type")
        y = self.label(p, X, y, {"slot": _("PICTURE SLOT"), "text": _("TEXT"), "image": _("IMAGE"), "shape": _("SHAPE")}.get(kind, _("LAYER")), vis)
        y = self.field(p, X, y, X1, _("Id"), f"id:{lid}", lid, lambda v: self.rename_layer(lid, v), vis)
        if kind in ("slot", "text"):
            y = self.field(p, X, y, X1, _("Label"), f"lab:{lid}", l.get("label", ""),
                           lambda v: self.set(lid, "label", v.strip()), vis)
        y = self.box_fields(p, X, y, X1, l, vis)
        if kind == "slot":
            y = self.slot_settings(p, X, y, X1, l, vis)
        elif kind == "text":
            y = self.text_settings(p, X, y, X1, l, vis)
        elif kind == "shape":
            y = self.shape_settings(p, X, y, X1, l, vis)
        elif kind == "image":
            y = self.pill_row(p, X, y, X1, _("Fit"), [("cover", _("Cover")), ("contain", _("Fit in")), ("stretch", _("Stretch"))],
                              l.get("fit", "cover"), lambda v: self.set(lid, "fit", v), f"fit:{lid}", vis)
            if vis(y):
                p.text(X, y + 13, _("File"), 9, fill=DIM, anchor="w")
                p.text(X + 92, y + 13, self.fit(l.get("file", ""), 9, "", X1 - X - 92 - 90), 9, fill=WHITE, anchor="w")

                def replace():
                    f = filedialog.askopenfilename(parent=self, title=_("Picture"),
                                                   filetypes=[(_("Pictures"), "*.png *.jpg *.jpeg *.webp")])
                    if f:
                        self.set(lid, "file", self.copy_in(Path(f)))
                self.button(p, (X1 - 84, y + 1, X1, y + 25), _("Replace…"), replace, f"rep:{lid}")
            y += 32
        y = self.slider_row(p, X, y, X1, _("Opacity"), f"op:{lid}", float(l.get("opacity", 1)), 0, 1, 0.01,
                            lambda v: self.set(lid, "opacity", None if v >= 1 else round(v, 2)), vis, 1)
        return y

    def shape_settings(self, p, X, y, X1, l, vis) -> float:
        """A drawn shape (panel, bar, glow…): its colour, corners, frosting and soft edge. Gradients, outlines and
        shadows are kept as they are (docs/template-format.md)."""
        lid = l["id"]
        if l.get("gradient"):
            note = _("Filled with a gradient: its colours are in template.json (Open folder).")
            hh = p.text_h(note, 8, "", X1 - X - 92, 2)
            if vis(y, hh):
                p.text(X + 92, y, note, 8, fill=FAINT, width=X1 - X - 92, lines=2)
            y += hh + 6
        else:
            y = self.colour(p, X, y, X1 - X, _("Colour"), f"fill:{lid}", l.get("fill", "#ffffff"),
                            lambda c: self.set(lid, "fill", c)) if vis(y) else y + 34
        if l.get("shape", "rect") == "rect":
            y = self.slider_row(p, X, y, X1, _("Corners"), f"rad:{lid}", float(l.get("radius", 0)), 0, 200, 1,
                                lambda v: self.set(lid, "radius", int(v) or None), vis, 0)
        y = self.slider_row(p, X, y, X1, _("Frosted"), f"blur:{lid}", float(l.get("blur", 0)), 0, 60, 1,
                            lambda v: self.set(lid, "blur", int(v) or None), vis, 0)
        y = self.slider_row(p, X, y, X1, _("Soft edge"), f"soft:{lid}", float(l.get("soft", 0)), 0, 300, 1,
                            lambda v: self.set(lid, "soft", int(v) or None), vis, 0)
        return y

    def slot_settings(self, p, X, y, X1, l, vis) -> float:
        from Template_Generator import filters
        lid = l["id"]
        y = self.label(p, X, y + 4, _("Kind (which Library pictures)"), vis)
        if vis(y, 54):
            self.pills(p, X, y, X1 - X, [(k, k) for k in KINDS[:4]], l.get("kind", "character"),
                       lambda v: self.set(lid, "kind", v), f"kind:{lid}", h=24)
            self.pills(p, X, y + 28, X1 - X, [(k, k) for k in KINDS[4:]], l.get("kind", "character"),
                       lambda v: self.set(lid, "kind", v), f"kind2:{lid}", h=24)
        y += 62
        y = self.pill_row(p, X, y, X1, _("Fit"), [("cover", _("Fill the box")), ("contain", _("Fit in it"))],
                          l.get("fit", "cover"), lambda v: self.set(lid, "fit", v), f"fit:{lid}", vis)
        ax, ay = l.get("align", [0.5, 0.5])
        y = self.pill_row(p, X, y, X1, _("Across"), [(0.0, _("Left")), (0.5, _("Center")), (1.0, _("Right"))], ax,
                          lambda v: self.set(lid, "align", [v, ay]), f"ax:{lid}", vis)
        y = self.pill_row(p, X, y, X1, _("Down"), [(0.0, _("Top")), (0.5, _("Middle")), (1.0, _("Bottom"))], ay,
                          lambda v: self.set(lid, "align", [ax, v]), f"ay:{lid}", vis)
        y = self.pill_row(p, X, y, X1, _("Cut to box"), [(True, _("Yes")), (False, _("No"))], l.get("clip", True),
                          lambda v: self.set(lid, "clip", None if v else False), f"clip:{lid}", vis)
        looks = [n for n, v in filters.load().get("looks", {}).items() if not n.startswith("_") and isinstance(v, dict)]
        y = self.label(p, X, y + 2, _("Look (Looks mode)"), vis)
        opts = [("", _("None"))] + [(n, n) for n in looks]
        for i in range(0, len(opts), 3):
            if vis(y, 26):
                self.pills(p, X, y, X1 - X, opts[i:i + 3], l.get("look", ""), lambda v: self.set(lid, "look", v),
                           f"look:{lid}:{i}", h=24)
            y += 28
        texts = [x["id"] for x in jt.layers(self.t, "text")]
        y = self.label(p, X, y + 4, _("Its name goes into the text"), vis)
        opts = [("", "—")] + [(i, i) for i in texts]
        for i in range(0, len(opts), 3):
            if vis(y, 26):
                self.pills(p, X, y, X1 - X, opts[i:i + 3], l.get("name_to", ""),
                           lambda v: self.set(lid, "name_to", v), f"nto:{lid}:{i}", h=24)
            y += 28
        y = self.field(p, X, y + 4, X1, _("Row"), f"row:{lid}", l.get("row", ""),
                       lambda v: self.set(lid, "row", v.strip()), vis)
        hint = _("slots with the same row sit side by side on the Card page")
        hh = p.text_h(hint, 8, "", X1 - X - 92, 2)
        if vis(y, hh):
            p.text(X + 92, y - 4, hint, 8, fill=FAINT, width=X1 - X - 92, lines=2)
        y += hh
        y = self.pill_row(p, X, y, X1, _("Required"), [(True, _("Yes")), (False, _("No"))], bool(l.get("required")),
                          lambda v: self.set(lid, "required", v or None), f"req:{lid}", vis)
        return y

    def text_settings(self, p, X, y, X1, l, vis) -> float:
        lid = l["id"]
        y = self.field(p, X, y, X1, _("Default text"), f"txt:{lid}", l.get("text", "").replace("\n", " / "),
                       lambda v: self.set(lid, "text", v.replace(" / ", "\n")), vis)
        y = self.field(p, X, y, X1, _("Font"), f"font:{lid}", l.get("font", ""), lambda v: self.set(lid, "font", v.strip()),
                       vis)
        found = jt.find_font(l.get("font", ""))[0] if l.get("font") else None
        if vis(y, 20):
            p.text(X + 92, y - 4, self.fit(_("installed ✓") if found else _("not found: Bahnschrift is used"), 8, "", X1 - X - 92), 8,
                   fill=FAINT if found else GOLD_HEX)
        y += 16
        for i in range(0, len(FONTS), 3):
            if vis(y, 26):
                self.pills(p, X + 92, y, X1 - X - 92, [(f, FONT_LABELS.get(f, f)) for f in FONTS[i:i + 3]], l.get("font", ""),
                           lambda v: self.set(lid, "font", v), f"fonts:{lid}:{i}", h=24)
            y += 28
        y = self.slider_row(p, X, y + 2, X1, _("Size"), f"size:{lid}", float(l.get("size", 48)), 8, 300, 1,
                            lambda v: self.set(lid, "size", int(v)), vis, 48)
        y = self.colour(p, X, y, X1 - X, _("Colour"), f"col:{lid}", l.get("color", "#ffffff"),
                        lambda c: self.set(lid, "color", c)) if vis(y) else y + 34
        y = self.pill_row(p, X, y, X1, _("Across"), [("left", _("Left")), ("center", _("Center")), ("right", _("Right"))],
                          l.get("align", "center"), lambda v: self.set(lid, "align", v), f"ta:{lid}", vis)
        y = self.pill_row(p, X, y, X1, _("Down"), [("top", _("Top")), ("middle", _("Middle")), ("bottom", _("Bottom"))],
                          l.get("valign", "middle"), lambda v: self.set(lid, "valign", v), f"tv:{lid}", vis)
        y = self.slider_row(p, X, y, X1, _("Lines"), f"lines:{lid}", float(l.get("lines", 1)), 1, 6, 1,
                            lambda v: self.set(lid, "lines", int(v)), vis, 1)
        y = self.pill_row(p, X, y, X1, _("Capitals"), [(True, _("ALL CAPS")), (False, _("As typed"))], bool(l.get("upper")),
                          lambda v: self.set(lid, "upper", v or None), f"up:{lid}", vis)
        st = l.get("stroke") or {}

        def set_stroke(k, v):
            s = dict(self.layer(lid).get("stroke") or {"width": 0, "color": "#000000"})
            s[k] = v
            self.set(lid, "stroke", s if s.get("width") else None)
        y = self.slider_row(p, X, y, X1, _("Outline"), f"sw:{lid}", float(st.get("width", 0)), 0, 20, 1,
                            lambda v: set_stroke("width", int(v)), vis, 0)
        if st.get("width"):
            y = self.colour(p, X, y, X1 - X, _("Outline col."), f"scol:{lid}", st.get("color", "#000000"),
                            lambda c: set_stroke("color", c)) if vis(y) else y + 34
        sh = l.get("shadow") if isinstance(l.get("shadow"), dict) else None
        y = self.pill_row(p, X, y, X1, _("Shadow"), [(True, _("On")), (False, _("Off"))], bool(sh),
                          lambda v: self.set(lid, "shadow", {"x": 4, "y": 6, "radius": 0, "grow_radius": 0,
                                                              "color": "black", "opacity": 0.85} if v else None),
                          f"sh:{lid}", vis)
        if sh:
            def set_sh(k, v):
                s = dict(self.layer(lid).get("shadow") or {})
                s[k] = v
                self.set(lid, "shadow", s)
            for key, lab, lo, hi, step in (("x", _("Shadow →"), -40, 40, 1), ("y", _("Shadow ↓"), -40, 40, 1),
                                           ("radius", _("Blur"), 0, 30, 0.5), ("opacity", _("Opacity"), 0, 1, 0.01)):
                y = self.slider_row(p, X, y, X1, lab, f"sh{key}:{lid}", float(sh.get(key, 0)), lo, hi, step,
                                    lambda v, key=key: set_sh(key, v), vis)
        slots = [s["id"] for s in jt.layers(self.t, "slot")]
        y = self.label(p, X, y + 4, _("Typed on the Card page under"), vis)
        opts = [("", _("the row below"))] + [(s, s) for s in slots]
        for i in range(0, len(opts), 3):
            if vis(y, 26):
                self.pills(p, X, y, X1 - X, opts[i:i + 3], l.get("column", ""), lambda v: self.set(lid, "column", v),
                           f"tcol:{lid}:{i}", h=24)
            y += 28
        y = self.pill_row(p, X, y + 4, X1, _("Required"), [(True, _("Yes")), (False, _("No"))], bool(l.get("required")),
                          lambda v: self.set(lid, "required", v or None), f"treq:{lid}", vis)
        return y
