"""Card Maker: the Honkai Studio page (was a web page served by PowerShell, opened in Edge).

Left: the card as it will be exported, with the characters of the loaded showcase above it (click one, or
Left / Right). Drag the art in the preview to move it, wheel over it to zoom. Right: the build editor
(Character, Light cone, Relics, Card). Top right: My HoYoLAB, Open… (saved showcases, builds, JSON files),
New build, Save build. The yellow button exports the PNG (2x, 1440p or 4K wide) into the output folder;
Exports (left bar) shows them.
"""
from __future__ import annotations

import copy
import json
import os
import queue
import re
import threading
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

from PIL import Image, ImageTk

from bgremover.look import (DIM, FAINT, GOLD, GOLD_HEX, SIDE_W, SIDEBAR, UI, UI_SEMI, WHITE, YELLOW, YELLOW_HEX,
                            YELLOW_HI, YELLOW_INK, Paint, backdrop, fit_picture, glass, rr_mask, ribbon_band, wallpaper, wall_key)
from studio.canvaspage import CanvasPage, ScrollDrag
from studio.i18n import _, N_, ngettext
from studio.jobs import Job
from studio.switcher import draw_switch

from . import data as D
from . import download as DL
from . import hoyolab as H
from . import render as R

APP_DIR = D.APP_DIR
SETTINGS_FILE = APP_DIR / "user_settings.json"
STEPS = [("card", N_("Card"), ""), ("done", N_("Exports"), "")]
TABS = [("char", N_("Character")), ("lc", N_("Light cone")), ("relics", N_("Relics")), ("card", N_("Card"))]
EXPORTS = [("2", "2×"), ("2560", "1440p"), ("3840", "4K")]
RED = "#ff8f8f"
GREEN = "#8fd18f"
ED_W = 452                                  # editor panel width
# relic slot names (the game's English ones are in data.SLOT_NAMES): shown translated, in full and short
SLOT_FULL = {"HEAD": N_("Head"), "HAND": N_("Hands"), "BODY": N_("Body"), "FOOT": N_("Feet"),
             "NECK": N_("Planar Sphere"), "OBJECT": N_("Link Rope")}
SLOT_SHORT = {"HEAD": N_("Head"), "HAND": N_("Hands"), "BODY": N_("Body"), "FOOT": N_("Feet"),
              "NECK": N_("Planar"), "OBJECT": N_("Link")}


def short_path(p) -> str:
    parts = Path(p).parts
    return str(p) if len(parts) <= 3 else "…\\" + "\\".join(parts[-2:])


class CardMaker(CanvasPage, tk.Frame):
    """Card Maker mode of Honkai Studio (studio.shell)."""

    def __init__(self, master):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.cfg = self.read_cfg()
        self.db: D.DB | None = None                  # None until the game data is there (see start_data / setup page)
        self.build: dict | None = None
        self.meta = {"nickname": "", "uid": ""}
        self.opts = {"showPlayer": True, "zoom": 1, "offX": 0, "offY": 0, "subtitle": "", "rollCounts": True,
                     "style": "showcase", "exportWidth": "2560"}
        self.dl: dict | None = None                  # the game data download page: {"state": "ask" | "run" | "err", …}
        self.showcase: list = []                     # characters of the loaded HoYoLAB / Enka profile
        self.show_kind = ""                          # "hoyolab" | "enka"
        self.show_index = 0
        self.page, self.tab = "card", "char"
        self.slot = 0                                # relic slot shown in the Relics tab
        self.picker: dict | None = None              # {"kind": "char" | "lc" | "set" | "open", "q": "", "scroll": 0}
        self.message = ""                            # empty = the first-run hint (translated where drawn)
        self.busy = ""                               # "Fetching…" / "Exporting…"
        self.hits: list = []
        self.hover_key = None
        self.keys = [("<Escape>", lambda e: self.escape()), ("<Control-s>", lambda e: self.db and self.save_build()),
                     ("<Control-e>", lambda e: self.db and self.export()),
                     ("<Control-o>", lambda e: self.db and self.open_picker("open")),
                     ("<Left>", lambda e: self.step_roster(-1, e)), ("<Right>", lambda e: self.step_roster(1, e)),
                     ("<F5>", lambda e: self.redraw())]
        self.calls: queue.Queue = queue.Queue()
        self.entries: dict[str, tuple[tk.Entry, callable]] = {}
        self.widgets: list = []
        self.ed_scroll = 0.0
        self.ed_box = None
        self.roster_scroll = 0
        self.res_scroll = 0
        self.prev_box = None                         # where the card is drawn (pixels) and its scale
        self.drag = None
        self._card = None                            # (key, image)
        self._photo = None
        self._base = None
        self._wall = wallpaper()
        self._fonts: dict = {}
        self._job = None
        self._res_thumbs: dict = {}

        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<B1-Motion>", self.on_drag)
        self.cv.bind("<ButtonRelease-1>", self.on_release)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.init_canvas_page()
        self.after(100, self.poll)
        if DL.is_ready() or DL.is_git_checkout():
            self.start_data()
        else:                                         # first use: the game data isn't downloaded yet
            self.page, self.dl = "setup", {"state": "ask"}

    def start_data(self):
        """Loads the game data and the last build (raises if a game file is missing or damaged)."""
        self.db = D.DB(self.cfg.get("lang", "en"))
        last = self.cfg.get("last") or {}
        self.build = last.get("build") if (last.get("build") or {}).get("charId") in self.db.characters else None
        self.meta = last.get("meta") or {"nickname": "", "uid": ""}
        self.opts.update({k: v for k, v in (last.get("options") or {}).items() if k in self.opts})
        src = self.cfg.get("source")
        if src:                                       # the profile loaded last time (its roster)
            self.after(50, lambda: self.load_saved(src.get("kind"), src.get("name"), keep_build=True))

    # ------------------------------------------------------------ settings
    def read_cfg(self) -> dict:
        try:
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save(self):
        if self.db is None:                           # still on the download page: nothing of ours to save
            return
        self.commit_entries()
        self.cfg["last"] = {"build": self.build, "meta": self.meta, "options": self.opts}
        self.cfg["lang"] = self.db.lang
        try:
            SETTINGS_FILE.write_text(json.dumps(self.cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def on_hide(self):
        self.save()

    def out_dir(self) -> Path:
        return Path(self.cfg.get("out_dir") or APP_DIR / "output")

    # ------------------------------------------------------------ loading
    def say(self, msg, kind=""):
        self.message = msg
        self.msg_kind = kind
        self.redraw_later()

    def set_build(self, b: dict | None, reset_art=True):
        self.build = b
        if reset_art:
            self.opts.update(zoom=1, offX=0, offY=0)
        self.slot = 0
        self.picker = None
        self.redraw_later()

    def pick_showcase(self, i: int):
        if not self.showcase:
            return
        i = max(0, min(i, len(self.showcase) - 1))
        self.show_index = i
        av = self.showcase[i]
        try:
            b = D.build_from_enka(self.db, av) if "avatarId" in av else D.build_from_hoyolab(self.db, av)
        except Exception as e:
            return self.say(_("Could not read this character: {error}").format(error=e), "err")
        self.set_build(b)

    def load_profile(self, kind: str, j: dict, uid: str, note: str, nickname: str = ""):
        if kind == "enka":
            d = j.get("detailInfo")
            if not d:
                raise ValueError(j.get("error") or _("this file has no detailInfo"))
            self.showcase = list(d.get("avatarDetailList") or [])
            self.meta = {"nickname": d.get("nickname", ""), "uid": str(d.get("uid") or j.get("uid") or uid or "")}
            n = len(self.showcase)
            msg = _("{source}: {count}, {note}.").format(
                source=f"{self.meta['nickname']} (UID {self.meta['uid']})",
                count=ngettext("{n} character", "{n} characters", n).format(n=n), note=note)
        else:
            lst = (j.get("data") or {}).get("avatar_list")
            if lst is None:
                raise ValueError(j.get("error") or j.get("message") or _("this file has no avatar_list"))
            self.showcase = lst
            keep = self.meta.get("nickname", "") if self.meta.get("uid") == str(uid) else ""
            self.meta = {"nickname": nickname or keep, "uid": str(uid or self.meta.get("uid", ""))}
            n = len(self.showcase)
            msg = _("{source}: {count}, {note}.").format(
                source=f"HoYoLAB (UID {uid})" if uid else "HoYoLAB",
                count=ngettext("{n} character", "{n} characters", n).format(n=n), note=note)
            msg += " " + _("The card shows the game's own stats until you edit the build.")
        self.show_kind = kind
        self.roster_scroll = 0
        self.say(msg, "ok")

    def load_saved(self, kind: str, name: str, keep_build=False):
        folder = H.HOYO_DIR if kind == "hoyolab" else H.ENKA_DIR if kind == "enka" else H.BUILD_DIR
        f = folder / f"{name}.json"
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            return self.say(_("Could not open {name}: {error}").format(name=f.name, error=e), "err")
        if kind == "build":
            self.apply_snapshot(j)
            return self.say(_("Opened the build “{name}”.").format(name=name), "ok")
        try:
            self.load_profile(kind, j, name, _("saved copy"))
        except ValueError as e:
            return self.say(_("Could not read {name}: {error}").format(name=f.name, error=e), "err")
        self.cfg["source"] = {"kind": kind, "name": name}
        if keep_build and self.build:
            ids = [str(a.get("avatarId", a.get("id"))) for a in self.showcase]
            self.show_index = ids.index(self.build["charId"]) if self.build["charId"] in ids else -1
            self.redraw_later()
        else:
            self.pick_showcase(0)

    def apply_snapshot(self, s: dict):
        self.build = s.get("build")
        self.meta = s.get("meta") or self.meta
        self.opts.update({k: v for k, v in (s.get("options") or {}).items() if k in self.opts})
        self.showcase, self.show_kind = [], ""
        self.cfg.pop("source", None)
        self.picker = None
        self.redraw_later()

    def snapshot(self) -> dict:
        return {"app": "card-maker-hsr", "version": 1, "build": self.build, "meta": self.meta, "options": self.opts}

    # ------------------------------------------------------------ actions
    def hoyolab(self):
        if self.busy:
            return
        if not H.has_login():
            return self.say(_("No HoYoLAB login saved yet: run set-hoyolab-login.bat in the Card_Maker folder, then try again."),
                            "err")
        self.commit_entries()
        uid = str(self.cfg.get("uid") or "").strip()
        self.busy = _("Looking up your Star Rail account on HoYoLAB…")
        self.redraw_later()

        def work():
            nonlocal uid
            nickname, err = "", ""
            try:
                lst = H.roles()
                acc = next((x for x in lst if x.get("game_uid") == uid), None) or (lst[0] if lst and not uid else None)
                if acc:
                    uid, nickname = acc["game_uid"], acc.get("nickname", "")
            except Exception:
                pass                                   # offline: the UID typed and the saved copy
            try:
                if not uid:
                    raise H.HoyoError(_("no Star Rail account found for this login; type your UID in Open… and retry"))
                self.calls.put(lambda: setattr(self, "busy", _("Fetching your characters from HoYoLAB…")))
                j, note = H.avatars(uid)
            except Exception as e:
                err = str(e)
            if err:
                self.calls.put(lambda: (setattr(self, "busy", ""), self.say(_("HoYoLAB failed: {error}").format(error=err), "err")))
            else:
                def done():
                    self.busy = ""
                    self.cfg["uid"] = uid
                    self.cfg["source"] = {"kind": "hoyolab", "name": uid}
                    try:
                        self.load_profile("hoyolab", j, uid, note, nickname)
                        cur = self.build and self.build.get("charId")
                        ids = [str(a.get("id")) for a in self.showcase]
                        self.pick_showcase(ids.index(cur) if cur in ids else 0)
                    except ValueError as e:
                        self.say(_("HoYoLAB failed: {error}").format(error=e), "err")
                self.calls.put(done)
        threading.Thread(target=work, daemon=True).start()

    def new_build(self):
        first = (self.build or {}).get("charId") or self.db.sorted("characters")[0]["id"]
        self.showcase, self.show_kind = [], ""
        self.cfg.pop("source", None)
        self.set_build(D.blank_build(self.db, first))
        self.tab = "char"
        self.say(_("New build: pick the character, light cone and relics on the right."))

    def save_build(self):
        if not self.build:
            return
        self.commit_entries()
        ch = self.db.characters.get(self.build["charId"], {})
        suggested = re.sub(r"[^\w\- ]", "", f"{ch.get('name', self.build['charId'])} {self.meta.get('nickname', '')}").strip()
        name = simpledialog.askstring(_("Save build"), _("Build name (letters, digits, spaces, - and _):"),
                                      initialvalue=suggested, parent=self)
        if not name:
            return
        if not re.fullmatch(r"[\w\- ]{1,60}", name):
            return self.say(_("Invalid name: letters, digits, spaces, - and _ only."), "err")
        H.BUILD_DIR.mkdir(parents=True, exist_ok=True)
        (H.BUILD_DIR / f"{name}.json").write_text(json.dumps(self.snapshot(), indent=2, ensure_ascii=False),
                                                  encoding="utf-8")
        self.say(_("Saved “{name}” in saves\\builds.").format(name=name), "ok")

    def delete_build(self, name: str):
        if messagebox.askyesno(_("Card Maker"), _("Delete the saved build “{name}”?").format(name=name), parent=self):
            try:
                (H.BUILD_DIR / f"{name}.json").unlink()
                self.say(_("Deleted “{name}”.").format(name=name), "ok")
            except OSError as e:
                self.say(_("Could not delete it: {error}").format(error=e), "err")

    def import_json(self):
        f = filedialog.askopenfilename(parent=self, title=_("Load a build or an Enka / HoYoLAB file"),
                                       filetypes=[("JSON", "*.json")])
        if not f:
            return
        try:
            j = json.loads(Path(f).read_text(encoding="utf-8"))
            if j.get("detailInfo"):
                self.load_profile("enka", j, "", _("file {name}").format(name=Path(f).name))
                self.pick_showcase(0)
            elif (j.get("data") or {}).get("avatar_list"):
                self.load_profile("hoyolab", j, "", _("file {name}").format(name=Path(f).name))
                self.pick_showcase(0)
            elif j.get("build"):
                self.apply_snapshot(j)
                self.say(_("Opened {name}.").format(name=Path(f).name), "ok")
            else:
                raise ValueError(_("not a build or Enka file"))
        except Exception as e:
            self.say(_("Could not read the file: {error}").format(error=e), "err")

    def export_json(self):
        if not self.build:
            return
        tag = self.db.characters.get(self.build["charId"], {}).get("tag", "build")
        f = filedialog.asksaveasfilename(parent=self, title=_("Save the build as a JSON file"), defaultextension=".json",
                                         initialfile=f"{tag}.json", filetypes=[("JSON", "*.json")])
        if f:
            Path(f).write_text(json.dumps(self.snapshot(), indent=2, ensure_ascii=False), encoding="utf-8")
            self.say(_("Saved {name}.").format(name=Path(f).name), "ok")

    def export(self):
        if not self.build or self.busy:
            return
        self.commit_entries()
        b, meta, o = copy.deepcopy(self.build), dict(self.meta), dict(self.opts)
        W = R.SIZES.get(o["style"], R.SIZES["showcase"])[0]
        ew = float(o.get("exportWidth") or 2)
        scale = ew if ew <= 4 else ew / W
        tag = self.db.characters.get(b["charId"], {}).get("tag", "card")
        out = self.out_dir()
        self.busy = _("Exporting the PNG…")
        self.redraw_later()
        db = self.db

        def work():
            try:
                out.mkdir(parents=True, exist_ok=True)
                f = out / f"{tag}-card.png"
                n = 2
                while f.exists():
                    f = out / f"{tag}-card-{n}.png"
                    n += 1
                im = R.render(db, b, meta, o, scale)
                im.save(f, optimize=False)
                self.calls.put(lambda: (setattr(self, "busy", ""), self._res_thumbs.clear(),
                                        self.say(_("Exported {name} ({w} × {h}) in {folder}.").format(
                                            name=f.name, w=im.width, h=im.height, folder=short_path(out)), "ok")))
            except Exception as e:
                err = _("PNG export failed: {error}").format(error=e)
                self.calls.put(lambda: (setattr(self, "busy", ""), self.say(err, "err")))
        threading.Thread(target=work, daemon=True).start()

    def choose_out(self):
        f = filedialog.askdirectory(parent=self, initialdir=str(self.out_dir()), title=_("Where the PNGs go"))
        if f:
            self.cfg["out_dir"] = f
            self._res_thumbs.clear()
            self.say(_("PNGs now go to {folder}.").format(folder=f))

    def open_out(self):
        self.out_dir().mkdir(parents=True, exist_ok=True)
        os.startfile(self.out_dir())

    def set_lang(self, lang):
        if lang == self.db.lang:
            return
        try:
            self.db = D.DB(lang)
            self._card = None
            self.redraw_later()
        except Exception as e:
            self.say(_("Could not load that language: {error}").format(error=e), "err")

    # ------------------------------------------------------------ editing the build
    def edited(self):
        """Any change to the build: the game's own numbers no longer apply."""
        if self.build:
            self.build.pop("official", None)
            self.build.pop("officialSplit", None)
        self.redraw_later()

    def set_char(self, cid):
        old = self.build
        b = D.blank_build(self.db, cid)
        if old:
            b["lightCone"], b["relics"] = old.get("lightCone"), old.get("relics")
        self.showcase_index_for(cid)
        self.set_build(b)

    def showcase_index_for(self, cid):
        ids = [str(a.get("avatarId", a.get("id"))) for a in self.showcase]
        self.show_index = ids.index(cid) if cid in ids else -1

    def set_level(self, v, lc=False):
        t = self.build["lightCone"] if lc else self.build
        t["level"] = max(1, min(80, int(v)))
        t["promotion"] = D.promotion_for(t["level"])
        self.edited()

    def set_field(self, path, v):
        t = self.build
        keys = path.split(".")
        for k in keys[:-1]:
            t = t[int(k)] if isinstance(t, list) else t[k]
        t[keys[-1]] = v
        self.edited()

    def set_enhanced(self):
        b = self.build
        on = not D.is_enhanced(b)
        b["traces"] = {("1" + i if on else i[1:]): lv for i, lv in b["traces"].items()}
        b["enhanced"] = on
        self.edited()

    def set_skill(self, tid, d, mx):
        t = self.build.setdefault("traces", {})
        t[tid] = max(1, min(mx, (t.get(tid) or 1) + d))
        self.edited()

    def toggle_trace(self, tid):
        t = self.build.setdefault("traces", {})
        t[tid] = 0 if t.get(tid) else 1
        self.edited()

    def all_traces(self, on):
        for n in D.trace_nodes(self.db, self.build):
            self.build["traces"][n["id"]] = 1 if on else 0
        self.edited()

    def set_lc(self, lid):
        self.build["lightCone"] = {"id": lid, "level": 80, "promotion": 6, "rank": 1} if lid else None
        self.picker = None
        self.edited()

    def set_relic_set(self, i, sid):
        b = self.build
        if not sid:
            b["relics"][i] = None
        else:
            rid = D.relic_id(self.db, sid, D.SLOTS[i])
            prev = b["relics"][i]
            info = self.db.relics[rid]
            mains = self.db.relic_main_affixes.get(info["main_affix_id"], {}).get("affixes", {})
            b["relics"][i] = {"id": rid, "level": prev["level"] if prev else 15,
                              "mainAffixId": prev["mainAffixId"] if prev and str(prev.get("mainAffixId")) in mains
                              else next(iter(mains)),
                              "subs": prev["subs"] if prev else []}
        self.picker = None
        self.edited()

    def cycle_main(self, i, d):
        r = self.build["relics"][i]
        mains = list(self.db.relic_main_affixes.get(self.db.relics[r["id"]]["main_affix_id"], {}).get("affixes", {}))
        if mains:
            k = mains.index(str(r["mainAffixId"])) if str(r["mainAffixId"]) in mains else 0
            r["mainAffixId"] = mains[(k + d) % len(mains)]
            self.edited()

    def sub_options(self, r) -> list[dict]:
        return list(self.db.relic_sub_affixes.get(self.db.relics[r["id"]]["sub_affix_id"], {}).get("affixes", {}).values())

    def cycle_sub(self, i, k, d):
        r = self.build["relics"][i]
        subs = r["subs"]
        used = {str(s["affixId"]) for j, s in enumerate(subs) if j != k}
        opts = [None] + [a["affix_id"] for a in self.sub_options(r) if a["affix_id"] not in used]
        cur = str(subs[k]["affixId"]) if k < len(subs) else None
        n = opts[(opts.index(cur) + d) % len(opts)] if cur in opts else opts[1 if d > 0 else -1]
        if n is None:
            if k < len(subs):
                subs.pop(k)
        elif k < len(subs):
            subs[k] = {"affixId": n, "cnt": subs[k]["cnt"], "step": 0, "value": 0}
            self.reset_sub(i, k)
        else:
            subs.append({"affixId": n, "cnt": 1, "step": 0, "value": 0})
            self.reset_sub(i, len(subs) - 1)
        self.edited()

    def set_rolls(self, i, k, d):
        s = self.build["relics"][i]["subs"][k]
        s["cnt"] = max(1, min(6, s["cnt"] + d))
        self.reset_sub(i, k)
        self.edited()

    def reset_sub(self, i, k):
        r = self.build["relics"][i]
        s = r["subs"][k]
        a = D.sub_affix_info(self.db, r, s)
        if a:
            s["step"], s["value"] = D.typical_sub_value(a, s["cnt"])

    # ------------------------------------------------------------ entries (typed values)
    def entry(self, key, box, value, apply, width_chars=0):
        """A text field placed on the canvas this redraw; apply(text) runs on Enter / leaving it."""
        got = self.entries.get(key)
        if got is None:
            e = tk.Entry(self.cv, bg="#231d4e", fg=WHITE, insertbackground=WHITE, relief="flat", bd=0,
                         font=(UI, 10), justify="center" if width_chars else "left",
                         highlightthickness=1, highlightbackground="#3d3474", highlightcolor=GOLD_HEX,
                         selectbackground="#5a4ea0")
            e.bind("<Return>", lambda ev, k=key: (self.commit(k), self.cv.focus_set()))
            e.bind("<FocusOut>", lambda ev, k=key: self.commit(k), add="+")
            e.bind("<Escape>", lambda ev: self.cv.focus_set())
            self.entries[key] = got = (e, apply)
            e.insert(0, value)
            e._shown = value
        e = got[0]
        self.entries[key] = (e, apply)
        if self.focus_get() is not e and e._shown != value:
            e.delete(0, "end")
            e.insert(0, value)
            e._shown = value
        self.widgets.append((e, box))

    def commit(self, key):
        got = self.entries.get(key)
        if not got:
            return
        e, apply = got
        text = e.get().strip()
        if text == e._shown:
            return
        e._shown = text
        try:
            apply(text)
        except (ValueError, TypeError, KeyError, IndexError):
            pass
        self.redraw_later()

    def commit_entries(self):
        f = self.focus_get()
        for k, (e, _x) in list(self.entries.items()):
            if e is f:
                self.commit(k)

    # ------------------------------------------------------------ pickers
    def open_picker(self, kind, **kw):
        if kind != "open" and not self.build:
            return
        self.commit_entries()
        self.picker = {"kind": kind, "q": "", "scroll": 0, **kw}
        self.redraw()
        e = self.entries.get("picker-q")
        if e:
            e[0].delete(0, "end")
            e[0]._shown = ""
            e[0].focus_set()

    def on_search(self, ev):
        if self.picker and ev.widget.get() != self.picker["q"]:
            self.picker["q"] = ev.widget.get()
            ev.widget._shown = self.picker["q"]
            self.picker["scroll"] = 0
            self.redraw_later()

    def close_picker(self):
        self.picker = None
        self.cv.focus_set()
        self.redraw_later()

    def escape(self):
        if self.picker:
            self.close_picker()

    def picker_items(self) -> list[tuple]:
        """(key, label, sublabel, icon rel, on_click) of the open picker, filtered by its search."""
        pk = self.picker
        q = pk["q"].lower()
        out = []
        if pk["kind"] == "char":
            for c in self.db.sorted("characters"):
                el = self.db.elements.get(c["element"], {}).get("name", c["element"])
                path = self.db.paths.get(c["path"], {}).get("name", c["path"])
                out.append((c["id"], c["name"], f"{c['rarity']}★ {el} · {path}", c.get("icon"),
                            lambda c=c: self.set_char(c["id"])))
        elif pk["kind"] == "lc":
            path = self.db.characters[self.build["charId"]]["path"]
            lcs = sorted((l for l in self.db.light_cones.values() if l["rarity"] >= 3),
                         key=lambda l: (l["path"] != path, -l["rarity"], l["name"].lower()))
            for l in lcs:
                pn = self.db.paths.get(l["path"], {}).get("name", l["path"])
                out.append((l["id"], l["name"], f"{l['rarity']}★ {pn}", l.get("icon"),
                            lambda l=l: self.set_lc(l["id"])))
        elif pk["kind"] == "set":
            i = pk["slot"]
            planar = D.SLOTS[i] in ("NECK", "OBJECT")
            for s in self.db.sorted("relic_sets"):
                if (int(s["id"]) >= 300) == planar and D.relic_id(self.db, s["id"], D.SLOTS[i]):
                    out.append((s["id"], s["name"], _("Planar ornament") if planar else _("Cavern relic"), s.get("icon"),
                                lambda s=s: self.set_relic_set(i, s["id"])))
        if q:
            out = [x for x in out if q in x[1].lower() or q in x[2].lower()]
        return out

    # ------------------------------------------------------------ events
    def poll(self):
        while True:
            try:
                self.calls.get_nowait()()
            except queue.Empty:
                break
            self.redraw_later()
        self.after(80, self.poll)

    def units(self, e):
        return e.x / self.k, e.y / self.k

    def hit_at(self, x, y):
        for box, fn, key in reversed(self.hits):
            if box[0] <= x <= box[2] and box[1] <= y <= box[3]:
                return fn, key
        return None, None

    def in_art(self, e) -> bool:
        """Over the card's art column in the preview (drag = move, wheel = zoom)."""
        pb = self.prev_box
        if not pb or self.picker or not self.build:
            return False
        x0, y0, s, cw, chh = pb
        art_w = 300 if self.opts["style"] == "showcase" else 400
        return x0 <= e.x <= x0 + art_w * s and y0 <= e.y <= y0 + chh * s

    def on_click(self, e):
        self.cv.focus_set()
        fn, key = self.hit_at(*self.units(e))
        if fn:
            return fn()
        if self.in_art(e):
            self.drag = (e.x, e.y, self.opts["offX"], self.opts["offY"])

    def on_drag(self, e):
        if self.drag and self.prev_box:
            x, y, ox, oy = self.drag
            s = self.prev_box[2]
            self.opts["offX"] = round(ox + (e.x - x) / s)
            self.opts["offY"] = round(oy + (e.y - y) / s)
            self.redraw_later()

    def on_release(self, e):
        self.drag = None

    def on_motion(self, e):
        fn, key = self.hit_at(*self.units(e))
        cursor = "hand2" if fn and key else "fleur" if self.in_art(e) else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, self.box_of(key))   # an overlay: the page is not repainted

    def on_wheel(self, e):
        x, y = self.units(e)
        d = -1 if e.delta > 0 else 1
        if self.picker:
            self.picker["scroll"] = max(0, self.picker["scroll"] + d)
        elif self.page == "done":
            self.res_scroll = max(0, self.res_scroll + d)
        elif self.in_art(e):
            self.opts["zoom"] = round(max(0.6, min(2.5, self.opts["zoom"] - d * 0.05)), 2)
        elif self.ed_box and self.ed_box[0] <= x <= self.ed_box[2]:
            self.ed_scroll = max(0.0, self.ed_scroll + d * 60)
        elif y < 280 and self.showcase:
            self.roster_scroll = max(0, self.roster_scroll + d * 3)
        else:
            return
        self.redraw_later()

    def step_roster(self, d, e):
        if isinstance(self.focus_get(), tk.Entry) or not self.showcase or self.page != "card" or self.picker:
            return
        self.pick_showcase((self.show_index if self.show_index >= 0 else 0) + d)

    def show_page(self, pg):
        self.page = pg
        self.picker = None
        self._res_thumbs.clear()
        self.redraw()

    def set_tab(self, t):
        self.commit_entries()
        self.tab = t
        self.ed_scroll = 0
        self.cv.focus_set()
        self.redraw()

    # ------------------------------------------------------------ drawing
    def redraw_later(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(15, self.redraw)

    def font(self, size, weight):
        k = (size, weight)
        if k not in self._fonts:
            self._fonts[k] = tkfont.Font(family=UI_SEMI if weight == "semi" else UI, size=size)
        return self._fonts[k]

    def fit(self, text, size, weight, width) -> str:
        f = self.font(size, weight)
        px = width * self.k
        if f.measure(text) <= px:
            return text
        while text and f.measure(text + "…") > px:
            text = text[:-1]
        return text + "…"

    def panels(self, w, h) -> dict:
        top, bot = 160, h - 140
        if self.page == "setup":
            return {"setup": (120, top, w - 36, bot), "notes": self.notice_box(w, h)}
        if self.page == "done":
            return {"grid": (120, top, w - 36, bot), "notes": self.notice_box(w, h)}
        ex1 = w - 36
        return {"preview": (120, top, ex1 - ED_W - 16, bot), "editor": (ex1 - ED_W, top, ex1, bot),
                "notes": self.notice_box(w, h)}

    def notice_box(self, w, h):
        return 120, h - 122, w - 36 - 74 - 18 - 320 - 24, h - 24

    def base(self, W, H) -> Image.Image:
        wk = wall_key()
        if getattr(self, "_wk", None) != wk:          # Settings changed the backdrop
            self._wk, self._wall = wk, wallpaper()
        key = (W, H, self.page, wk)
        if not self._base or self._base[0] != key:
            img = backdrop((W, H), self._wall)
            sw = round(SIDE_W * self.k)
            img.alpha_composite(Image.new("RGBA", (sw, H), SIDEBAR), (0, 0))
            img.alpha_composite(Image.new("RGBA", (1, H), (255, 255, 255, 30)), (sw, 0))
            self._bare = img.copy()                   # without the panels: what a mode change slides them over
            k = self.k
            for name, (x0, y0, x1, y1) in self.panels(W / k, H / k).items():
                tint = (10, 8, 30, 110) if name == "notes" else (18, 14, 48, 120)
                glass(img, tuple(round(v * k) for v in (x0, y0, x1, y1)), round((16 if name == "notes" else 20) * k),
                      tint=tint, blur=round(16 * k))
            self._base = (key, img)
        return self._base[1].copy()

    def redraw(self):
        self._job = None
        if not self.winfo_ismapped() and self._photo is not None:
            return
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        p = Paint(self.base(W, H), self.k)
        p.glass_boxes = [tuple(round(v * self.k) for v in b) for b in self.panels(W / self.k, H / self.k).values()]
        self.layout(p, W / self.k, H / self.k)
        self.present(p, getattr(self, "_bare", None))

    def rrect(self, p: Paint, box, r, color):
        x0, y0, x1, y1 = p.B(box)
        if x1 - x0 > 1 and y1 - y0 > 1:
            m = rr_mask((x1 - x0, y1 - y0), p.K(r))
            layer = Image.new("RGBA", (x1 - x0, y1 - y0), color)
            layer.putalpha(Image.eval(m, lambda v: v * color[3] // 255))
            p.composite(layer, x0, y0)

    def icon_pic(self, p: Paint, rel, box, round_=True, dim=False):
        """A game picture (character, light cone, relic…) fitted in box, round or rounded."""
        x0, y0, x1, y1 = p.B(box)
        if x1 - x0 < 2 or y1 - y0 < 2:
            return
        im = R.sized(rel, x1 - x0, y1 - y0, cover=True) if rel else None
        if im is None:
            return
        im = im.copy()
        m = rr_mask((x1 - x0, y1 - y0), (min(x1 - x0, y1 - y0) // 2) if round_ else p.K(8))
        a = Image.eval(im.getchannel("A"), lambda v: v // 3 if dim else v)
        from PIL import ImageChops
        im.putalpha(ImageChops.multiply(a, m))
        p.composite(im, x0, y0)

    def layout(self, p: Paint, w: float, h: float):
        if self.page == "setup":
            return self.layout_setup(p, w, h)
        self.vis = (-1e9, 1e9)                       # the editor narrows it to its visible band
        # side bar
        draw_switch(self, p, "cards")
        for i, (pg, name, glyph) in enumerate(STEPS):
            cy = 132 + i * 80
            active = pg == self.page
            self.hits.append(((0, cy - 34, SIDE_W, cy + 46), lambda pg=pg: self.show_page(pg), f"step:{pg}"))
            if not active and self.hover_key == f"step:{pg}":
                p.circle(SIDE_W / 2, cy, 50, (255, 255, 255, 28))
            if active:
                p.outline((SIDE_W / 2 - 25, cy - 25, SIDE_W / 2 + 25, cy + 25), 25, GOLD + (255,), 2)
                p.rect((0, cy - 16, 3, cy + 16), GOLD + (255,))
            p.icon(SIDE_W / 2, cy, glyph, 16, WHITE if active else FAINT)
            p.text(SIDE_W / 2, cy + 31, self.fit(_(name), 8, "", SIDE_W - 6), 8, fill=DIM if active else FAINT, anchor="n")

        # title + ribbon
        x0 = 128
        title = self.fit(_("Card Maker") if self.page == "card" else _("Exports"), 30, "semi", max(200, w - 128 - 540))
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        band_w, band_h, by = 640, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, self.fit("    ✦    ".join(self.ribbon()), 11, "semi", band_w - 30), 11, "semi", anchor="center")

        # top right: actions (pills) + output folder
        cx = w - 46
        hot = self.hover_key == "outdir"
        p.circle(cx, 44, 42, (255, 255, 255, 60 if hot else 34))
        p.icon(cx, 44, "", 13)
        self.hits.append(((cx - 21, 23, cx + 21, 65), self.choose_out, "outdir"))
        if hot:
            p.text(cx, 74, _("Output folder"), 8, fill=DIM, anchor="n")
        gx = w - 46 - 21 - 14
        acts = [("hoyo", _("My HoYoLAB"), self.hoyolab, True), ("open", _("Open…"), lambda: self.open_picker("open"), False),
                ("new", _("New build"), self.new_build, False), ("save", _("Save build"), self.save_build, False)]
        for key, label, fn, primary in reversed(acts):
            tw = 22 + self.font(10, "semi").measure(label) / self.k
            box = (gx - tw, 28, gx, 60)
            hot = self.hover_key == f"act:{key}"
            if primary:
                p.pill(box, ((YELLOW_HI if hot else YELLOW) + (255,)) if not self.busy else (120, 112, 150, 255))
            else:
                p.glass(box, 16, tint=(255, 255, 255, 46 if hot else 22))
            p.text(gx - tw / 2, 44, label, 10, "semi", fill=YELLOW_INK if primary else WHITE, anchor="center")
            self.hits.append((box, fn, f"act:{key}"))
            gx -= tw + 10

        boxes = self.panels(w, h)
        if self.page == "done":
            self.layout_results(p, boxes["grid"])
        else:
            if self.picker:                      # the picker takes the preview's place
                self.prev_box = None
                self.draw_editor(p, boxes["editor"])
                self.draw_picker(p, boxes["preview"])
            else:
                self.draw_preview(p, boxes["preview"])
                self.draw_editor(p, boxes["editor"])
        self.draw_notices(p, boxes["notes"])
        if self.page == "done":
            self.big_button(p, w, h, _("Open folder"), self.open_out, True, "make")
            self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "", lambda: (self._res_thumbs.clear(),
                                                                                  self.redraw()), "round")
        else:
            label = self.busy and _("Exporting…") or _("Export PNG")
            self.big_button(p, w, h, label, self.export, bool(self.build) and not self.busy, "make")
            self.round_button(p, w - 36 - 37, h - 24 - 37 - 12, "", self.open_out, "round")

    def ribbon(self) -> list[str]:
        if self.page == "done":
            n = len(self.results())
            return [ngettext("{n} card", "{n} cards", n).format(n=n), short_path(self.out_dir())]
        b = self.build
        if not b:
            return [_("No build yet"), f"{_('My HoYoLAB')} · {_('Open…')} · {_('New build')}"]
        ch = self.db.characters.get(b["charId"], {})
        parts = [ch.get("name", b["charId"]), f"E{b.get('eidolon', 0)}"
                 + (f" · S{b['lightCone']['rank']}" if b.get("lightCone") else "")]
        parts.append(_("Showcase") if self.opts["style"] == "showcase" else _("Default"))
        parts.append(dict(EXPORTS).get(str(self.opts["exportWidth"]), "") + " PNG")
        return parts

    # ---- preview (left)
    def draw_preview(self, p: Paint, box):
        x0, y0, x1, y1 = box
        y = y0 + 16
        if self.showcase:
            # the roster: round character icons, one row, wheel or the arrows to scroll
            d, gap = 44, 8
            n_vis = max(1, int((x1 - x0 - 44 - 60 + gap) // (d + gap)))
            self.roster_scroll = max(0, min(self.roster_scroll, len(self.showcase) - n_vis))
            for j, i in enumerate(range(self.roster_scroll, min(len(self.showcase), self.roster_scroll + n_vis))):
                av = self.showcase[i]
                cid = str(av.get("avatarId", av.get("id")))
                ch = self.db.characters.get(cid, {})
                cx = x0 + 22 + d / 2 + j * (d + gap)
                on = i == self.show_index
                hot = self.hover_key == f"ros{i}"
                p.circle(cx, y + d / 2, d + 4, (255, 255, 255, 50 if hot else 20))
                self.icon_pic(p, ch.get("icon"), (cx - d / 2, y, cx + d / 2, y + d))
                if on:
                    p.outline((cx - d / 2 - 3, y - 3, cx + d / 2 + 3, y + d + 3), d / 2 + 3, GOLD + (255,), 2)
                self.hits.append(((cx - d / 2, y, cx + d / 2, y + d), lambda i=i: self.pick_showcase(i), f"ros{i}"))
            if len(self.showcase) > n_vis:
                for dd, ic, cx in ((-1, "", x1 - 52), (1, "", x1 - 24)):
                    hot = self.hover_key == f"rs{dd}"
                    p.circle(cx, y + d / 2, 24, (255, 255, 255, 60 if hot else 28))
                    p.icon(cx, y + d / 2, ic, 8)
                    self.hits.append(((cx - 13, y + d / 2 - 13, cx + 13, y + d / 2 + 13),
                                      lambda dd=dd: (setattr(self, "roster_scroll", max(0, self.roster_scroll
                                                                                        + dd * (n_vis - 1))),
                                                     self.redraw()), f"rs{dd}"))
            y += d + 16
        else:
            p.text(x0 + 22, y + 2, _("Preview"), 12, "semi")
            p.rect((x0 + 23, y + 30, x0 + 41, y + 33), YELLOW + (255,))
            y += 44
        self.prev_box = None
        if not self.build:
            p.text((x0 + x1) / 2, (y + y1) / 2, _("Click “My HoYoLAB”, open a saved showcase or build,\nor click “New build”."),
                   13, "semi", fill=DIM, anchor="center", width=x1 - x0 - 40)
            return
        cw, chh = R.SIZES.get(self.opts["style"], R.SIZES["showcase"])
        aw, ah = x1 - x0 - 44, y1 - y - 40
        s_units = min(aw / cw, ah / chh)
        s = s_units * self.k                              # card px -> screen px
        key = (json.dumps(self.build, sort_keys=True), json.dumps(self.meta, sort_keys=True),
               json.dumps(self.opts, sort_keys=True), round(s, 4), self.db.lang)
        if not self._card or self._card[0] != key:
            try:
                img = R.render(self.db, self.build, self.meta, self.opts, s)
            except Exception as e:
                import traceback
                traceback.print_exc()
                p.text((x0 + x1) / 2, (y + y1) / 2, _("Could not draw the card: {error}").format(error=e), 11, fill=RED,
                       anchor="center", width=x1 - x0 - 40)
                return
            self._card = (key, img)
        img = self._card[1]
        px = p.K(x0 + 22 + (aw - cw * s_units) / 2)
        py = p.K(y + (ah - chh * s_units) / 2)
        p.composite(img, px, py)
        self.prev_box = (px, py, s, cw, chh)
        hint = (_("Drag the art to move it · wheel over it to zoom · ← → other characters") if self.showcase
                else _("Drag the art to move it · wheel over it to zoom"))
        p.text((x0 + x1) / 2, y1 - 22, self.fit(hint, 9, "", x1 - x0 - 30), 9, fill=FAINT, anchor="center")

    # ---- editor (right)
    def draw_editor(self, p: Paint, box):
        x0, y0, x1, y1 = box
        self.ed_box = box
        self.vis = (-1e9, 1e9)
        # tabs
        tx, tw = x0 + 18, x1 - x0 - 36
        gap = 6
        need = [self.font(9, "semi").measure(_(label)) / self.k + 28 for _t, label in TABS]      # each tab as wide as its text needs
        spare = tw - gap * 3 - sum(need)
        widths = [n + spare / 4 for n in need] if spare >= 0 else [n * (tw - gap * 3) / sum(need) for n in need]
        tabx = tx
        for i, (t, label) in enumerate(TABS):
            b = (tabx, y0 + 16, tabx + widths[i], y0 + 48)
            tabx += widths[i] + gap
            self.small_pill(p, b, _(label), t == self.tab, f"tab:{t}")
            self.hits.append((b, lambda t=t: self.set_tab(t), f"tab:{t}"))
        if not self.build:
            p.text((x0 + x1) / 2, (y0 + y1) / 2, _("No build open."), 11, fill=DIM, anchor="center")
            return
        top, bot = y0 + 62, y1 - 12
        X, W = x0 + 22, x1 - x0 - 44
        self.vis = (top, bot)
        y = top - self.ed_scroll
        draw = {"char": self.ed_char, "lc": self.ed_lc, "relics": self.ed_relics, "card": self.ed_card}[self.tab]
        end = draw(p, X, y, W)
        content = end - (top - self.ed_scroll)
        max_scroll = max(0.0, content - (bot - top))
        if self.ed_scroll > max_scroll:
            self.ed_scroll = max_scroll
            self.redraw_later()
        if max_scroll > 0:                                # scroll bar
            frac = (bot - top) / content
            sy = top + (bot - top) * (self.ed_scroll / content)
            self.rrect(p, (x1 - 8, sy, x1 - 4, sy + (bot - top) * frac), 2, (255, 255, 255, 70))
            ScrollDrag((x1 - 8, top, x1 - 4, bot), (sy, sy + (bot - top) * frac), max_scroll,
                       lambda v: setattr(self, "ed_scroll", v)).add(self)
        self.vis = (-1e9, 1e9)

    def shown(self, y0, y1) -> bool:
        """Is this row of the editor inside the visible part (rows outside it are not drawn)?"""
        return y0 >= self.vis[0] - 1 and y1 <= self.vis[1] + 1

    def hit(self, box, fn, key):
        if self.shown(box[1], box[3]):
            self.hits.append((box, fn, key))

    def header(self, p, x, y, text, right=None):
        if self.shown(y, y + 34):
            p.text(x, y, self.fit(text, 12, "semi", 250), 12, "semi")
            p.rect((x + 1, y + 28, x + 19, y + 31), YELLOW + (255,))
        return y + 40

    def small_pill(self, p, box, label, on, key, size=9):
        if not self.shown(box[1], box[3]) and not key.startswith("tab:"):
            return
        hot = self.hover_key == key
        p.pill(box, (255, 255, 255, 235) if on else (255, 255, 255, 60 if hot else 30), False)
        p.text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, self.fit(label, size, "semi", box[2] - box[0] - 10), size,
               "semi", fill="#1c1838" if on else WHITE, anchor="center")

    def seg(self, p, x, y, w, label, options, current, fn, key):
        lw = 0
        if label:
            if self.shown(y, y + 30):
                p.text(x, y + 15, self.fit(label, 10, "", 98), 10, fill=DIM, anchor="w")
            lw = 104
        gap = 5
        bw = (w - lw - gap * (len(options) - 1)) / len(options)
        for i, (val, lab) in enumerate(options):
            b = (x + lw + i * (bw + gap), y, x + lw + i * (bw + gap) + bw, y + 30)
            self.small_pill(p, b, lab, str(val) == str(current), f"{key}:{val}")
            self.hit(b, lambda v=val: fn(v), f"{key}:{val}")
        return y + 38

    def arrows(self, p, cx_l, cx_r, cy, fn, key):
        for d, ic, cx in ((-1, "", cx_l), (1, "", cx_r)):
            if not self.shown(cy - 12, cy + 12):
                continue
            hot = self.hover_key == f"{key}{d}"
            p.circle(cx, cy, 24, (255, 255, 255, 60 if hot else 28))
            p.icon(cx, cy, ic, 8)
            self.hits.append(((cx - 13, cy - 13, cx + 13, cy + 13), lambda d=d: fn(d), f"{key}{d}"))

    def stepper(self, p, x, y, w, label, value, fn, key, value_w=70):
        if self.shown(y, y + 28):
            p.text(x, y + 14, self.fit(label, 10, "", w - value_w - 62), 10, fill=DIM, anchor="w")
            p.text(x + w - 24 - value_w / 2, y + 14, self.fit(value, 10, "semi", value_w), 10, "semi", anchor="center")
        self.arrows(p, x + w - 12 - value_w - 24, x + w - 12, y + 14, fn, key)
        return y + 34

    def numfield(self, p, x, y, w, label, key, value, apply, step_fn=None):
        """Label, then < [typed value] > on the right."""
        if self.shown(y, y + 28):
            p.text(x, y + 14, self.fit(label, 10, "", w - 24 - 62 - 40), 10, fill=DIM, anchor="w")
            self.entry(key, (x + w - 24 - 62, y + 2, x + w - 24 - 4, y + 26), str(value), apply, width_chars=5)
        if step_fn:
            self.arrows(p, x + w - 24 - 62 - 16, x + w - 12, y + 14, step_fn, key)
        return y + 34

    def switch(self, p, x, y, w, label, on, fn, key):
        if self.shown(y, y + 28):
            p.text(x, y + 14, self.fit(label, 10, "", w - 52), 10, fill=DIM, anchor="w")
            bx1, bx0 = x + w, x + w - 40
            hot = self.hover_key == key
            p.pill((bx0, y + 4, bx1, y + 24), (YELLOW + (255,)) if on else (255, 255, 255, 60 if hot else 34), False)
            kx = bx1 - 10 if on else bx0 + 10
            p.circle(kx, y + 14, 14, (28, 26, 18, 255) if on else (255, 255, 255, 230))
            self.hits.append(((x, y, bx1, y + 28), fn, key))
        return y + 34

    def textfield(self, p, x, y, w, label, key, value, apply):
        if self.shown(y, y + 28):
            p.text(x, y + 14, self.fit(label, 10, "", 114), 10, fill=DIM, anchor="w")
            self.entry(key, (x + 120, y + 1, x + w, y + 27), value, apply)
        return y + 34

    def chooser(self, p, x, y, w, rel, name, sub, fn, key, tall=False, extra=None):
        """A picture + name + "Change" pill (opens a picker)."""
        h = 76 if tall else 56
        if self.shown(y, y + h):
            hot = self.hover_key == key
            self.rrect(p, (x, y, x + w, y + h), 14, (255, 255, 255, 34 if hot else 18))
            pw = 50 if tall else 44
            if rel:
                self.icon_pic(p, rel, (x + 6, y + (h - (70 if tall else 44)) / 2, x + 6 + pw,
                                       y + (h + (70 if tall else 44)) / 2), round_=not tall)
            tx = x + pw + 18
            p.text(tx, y + h / 2 - 9, self.fit(name, 11, "semi", w - pw - 120), 11, "semi", anchor="w")
            p.text(tx, y + h / 2 + 11, self.fit(sub, 8, "", w - pw - 120), 8, fill=FAINT, anchor="w")
            pb = (x + w - 86, y + h / 2 - 14, x + w - 10, y + h / 2 + 14)
            self.small_pill(p, pb, _("Change"), False, key)
            self.hits.append(((x, y, x + w, y + h), fn, key))
            if extra:
                lab, efn, ekey = extra
                eb = (x + w - 86 - 8 - 66, y + h / 2 - 14, x + w - 86 - 8, y + h / 2 + 14)
                self.small_pill(p, eb, lab, False, ekey)
                self.hits.append((eb, efn, ekey))
        return y + h + 12

    def ed_char(self, p, x, y, w):
        b, db = self.build, self.db
        ch = db.characters[b["charId"]]
        el = db.elements.get(ch["element"], {}).get("name", ch["element"])
        path = db.paths.get(ch["path"], {}).get("name", ch["path"])
        y = self.chooser(p, x, y, w, ch.get("icon"), ch["name"], f"{ch['rarity']}★ · {el} · {path}",
                         lambda: self.open_picker("char"), "pick-char")
        y = self.numfield(p, x, y, w, _("Level"), "lvl", b["level"], lambda t: self.set_level(int(t)),
                          lambda d: self.set_level(b["level"] + d))
        y = self.seg(p, x, y, w, _("Ascension"), [(i, str(i)) for i in range(7)], b["promotion"],
                     lambda v: self.set_field("promotion", v), "asc")
        y = self.seg(p, x, y, w, _("Eidolon"), [(i, f"E{i}") for i in range(7)], b.get("eidolon", 0),
                     lambda v: self.set_field("eidolon", v), "eid")
        if D.has_enhanced(db, b["charId"]):
            y = self.switch(p, x, y, w, _("Enhanced version"), D.is_enhanced(b), self.set_enhanced, "enh")
        y += 6
        y = self.header(p, x, y, _("Skills"))
        trees = D.skill_trees(db, b)
        if trees:
            cw = w / max(4, len(trees))
            for i, t in enumerate(trees):
                cx = x + cw * i + cw / 2
                if self.shown(y, y + 44):
                    p.circle(cx, y + 22, 46, (10, 14, 28, 200))
                    self.icon_pic(p, t.get("icon"), (cx - 21, y + 1, cx + 21, y + 43))
                lv = (b.get("traces") or {}).get(t["id"]) or 1
                if self.shown(y + 50, y + 74):
                    p.text(cx, y + 62, f"{lv}/{t['max_level']}", 10, "semi", anchor="center")
                self.arrows(p, cx - cw / 2 + 12, cx + cw / 2 - 12, y + 62,
                            lambda d, t=t: self.set_skill(t["id"], d, t["max_level"]), f"sk{t['id']}")
            y += 86
        top = y
        y = self.header(p, x, y, _("Traces"))
        for lab, on, k in ((N_("All"), True, "tr-all"), (N_("None"), False, "tr-none")):
            bx1 = x + w - (0 if on is False else 62)
            bb = (bx1 - 56, top - 2, bx1, top + 24)
            self.small_pill(p, bb, _(lab), False, k, 8)
            self.hit(bb, lambda on=on: self.all_traces(on), k)
        nodes = D.trace_nodes(db, b)
        d, gap = 38, 8
        per = max(1, int((w + gap) // (d + gap)))
        traces = b.get("traces") or {}
        for i, t in enumerate(nodes):
            r, c = divmod(i, per)
            cx, cy = x + d / 2 + c * (d + gap), y + d / 2 + r * (d + gap)
            on = bool(traces.get(t["id"]))
            if self.shown(cy - d / 2, cy + d / 2):
                hot = self.hover_key == f"tr{t['id']}"
                p.circle(cx, cy, d, (255, 255, 255, 60 if hot else 26))
                stat = D.is_stat_node(t)
                icon = db.prop(t["levels"][0]["properties"][0]["type"]).get("icon") if stat else t.get("icon")
                inset = 7 if stat else 2
                self.icon_pic(p, icon, (cx - d / 2 + inset, cy - d / 2 + inset, cx + d / 2 - inset, cy + d / 2 - inset),
                              dim=not on)
                if on:
                    p.outline((cx - d / 2, cy - d / 2, cx + d / 2, cy + d / 2), d / 2, GOLD + (220,), 1)
                self.hits.append(((cx - d / 2, cy - d / 2, cx + d / 2, cy + d / 2),
                                  lambda t=t: self.toggle_trace(t["id"]), f"tr{t['id']}"))
        rows = (len(nodes) + per - 1) // per
        y += rows * (d + gap) + 4
        if self.hover_key and self.hover_key.startswith("tr") and self.hover_key[2:] in db.character_skill_trees:
            t = db.character_skill_trees[self.hover_key[2:]]
            if D.is_stat_node(t):
                pr = t["levels"][0]["properties"][0]
                tip = f"{db.prop(pr['type']).get('name', pr['type'])} +{D.fmt_prop(db, pr['type'], pr['value'])}"
            else:
                tip = t.get("name") or ""
            if self.shown(y, y + 20):
                p.text(x, y + 8, tip, 9, fill=DIM, anchor="w")
        return y + 24

    def ed_lc(self, p, x, y, w):
        b, db = self.build, self.db
        lcb = b.get("lightCone")
        lc = lcb and db.light_cones.get(lcb["id"])
        if lc:
            pn = db.paths.get(lc["path"], {}).get("name", lc["path"])
            match = lc["path"] == db.characters[b["charId"]]["path"]
            sub = (_("{rarity}★ · {path}") if match else _("{rarity}★ · {path} · other path: passive off")).format(
                rarity=lc["rarity"], path=pn)
            y = self.chooser(p, x, y, w, lc.get("icon"), lc["name"], sub,
                             lambda: self.open_picker("lc"), "pick-lc", tall=True,
                             extra=(_("Remove"), lambda: self.set_lc(None), "lc-rm"))
            y = self.numfield(p, x, y, w, _("Level"), "lclvl", lcb["level"], lambda t: self.set_level(int(t), lc=True),
                              lambda d: self.set_level(lcb["level"] + d, lc=True))
            y = self.seg(p, x, y, w, _("Ascension"), [(i, str(i)) for i in range(7)], lcb["promotion"],
                         lambda v: self.set_field("lightCone.promotion", v), "lcasc")
            y = self.seg(p, x, y, w, _("Superimposition"), [(i, f"S{i}") for i in range(1, 6)], lcb["rank"],
                         lambda v: self.set_field("lightCone.rank", v), "lcrank")
            rk = db.light_cone_ranks.get(lc["id"], {})
            if rk.get("desc") and self.shown(y, y + 20):
                desc = rk["desc"]
                params = rk.get("params") or []
                vals = params[lcb["rank"] - 1] if 0 < lcb["rank"] <= len(params) else []

                def sub(m):
                    i = int(m.group(1)) - 1
                    if i >= len(vals):
                        return m.group(0)
                    v = vals[i]
                    return (f"{v * 100:g}" if m.group(2) == "i" and "%" in desc[m.end():m.end() + 1] else f"{v:g}")
                desc = re.sub(r"#(\d+)\[(\w+)\]", sub, desc)
                y = self.header(p, x, y + 4, rk.get("skill") or _("Passive"))
                p.text(x, y - 4, desc, 9, fill=DIM, width=w)
                lines = max(1, int(self.font(9, "").measure(desc) / (w * self.k)) + 1)
                y += lines * 17 + 8
        else:
            if self.shown(y, y + 56):
                self.rrect(p, (x, y, x + w, y + 56), 14, (255, 255, 255, 18))
                p.text(x + 18, y + 28, self.fit(_("No light cone"), 11, "semi", w - 120), 11, "semi", fill=DIM, anchor="w")
                pb = (x + w - 86, y + 14, x + w - 10, y + 42)
                self.small_pill(p, pb, _("Choose"), True, "pick-lc")
                self.hits.append(((x, y, x + w, y + 56), lambda: self.open_picker("lc"), "pick-lc"))
            y += 68
        return y

    def ed_relics(self, p, x, y, w):
        b, db = self.build, self.db
        n = 6
        gap = 8
        d = (w - gap * (n - 1)) / n
        for i in range(n):
            r = b["relics"][i]
            bx = x + i * (d + gap)
            if self.shown(y, y + d + 18):
                on = i == self.slot
                hot = self.hover_key == f"slot{i}"
                self.rrect(p, (bx, y, bx + d, y + d), 12, (255, 255, 255, 60 if hot else 34 if on else 18))
                if r:
                    self.icon_pic(p, db.relics.get(r["id"], {}).get("icon"), (bx + 6, y + 6, bx + d - 6, y + d - 6),
                                  round_=False)
                else:
                    p.icon(bx + d / 2, y + d / 2, "", 12, FAINT)
                if on:
                    p.outline((bx, y, bx + d, y + d), 12, GOLD + (255,), 2)
                p.text(bx + d / 2, y + d + 9, self.fit(_(SLOT_SHORT[D.SLOTS[i]]), 8, "", d + gap), 8,
                       fill=WHITE if on else FAINT, anchor="center")
                self.hits.append(((bx, y, bx + d, y + d + 18), lambda i=i: (setattr(self, "slot", i), self.redraw()),
                                  f"slot{i}"))
        y += d + 30
        i = self.slot
        r = b["relics"][i]
        slot_name = _(SLOT_FULL[D.SLOTS[i]])
        if not r:
            if self.shown(y, y + 56):
                self.rrect(p, (x, y, x + w, y + 56), 14, (255, 255, 255, 18))
                p.text(x + 18, y + 28, self.fit(_("{slot}: empty").format(slot=slot_name), 11, "semi", w - 130), 11, "semi", fill=DIM,
                       anchor="w")
                pb = (x + w - 96, y + 14, x + w - 10, y + 42)
                self.small_pill(p, pb, _("Choose set"), True, "pick-set")
                self.hits.append(((x, y, x + w, y + 56), lambda: self.open_picker("set", slot=i), "pick-set"))
            return y + 68
        info = db.relics.get(r["id"], {})
        s = db.relic_sets.get(info.get("set_id"), {})
        y = self.chooser(p, x, y, w, info.get("icon"), s.get("name", "?"), slot_name,
                         lambda: self.open_picker("set", slot=i), "pick-set",
                         extra=(_("Empty"), lambda: self.set_relic_set(i, None), "set-rm"))
        mv = D.main_affix_value(db, r)
        mname = db.prop(mv["type"]).get("name", mv["type"]) if mv else "?"
        mval = D.fmt_prop(db, mv["type"], mv["value"]) if mv else ""
        y = self.stepper(p, x, y, w, _("Main stat"), f"{mname}  {mval}", lambda d: self.cycle_main(i, d), "main",
                         value_w=190)
        y = self.numfield(p, x, y, w, _("Level"), f"rl{i}", r["level"],
                          lambda t: self.set_field(f"relics.{i}.level", max(0, min(15, int(t)))),
                          lambda d: self.set_field(f"relics.{i}.level", max(0, min(15, r["level"] + d))))
        y += 4
        y = self.header(p, x, y, _("Substats"))
        if self.shown(y - 8, y + 10):
            p.text(x + w - 152, y - 2, self.fit(_("Rolls"), 8, "", 60), 8, fill=FAINT, anchor="center")
            p.text(x + w - 40, y - 2, self.fit(_("Value"), 8, "", 60), 8, fill=FAINT, anchor="center")
        y += 10
        subs = r.get("subs", [])
        for k in range(4):
            sub = subs[k] if k < len(subs) else None
            a = sub and D.sub_affix_info(db, r, sub)
            name = db.prop(a["property"]).get("name", a["property"]) if a else "—"
            cy = y + 14
            if self.shown(y, y + 28):
                p.text(x + 101, cy, self.fit(name, 9, "semi", 140), 9, "semi", anchor="center")
            self.arrows(p, x + 12, x + 190, cy, lambda d, k=k: self.cycle_sub(i, k, d), f"sub{k}")
            if sub and a:
                if self.shown(y, y + 28):
                    p.text(x + w - 152, cy, str(sub["cnt"]), 10, "semi", anchor="center")
                self.arrows(p, x + w - 184, x + w - 120, cy, lambda d, k=k: self.set_rolls(i, k, d), f"cnt{k}")
                pct = db.prop(a["property"]).get("percent")
                shown_v = f"{sub['value'] * 100:.2f}".rstrip("0").rstrip(".") if pct else f"{sub['value']:.2f}".rstrip("0").rstrip(".")

                def apply(t, k=k, pct=pct):
                    v = float(t.replace(",", ".").replace("%", ""))
                    self.build["relics"][i]["subs"][k]["value"] = v / 100 if pct else v
                    self.edited()
                if self.shown(y, y + 28):
                    self.entry(f"sv{i}.{k}", (x + w - 76, y + 2, x + w - 4, y + 26), shown_v + ("%" if pct else ""),
                               apply, width_chars=6)
            y += 36
        if self.shown(y, y + 34):
            p.text(x, y + 6, _("Rolls set a typical value; type the game's exact value to override it."), 8, fill=FAINT,
                   width=w)
        return y + 50

    def ed_card(self, p, x, y, w):
        o = self.opts

        def setopt(k, v):
            o[k] = v
            if k in ("style", "exportWidth"):
                self.cfg[k] = v
            self.redraw_later()
        y = self.seg(p, x, y, w, _("Style"), [("showcase", _("Showcase")), ("default", _("Default"))], o["style"],
                     lambda v: setopt("style", v), "style")
        y = self.seg(p, x, y, w, _("PNG size"), EXPORTS, o["exportWidth"], lambda v: setopt("exportWidth", v), "ew")
        y = self.switch(p, x, y, w, _("Substat roll counts"), o["rollCounts"],
                        lambda: setopt("rollCounts", not o["rollCounts"]), "rolls")
        y = self.switch(p, x, y, w, _("Show player and UID"), o["showPlayer"],
                        lambda: setopt("showPlayer", not o["showPlayer"]), "player")
        y = self.textfield(p, x, y, w, _("Player name"), "nick", self.meta.get("nickname", ""),
                           lambda t: self.meta.__setitem__("nickname", t))
        y = self.textfield(p, x, y, w, _("UID"), "uid", str(self.meta.get("uid", "")),
                           lambda t: self.meta.__setitem__("uid", t))
        y = self.textfield(p, x, y, w, _("Subtitle"), "subtitle", o.get("subtitle", ""), lambda t: setopt("subtitle", t))
        y += 6
        y = self.header(p, x, y, _("Art"))
        y = self.stepper(p, x, y, w, _("Zoom"), f"{o['zoom']:.2f}×",
                         lambda d: setopt("zoom", round(max(0.6, min(2.5, o["zoom"] + d * 0.05)), 2)), "zoom")
        y = self.stepper(p, x, y, w, _("Move left / right"), f"{o['offX']:+d} px",
                         lambda d: setopt("offX", max(-400, min(400, o["offX"] + d * 5))), "offx")
        y = self.stepper(p, x, y, w, _("Move up / down"), f"{o['offY']:+d} px",
                         lambda d: setopt("offY", max(-400, min(400, o["offY"] + d * 5))), "offy")
        bb = (x, y + 2, x + 150, y + 30)
        self.small_pill(p, bb, _("Reset the art"), False, "art-reset")
        self.hit(bb, lambda: (o.update(zoom=1, offX=0, offY=0), self.redraw_later()), "art-reset")
        y += 44
        y = self.seg(p, x, y, w, _("Game text"), list(D.LANGS.items()), self.db.lang, self.set_lang, "lang")
        return y

    # ---- picker (over the preview)
    def draw_picker(self, p: Paint, box):
        x0, y0, x1, y1 = box
        self.vis = (-1e9, 1e9)
        self.hits.append(((x0, y0, x1, y1), lambda: None, None))    # the panel hides what is under it
        p.glass((x0 + 8, y0 + 8, x1 - 8, y1 - 8), 18, tint=(22, 16, 58, 215))
        pk = self.picker
        X, Y = x0 + 30, y0 + 26
        titles = {"char": _("Character"), "lc": _("Light cone"), "set": _("Relic set"), "open": _("Open")}
        p.text(X, Y, titles[pk["kind"]], 14, "semi")
        p.rect((X + 1, Y + 32, X + 19, Y + 35), YELLOW + (255,))
        cx = x1 - 40
        hot = self.hover_key == "pk-close"
        p.circle(cx, Y + 14, 34, (255, 255, 255, 60 if hot else 30))
        p.icon(cx, Y + 14, "", 10)
        self.hits.append(((cx - 17, Y - 3, cx + 17, Y + 31), self.close_picker, "pk-close"))
        if pk["kind"] == "open":
            return self.draw_open(p, (x0 + 8, y0 + 8, x1 - 8, y1 - 8))

        def search(t):
            pk["q"] = t
            pk["scroll"] = 0
        self.entry("picker-q", (X + 180, Y + 2, cx - 34, Y + 28), pk["q"], search)
        e = self.entries["picker-q"][0]
        if not getattr(e, "_live", False):         # filter while typing
            e.bind("<KeyRelease>", self.on_search, add="+")
            e._live = True
        p.icon(X + 166, Y + 15, "", 10, FAINT)
        items = self.picker_items()
        tw, th, gap = 112, 138, 12
        gx0, gy0 = X, Y + 56
        cols = max(1, int((x1 - 8 - 22 - gx0 + gap) // (tw + gap)))
        rows_vis = max(1, int((y1 - 8 - 16 - gy0 + gap) // (th + gap)))
        rows = (len(items) + cols - 1) // cols
        pk["scroll"] = max(0, min(pk["scroll"], rows - rows_vis))
        if not items:
            p.text((x0 + x1) / 2, (gy0 + y1) / 2, _("Nothing matches."), 12, fill=DIM, anchor="center")
        for idx in range(pk["scroll"] * cols, min(len(items), (pk["scroll"] + rows_vis) * cols)):
            key, label, sub, icon, fn = items[idx]
            r, c = divmod(idx - pk["scroll"] * cols, cols)
            tx, ty = gx0 + c * (tw + gap), gy0 + r * (th + gap)
            hk = f"pk:{key}"
            hot = self.hover_key == hk
            self.rrect(p, (tx, ty, tx + tw, ty + th), 14, (255, 255, 255, 46 if hot else 18))
            if hot:
                p.outline((tx, ty, tx + tw, ty + th), 14, GOLD + (220,), 1)
            self.icon_pic(p, icon, (tx + 20, ty + 10, tx + tw - 20, ty + 10 + tw - 40), round_=pk["kind"] == "char")
            p.text(tx + tw / 2, ty + tw - 16, self.fit(label, 8, "semi", tw - 10), 8, "semi", anchor="n")
            p.text(tx + tw / 2, ty + th - 10, self.fit(sub, 7, "", tw - 10), 7, fill=FAINT, anchor="s")
            self.hits.append(((tx, ty, tx + tw, ty + th), fn, hk))
        if rows > rows_vis:
            p.text(x1 - 30, y1 - 22, _("Rows {a}-{b} of {n} · scroll").format(a=pk["scroll"] + 1, b=min(rows, pk["scroll"] + rows_vis),
                                                                          n=rows), 8, fill=FAINT, anchor="e")

    def draw_open(self, p: Paint, box):
        x0, y0, x1, y1 = box
        X = x0 + 22
        colw = (x1 - x0 - 44 - 24) / 2
        y = y0 + 70
        # left: HoYoLAB + Enka saves; right: builds + files
        p.text(X, y, self.fit(_("Showcases saved on this PC"), 11, "semi", colw), 11, "semi")
        y += 30
        rows = [("hoyolab", n, f"HoYoLAB · UID {n}", d) for n, d in H.saved(H.HOYO_DIR)] + \
               [("enka", n, f"Enka · UID {n}", d) for n, d in H.saved(H.ENKA_DIR)]
        for kind, name, label, date in rows[:12]:
            k = f"op:{kind}:{name}"
            hot = self.hover_key == k
            self.rrect(p, (X, y, X + colw, y + 40), 10, (255, 255, 255, 46 if hot else 18))
            p.text(X + 14, y + 20, label, 10, "semi", anchor="w")
            p.text(X + colw - 14, y + 20, date, 8, fill=FAINT, anchor="e")
            self.hits.append(((X, y, X + colw, y + 40),
                              lambda kind=kind, name=name: (self.load_saved(kind, name), self.close_picker()), k))
            y += 46
        if not rows:
            p.text(X, y + 6, self.fit(_("None yet: My HoYoLAB saves each fetch here."), 9, "", colw), 9, fill=FAINT)
            y += 30
        y += 14
        p.text(X, y, self.fit(_("HoYoLAB UID"), 11, "semi", 112), 11, "semi")
        self.entry("uid-open", (X + 120, y - 2, X + 260, y + 24), str(self.cfg.get("uid", "")),
                   lambda t: self.cfg.__setitem__("uid", t.strip()), width_chars=10)
        p.text(X, y + 34, self.fit(_("Empty = the account linked to your login."), 8, "", colw), 8, fill=FAINT)
        if not H.has_login():
            p.text(X, y + 54, _("No login saved: run set-hoyolab-login.bat in the Card_Maker folder."), 8, fill=RED, width=colw)

        RX = X + colw + 24
        y = y0 + 70
        p.text(RX, y, self.fit(_("Your saved builds"), 11, "semi", colw), 11, "semi")
        y += 30
        builds = H.saved(H.BUILD_DIR)
        for name, date in builds[:12]:
            k = f"ob:{name}"
            hot = self.hover_key == k
            self.rrect(p, (RX, y, RX + colw, y + 40), 10, (255, 255, 255, 46 if hot else 18))
            p.text(RX + 14, y + 20, self.fit(name, 10, "semi", colw - 150), 10, "semi", anchor="w")
            p.text(RX + colw - 52, y + 20, date, 8, fill=FAINT, anchor="e")
            self.hits.append(((RX, y, RX + colw - 44, y + 40),
                              lambda name=name: (self.load_saved("build", name), self.close_picker()), k))
            dk = f"del:{name}"
            dh = self.hover_key == dk
            p.circle(RX + colw - 22, y + 20, 26, (255, 120, 120, 90) if dh else (255, 255, 255, 24))
            p.icon(RX + colw - 22, y + 20, "", 9, WHITE if dh else FAINT)
            self.hits.append(((RX + colw - 36, y + 6, RX + colw - 8, y + 34),
                              lambda name=name: (self.delete_build(name), self.redraw()), dk))
            y += 46
        if not builds:
            p.text(RX, y + 6, self.fit(_("None yet: Save build (Ctrl+S) puts one here."), 9, "", colw), 9, fill=FAINT)
            y += 30
        y += 14
        for i, (lab, fn) in enumerate(((_("Load a JSON file…"), self.import_json), (_("Save as JSON file…"), self.export_json))):
            bb = (RX + i * (colw / 2 + 4), y, RX + i * (colw / 2 + 4) + colw / 2 - 4, y + 32)
            self.small_pill(p, bb, lab, False, f"json{i}")
            self.hits.append((bb, lambda fn=fn: (self.close_picker(), fn()), f"json{i}"))

    # ---- exports page
    def results(self) -> list[Path]:
        d = self.out_dir()
        if not d.is_dir():
            return []
        return sorted((f for f in d.iterdir() if f.suffix.lower() == ".png"), key=lambda f: f.stat().st_mtime,
                      reverse=True)

    def res_thumb(self, f: Path, px: int):
        key = (str(f), px)
        if key not in self._res_thumbs:
            try:
                with Image.open(f) as im:
                    size = im.size
                    im.thumbnail((px * 2, px), Image.LANCZOS)
                    self._res_thumbs[key] = (im.convert("RGBA"), size)
            except OSError:
                self._res_thumbs[key] = None
        return self._res_thumbs[key]

    def layout_results(self, p, box):
        x0, y0, x1, y1 = box
        files = self.results()
        p.text(x0 + 22, y0 + 16, _("Exported cards"), 12, "semi")
        p.rect((x0 + 23, y0 + 44, x0 + 41, y0 + 47), YELLOW + (255,))
        p.text(x1 - 22, y0 + 20, self.fit(_("Click one to open it"), 9, "", x1 - x0 - 200), 9, fill=FAINT, anchor="ne")
        if not files:
            p.text((x0 + x1) / 2, (y0 + y1) / 2, _("No cards in this folder yet."), 13, "semi", fill=DIM, anchor="center")
            return
        tw, th, gap = 380, 196, 18
        cols = max(1, int((x1 - x0 - 44 + gap) // (tw + gap)))
        rows_vis = max(1, int((y1 - y0 - 70 + gap) // (th + gap)))
        rows = (len(files) + cols - 1) // cols
        self.res_scroll = max(0, min(self.res_scroll, rows - rows_vis))
        for idx in range(self.res_scroll * cols, min(len(files), (self.res_scroll + rows_vis) * cols)):
            f = files[idx]
            r, c = divmod(idx - self.res_scroll * cols, cols)
            tx, ty = x0 + 22 + c * (tw + gap), y0 + 64 + r * (th + gap)
            hot = self.hover_key == f"res{idx}"
            self.rrect(p, (tx, ty, tx + tw, ty + th), 14, (255, 255, 255, 40 if hot else 20))
            if hot:
                p.outline((tx, ty, tx + tw, ty + th), 14, GOLD + (220,), 1)
            got = self.res_thumb(f, p.K(th - 60))
            if got:
                im, size = got
                pic = fit_picture(im, (p.K(tw - 16), p.K(th - 60)), p.K(10), cover=False)
                p.composite(pic, p.K(tx + 8), p.K(ty + 8))
                p.text(tx + 10, ty + th - 44, self.fit(f.name, 9, "semi", tw - 20), 9, "semi")
                p.text(tx + 10, ty + th - 24, f"{size[0]} × {size[1]}", 8, fill=FAINT)
            self.hits.append(((tx, ty, tx + tw, ty + th), lambda f=f: os.startfile(f), f"res{idx}"))

    # ---- bottom
    # ------------------------------------------------------------ first use: the game data download
    def can_close(self) -> bool:
        job = (self.dl or {}).get("job")
        if job is None or not job.running:
            return True
        if not messagebox.askyesno(_("Card Maker"), _("The Star Rail game data is still downloading. Stop the download and close?"),
                                   parent=self):
            return False
        job.cancel()
        return True

    def start_download(self):
        if (self.dl or {}).get("state") == "run":
            return
        self.dl = {"state": "run", "done": 0, "total": 0}
        self.busy = _("Listing the files on GitHub…")

        def work(job):
            return DL.download(progress=job.progress, stop=job.stop)

        def progress(done, total):
            self.dl.update(done=done, total=total)
            self.busy = (_("Downloading… {done} / {total} MB").format(done=round(done / 2 ** 20), total=round(total / 2 ** 20))
                         if total else _("Downloading… {done} MB").format(done=round(done / 2 ** 20)))
            self.redraw_later()

        def done(n):
            self.busy = ""
            try:
                self.start_data()
            except Exception as e:
                self.dl = {"state": "err", "error": _("The game data was downloaded but could not be read: {error}").format(error=e)}
                self.say(self.dl["error"], "err")
                return
            self.dl = None
            self.page = "card"
            self._base = None
            self.say(ngettext("Game data downloaded ({n} file).", "Game data downloaded ({n} files).", n).format(n=n), "ok")

        def failed(e):
            self.busy = ""
            kind = getattr(e, "kind", "bad")
            detail = str(e)
            text = {"offline": _("Could not reach GitHub. Check your internet connection, then click Try again."),
                    "http": _("GitHub refused the download ({error}). Try again later.").format(error=detail),
                    "space": _("Not enough free disk space for the game data ({error}).").format(error=detail),
                    "disk": _("Could not write the game data: {error}").format(error=detail),
                    "cancelled": _("Download cancelled. Nothing was changed."),
                    }.get(kind) or _("The download could not be used: {error}").format(error=detail)
            self.dl = {"state": "err", "error": text, "kind": kind}
            self.say(text, "" if kind == "cancelled" else "err")

        self.dl["job"] = Job(self, work, on_progress=progress, on_done=done, on_error=failed)
        self.redraw_later()

    def cancel_download(self):
        job = (self.dl or {}).get("job")
        if job is not None and job.running:
            job.cancel()
            self.busy = _("Stopping the download…")
            self.redraw_later()

    def layout_setup(self, p: Paint, w: float, h: float):
        """The page shown instead of the card until data/StarRailRes is downloaded."""
        draw_switch(self, p, "cards")
        x0 = 128
        title = self.fit(_("Card Maker"), 30, "semi", max(200, w - 128 - 60))
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        bx0, by0, bx1, by1 = self.panels(w, h)["setup"]
        X, W = bx0 + 28, min(bx1 - bx0 - 56, 760)
        y = by0 + 22
        p.text(X, y, self.fit(_("Star Rail game data"), 14, "semi", W), 14, "semi")
        p.rect((X + 1, y + 32, X + 19, y + 35), YELLOW + (255,))
        y += 52
        paras = [(_("Card Maker needs the Star Rail game data (about {size} MB), downloaded once from {source}.")
                  .format(size=DL.APPROX_MB, source=DL.SOURCE_URL), 12, WHITE),
                 (_("The files go to Card_Maker\\data\\StarRailRes and stay on this computer. After a game update, "
                    "run update-data.bat in the Card_Maker folder to get the new characters."), 10, DIM)]
        for text, size, color in paras:
            f = self.font(size, "")
            p.text(X, y, text, size, fill=color, width=W)
            y += self.text_height(text, f, W) + 14
        st = (self.dl or {}).get("state")
        if st == "run":                                   # progress bar
            done, total = self.dl.get("done", 0), self.dl.get("total", 0)
            y += 6
            self.rrect(p, (X, y, X + W, y + 10), 5, (255, 255, 255, 40))
            if total:
                self.rrect(p, (X, y, X + max(10, W * min(1.0, done / total)), y + 10), 5, YELLOW + (255,))
            y += 22
            p.text(X, y, self.fit(self.busy, 10, "", W), 10, fill=YELLOW_HEX)
        elif st == "err":
            f = self.font(10, "")
            err = self.dl.get("error", "")
            p.text(X, y, err, 10, fill=DIM if self.dl.get("kind") == "cancelled" else RED, width=W)
            y += self.text_height(err, f, W)
        self.draw_notices(p, self.panels(w, h)["notes"])
        if st == "run":
            self.big_button(p, w, h, _("Cancel download"), self.cancel_download, True, "make")
        else:
            self.big_button(p, w, h, _("Try again") if st == "err" else _("Download"), self.start_download, True, "make")

    def text_height(self, text: str, f: tkfont.Font, width: float) -> float:
        """Height (units) text takes wrapped at width units: lines counted word by word, as the canvas wraps."""
        px = width * self.k
        lines = 0
        for para in text.split("\n"):
            lines += 1
            cur = ""
            for word in para.split(" "):
                trial = f"{cur} {word}" if cur else word
                if cur and f.measure(trial) > px:
                    lines += 1
                    cur = word
                else:
                    cur = trial
        return lines * f.metrics("linespace") / self.k

    def draw_notices(self, p, box):
        nx0, ny0, nx1, ny1 = box
        p.text(nx0 + 22, ny0 + 12, _("Notices"), 12, "semi")
        p.rect((nx0 + 23, ny0 + 40, nx0 + 41, ny0 + 43), YELLOW + (255,))
        kind = getattr(self, "msg_kind", "")
        idle = (_("Click Download to get the game data.") if self.page == "setup"
                else _("Click “My HoYoLAB” for your characters, Open… for a saved one, or New build."))
        text = self.busy or self.message or idle
        color = YELLOW_HEX if self.busy else RED if kind == "err" else DIM
        p.text(nx0 + 22, ny0 + 52, text, 10, fill=color, width=nx1 - nx0 - 44)

    def big_button(self, p, w, h, label, fn, ready=True, key="make"):
        bw, bh = 320, 74
        bx, by = w - 36 - 74 - 18 - bw, h - 24 - bh - 12
        hot = self.hover_key == key
        color = ((YELLOW_HI if hot else YELLOW) + (255,)) if ready else (120, 112, 150, 255)
        p.pill((bx, by, bx + bw, by + bh), color, ink_circle=True)
        p.icon(bx + bh / 2 + bh * 0.12, by + bh / 2, "", 13, YELLOW_HEX if ready else "#8a84a8")
        p.text(bx + bh + (bw - bh) / 2 - 6, by + bh / 2, self.fit(label, 17, "semi", bw - bh - 24), 17, "semi",
               fill=YELLOW_INK if ready else "#3b3656", anchor="center")
        self.hits.append(((bx, by, bx + bw, by + bh), fn, key))

    def round_button(self, p, cx, cy, icon, fn, key):
        p.circle(cx, cy, 74, (40, 36, 70, 235 if self.hover_key == key else 200))
        p.icon(cx, cy, icon, 17, WHITE if self.hover_key == key else DIM)
        self.hits.append(((cx - 37, cy - 37, cx + 37, cy + 37), fn, key))
