"""Video Maker's model and the helpers its pages share (takes, slots, recorder folders, clip pictures)."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from studio.i18n import _, N_
from .. import identify as idf
from ..engine import IMAGE_EXT
from ..engine import PresetBook, Project, default_rules_path, probe
from ..rules import MUSIC_DURING, SECTIONS, parse_repeat
from studio.look import WHITE, UI, YELLOW_HEX


APP_DIR = Path(__file__).resolve().parent.parent.parent
THUMBS = APP_DIR / "study" / "cache" / "thumbs"
RECORDER_CONFIG = APP_DIR / "Recorder" / "config.json"

SIDE_COL = 380                         # the right column of a page (notices, tools)
STEPS = [("video", N_("Recordings")), ("card", N_("Card")), ("clips", N_("Clips")), ("music", N_("Music")),
         ("render", N_("Render")), ("done", N_("Done"))]       # (page key, label: translated where drawn)


# ================================================================ model

@dataclass
class Rec:
    path: str
    ident: idf.Identity | None = None
    thumb: str = ""
    mtime: float = 0.0


@dataclass
class Slot:
    """One place in the video: a team's presentation clip, or a fight."""
    key: str
    title: str
    kind: str                 # team / fight
    takes: list[Rec] = field(default_factory=list)
    chosen: str = ""          # path


def boss_name(ident) -> str:
    """The fight's boss, as the takes are grouped by it: the card's / boss list's name, else the OCR's, cleaned
    (a stray "•" from the phase dots must not make a second fight of the same boss)."""
    return idf.clean_name(ident.boss or ident.boss_read or "")


def take_rank(r) -> tuple:
    """Best take first: a run that reached its results screen beats any unfinished one (an unfinished
    take's HUD can show a higher number than the final one, e.g. SUPERSTRING's Bonus Pts count down),
    then the score, then the newest."""
    return (bool(r.ident.finished), r.ident.score or 0, r.mtime)


def default_take(slot: Slot) -> str:
    if not slot.takes:
        return ""
    if slot.kind == "fight":
        return max(slot.takes, key=take_rank).path
    return max(slot.takes, key=lambda r: r.mtime).path


GAMES = [("BH3", "Honkai Impact 3rd"), ("StarRail", "Star Rail")]   # recorder sub-folder (game exe), label
GAME_OF = {"BH3": "HI3", "StarRail": "HSR"}   # recorder sub-folder -> game (rules.json "game" / "tags_game")


def short_path(p) -> str:
    parts = Path(p).parts
    return str(p) if len(parts) <= 4 else "…\\" + "\\".join(parts[-2:])


def recorder_settings() -> dict:
    try:
        return json.loads(RECORDER_CONFIG.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def recorder_base() -> str:
    """The folder the recorder saves clips in (its config.json's output_dir; one sub-folder per game)."""
    return str(Path(recorder_settings().get("output_dir") or Path.home() / "Videos" / "Honkai Recorder"))


def set_recorder_base(folder: str) -> str:
    """Change where the recorder saves clips. A running recorder picks it up at its next save.
    Returns an error message, or ""."""
    if RECORDER_CONFIG.exists():
        try:
            cfg = json.loads(RECORDER_CONFIG.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            return _("Recorder\\config.json can't be read ({error}): fix it first.").format(error=e)
        except OSError as e:
            return _("Recorder\\config.json can't be read: {error}").format(error=e)
    else:
        cfg = {}
    cfg["output_dir"] = str(Path(folder))
    try:
        RECORDER_CONFIG.write_text(json.dumps(cfg, indent=4), encoding="utf-8")
    except OSError as e:
        return _("Recorder\\config.json can't be written: {error}").format(error=e)
    return ""


def recorder_folder(exe: str = "BH3") -> str:
    """Where the recorder saves this game's clips: <output_dir>\\<exe> (its config.json)."""
    try:
        cfg = json.loads(RECORDER_CONFIG.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        cfg = {}
    base = Path(recorder_base())                  # (the Recorder's own default when output_dir isn't set)
    return str(base / exe) if cfg.get("organize_by_app", True) else str(base)


def thumb_for(rec: Rec) -> str:
    """A picture of the recording: fights at 40 %, team screens at 30 %, cached."""
    THUMBS.mkdir(parents=True, exist_ok=True)
    st = Path(rec.path).stat()
    out = THUMBS / (hashlib.md5(f"{rec.path}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:16] + ".jpg")
    if not out.exists():
        dur = rec.ident.duration if rec.ident else 0
        at = dur * (0.3 if rec.ident and rec.ident.kind == "team" else 0.4)
        img = idf.grab(rec.path, at)
        if img is None:
            return ""
        img.resize((640, 360), Image.LANCZOS).save(out, quality=88)
    return str(out)


def fmt_len(sec: float) -> str:
    m, s_ = divmod(max(0.0, sec), 60)
    return f"{int(m)}:{s_:04.1f}"


def clip_thumb(path: str, at: float) -> str:
    """A picture of any video at `at` seconds, cached like the takes' pictures."""
    THUMBS.mkdir(parents=True, exist_ok=True)
    st = Path(path).stat()
    out = THUMBS / (hashlib.md5(f"{path}|{st.st_size}|{int(st.st_mtime)}|clip".encode()).hexdigest()[:16] + ".jpg")
    if not out.exists():
        img = idf.grab(path, at)
        if img is None:
            return ""
        img.resize((640, 360), Image.LANCZOS).save(out, quality=88)
    return str(out)


PRESET_NAMES = {"MEMORIAL": "Memorial Arena", "SUPERSTRING": "Superstring", "STARWARD": "Starward",
                "ANOMALY": "Anomaly Arbitration", "ODYSSEY": "Odyssey"}


class ProjectPage:
    """Recordings' helpers shared by several pages (Clips, Music, Render, Done): the project, its media, the rules sheet,
    the sound settings. A mixin of videomaker.launcher.Recordings (no __init__)."""
    SECTION_COLORS = {"intro": (150, 120, 255), "card": (246, 215, 122), "content": (100, 175, 255),
                      "characters": (255, 135, 205), "outro": (150, 120, 255)}

    def clips_project(self, cols) -> Project | None:
        """The project being edited (re-read when its file changed, e.g. saved by Video Maker's window)."""
        path = self.find_project(cols)
        if not path or not Path(path).exists():
            self.cproj = None
            return None
        key = (path, Path(path).stat().st_mtime)
        if key != self.cproj_key:
            try:
                self.cproj = Project.load(path)
            except Exception as e:
                self.cproj, self.message = None, _("⚠ Can't read {name}: {error}").format(name=Path(path).name, error=e)
                return None
            self.cproj_key = key
            self.project_path = path
        return self.cproj

    def save_clips(self):
        if self.cproj and self.cproj_key[0]:
            self.cproj.save(self.cproj_key[0])
            self.cproj_key = (self.cproj_key[0], Path(self.cproj_key[0]).stat().st_mtime)

    def clip_rules(self):
        """The preset's rules; rules.json is read again when it changes."""
        path = default_rules_path()
        mt = path.stat().st_mtime if path.exists() else 0
        if getattr(self, "_rules_mt", None) != mt:
            try:
                self.book = PresetBook(path)
            except Exception as e:
                self.message = _("⚠ rules.json: {error}").format(error=e)
            self._rules_mt = mt
        pr = self.cproj.preset if self.cproj else ""
        return self.book.ruleset(pr) if pr in self.book.presets else None

    def clip_media(self, files):
        """Length + picture of each file, read in the background (ffmpeg), then the page is drawn again."""
        missing = [f for f in files if f not in self.cinfo]
        if not missing or self.cbusy:
            return
        self.cbusy = True

        def work():
            for f in missing:
                try:
                    info = probe(f)
                except Exception:
                    info = None
                thumb = ""
                try:
                    if Path(f).suffix.lower() in IMAGE_EXT:
                        thumb = f
                    elif info and info.has_video:
                        thumb = clip_thumb(f, (info.duration or 0) * 0.3)
                except Exception:
                    pass
                self.calls.put(lambda f=f, i=info, t=thumb: (self.cinfo.__setitem__(f, i), self.cthumb.__setitem__(f, t),
                                                             self.redraw_later()))
            self.calls.put(lambda: setattr(self, "cbusy", False))
        threading.Thread(target=work, daemon=True).start()

    def clip_rows(self, rules) -> dict:
        """section -> [(file, info, cut, kept seconds in the video)]"""
        img_dur = float(self.cproj.settings.get("image_duration", 4) or 4)
        out = {}
        for sec in SECTIONS:
            files = getattr(self.cproj, sec)
            cuts = rules.section_cuts(files, sec) if rules else [None] * len(files)
            rows = []
            for f, cut in zip(files, cuts):
                info = self.cinfo.get(f)
                kept = None
                if info and cut:
                    kept = (cut.duration or img_dur) if info.is_image else cut.output_length(info.duration)
                rows.append((f, info, cut, kept))
            out[sec] = rows
        return out

    # ------------------------------------------------------------ ✎: the page's rules in a sheet over it
    def edit_rules(self):
        """Clips: the preset's cut rules. Music: its music rules and music defaults. Saved into rules.json."""
        from studio import sheet as sh
        from ..rules import RuleSet
        proj = self.cproj
        preset = proj.preset if proj else self.preset()
        path = default_rules_path()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            pr = data["presets"][preset]
        except Exception as e:
            self.message = _("⚠ Can't open the rules of {preset}: {error}").format(preset=preset or _("this run"), error=e)
            return self.redraw()
        rules = pr.setdefault("rules", [])
        is_music = lambda r: r.get("section") == "music"
        name = PRESET_NAMES.get(preset, preset.title())

        def write(new_rules, music=None):
            RuleSet(new_rules)                                   # refuses rules the renderer can't use
            pr["rules"] = new_rules
            if music is not None:
                pr["music"] = music
            bak = path.with_suffix(".json.bak")
            if not bak.exists():                                  # the hand-written file, kept once
                bak.write_bytes(path.read_bytes())
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        if self.page == "music":
            rows = []
            for r in rules:
                if is_music(r):
                    m = {k: v for k, v in r.items() if k not in ("play", "during", "start", "duration", "section")}
                    m["_uses"] = copy.deepcopy(r.get("play")) or [{k: r[k] for k in ("during", "start", "duration")
                                                                   if k in r}]
                    m["_play"] = "play" in r
                    rows.append(m)
            music = copy.deepcopy(pr.get("music", {}))
            during = list(MUSIC_DURING)
            groups = [
                sh.Rows(_("Music rules"), rows, [sh.Field("name", _("Name"), "text", 260), sh.Field("match", _("File name"), "text", 150),
                                                 sh.Field("volume", _("Volume"), "num", 60), sh.Field("repeat", _("Repeat"), "text", 60)],
                        new={"name": "New music rule", "match": "*", "volume": 0.5,
                             "_uses": [{"during": "content", "start": "0:00", "duration": 0}]},
                        sub=sh.Sub("_uses", [sh.Field("during", _("Plays during"), "choice", 150, tuple(during)),
                                             sh.Field("start", _("from"), "time", 64),
                                             sh.Field("duration", _("for (s, 0 = all)"), "num", 60)],
                                   {"during": "content", "start": "0:00", "duration": 0}, _("part")),
                        note=_("The first rule whose file name matches a track is used (* = any). Repeat: 1, 2, 3… or fill.")),
                sh.Form(_("Music defaults of new projects"), music, [
                    sh.Field("volume", _("Music volume"), "num", 70, hint="0 - 1"),
                    sh.Field("during", _("Plays during"), "choice", 170, tuple(during)),
                    sh.Field("loop", _("Loop the music"), "bool"),
                    sh.Field("fade_in", _("Fade in"), "num", 70, hint="s"),
                    sh.Field("fade_out", _("Fade out"), "num", 70, hint="s"),
                    sh.Field("duck.threshold_db", _("Ducking threshold"), "num", 70, hint="dB"),
                    sh.Field("duck.ratio", _("Ducking ratio"), "num", 70),
                    sh.Field("duck.attack_ms", _("Ducking attack"), "num", 70, hint="ms"),
                    sh.Field("duck.release_ms", _("Ducking release"), "num", 70, hint="ms"),
                    sh.Field("loudness_lufs", _("Loudness target"), "num", 70, hint=_("LUFS, -14 = YouTube, 0 = off"))]),
            ]

            def save():
                out = []
                for m in rows:
                    r = {k: v for k, v in m.items() if not k.startswith("_")}
                    if r.get("repeat") not in (None, ""):
                        parse_repeat(r["repeat"])
                    r["section"] = "music"
                    uses = [u for u in m.get("_uses", []) if u]
                    if len(uses) == 1 and not m.get("_play"):
                        r.update(uses[0])
                    elif uses:
                        r["play"] = uses
                    out.append(r)
                write([r for r in rules if not is_music(r)] + out, music)
            title = _("{name}: music").format(name=name)
            sub = _("Which part of each track plays where, and the preset's sound. Saved in rules.json.")
        else:
            rows = [copy.deepcopy(r) for r in rules if not is_music(r)]
            for r in rows:
                r.setdefault("section", "any")
            secs = ("any",) + tuple(SECTIONS)
            groups = [sh.Rows(_("Cut rules"), rows, [
                sh.Field("name", _("Name"), "text", 250), sh.Field("section", _("Part"), "choice", 110, secs),
                sh.Field("match", _("File name"), "text", 110), sh.Field("start", _("Start"), "time", 60),
                sh.Field("end", _("End"), "time", 60), sh.Field("duration", _("Length"), "num", 60),
                sh.Field("speed", _("Speed"), "num", 52), sh.Field("volume", _("Volume"), "num", 52),
                sh.Field("mute", _("Mute"), "bool", 46)],
                new={"name": "New rule", "section": "content", "match": "*"},
                note=_("Top to bottom, the first rule that matches a file cuts it. End below 0 = seconds before the clip's end."))]

            def save():
                out = []
                for r in rows:
                    r = dict(r)
                    if r.get("section") == "any":
                        r.pop("section")
                    out.append(r)
                write(out + [r for r in rules if is_music(r)])
            title = _("{name}: cuts").format(name=name)
            sub = _("How each clip is cut, per part of the video. Saved in rules.json.")
        self.sheet = sh.Sheet(title, sub, groups, save)
        self.redraw()

    def close_sheet(self, saved=False):
        if self.sheet is None:
            return
        if not saved and self.sheet.popup:               # Escape closes an open picker first
            return self.sheet.close_popup()
        msg = self.sheet.saved_msg or _("Rules saved: the page uses them now.")
        self.sheet = None
        self.message = msg if saved else self.message
        self.redraw()

    def sound_entry(self, key, value):
        e = self.sentries.get(key)
        if e is None:
            box = tk.Frame(self.cv, bg="#1b1640", highlightthickness=1, highlightbackground="#4b4385",
                           highlightcolor=YELLOW_HEX)
            e = tk.Entry(box, bg="#1b1640", fg=WHITE, insertbackground=WHITE, relief="flat", bd=0, justify="right",
                         font=(UI, 10), highlightthickness=0, selectbackground="#5b4fc0", selectforeground=WHITE)
            e.pack(fill="both", expand=True, padx=round(6 * self.k), pady=round(2 * self.k))
            e.bind("<FocusIn>", lambda ev, b=box: b.configure(highlightbackground=YELLOW_HEX))
            e.bind("<FocusOut>", lambda ev, b=box: b.configure(highlightbackground="#4b4385"), add="+")
            e.bind("<Return>", lambda ev: (self.commit_sound(), self.redraw()))
            e.bind("<FocusOut>", lambda ev: self.commit_sound() and self.redraw_later(), add="+")
            e.frame, e.shown = box, None
            self.sentries[key] = e
        if e.shown != (self.cproj_key[0], value) and self.focus_get() is not e:
            e.delete(0, "end")
            e.insert(0, f"{value:g}" if isinstance(value, float) else str(value))
            e.shown = (self.cproj_key[0], value)
        return e

    def commit_sound(self) -> bool:
        """Typed sound settings -> the project (saved). True if something changed."""
        if not self.cproj:
            return False
        changed, bad = False, []
        for key, e in self.sentries.items():
            txt = e.get().strip().replace(",", ".")
            try:
                v = float(txt)
                v = int(v) if v == int(v) and "." not in txt else v
            except ValueError:
                bad.append(key)
                continue
            if self.cproj.settings.get(key) != v:
                self.cproj.settings[key] = v
                changed = True
            shown = f"{v:g}" if isinstance(v, float) else str(v)
            if txt != shown or e.get() != shown:          # "0,6" -> "0.6": show what was saved
                e.delete(0, "end")
                e.insert(0, shown)
            e.shown = (self.cproj_key[0], v)
        if changed:
            self.save_clips()
        if bad:
            self.message = _("⚠ Not a number: {list} (kept the old value)").format(list=", ".join(bad))
            for key in bad:
                self.sentries[key].shown = None
        return changed


    def folder_game(self) -> str:
        """The game shown ("HI3", "HSR"): the game pill of the recorder folder, else the game the recordings in
        the folder were read as. "" when nothing says (another folder, nothing read yet)."""
        for exe, _x in GAMES:
            if os.path.normcase(recorder_folder(exe)) == os.path.normcase(self.folder):
                return GAME_OF.get(exe, "")
        games = [r.ident.game for r in self.recs.values() if r.ident and r.ident.game]
        return max(set(games), key=games.count) if games else ""

    def preset_game(self, preset: str) -> str:
        """A rules.json preset's game: its description's "game", else its "tags_game"."""
        try:
            cfg = self.book.description(preset)[0]
        except Exception:
            return ""
        return cfg.get("game") or cfg.get("tags_game") or ""

    def find_project(self, cols) -> str:
        """The project of these takes: the one Make project just wrote, else the newest .vmproj of the preset
        that uses one of the chosen takes."""
        if self.project_path and Path(self.project_path).exists():
            return self.project_path
        chosen = {os.path.normcase(os.path.normpath(s.chosen)) for c in cols for s in c if s.chosen}
        best = ("", 0.0)
        for f in (APP_DIR / self.preset()).glob("*.vmproj") if self.preset() else []:
            try:
                content = json.loads(f.read_text(encoding="utf-8")).get("content", [])
            except Exception:
                continue
            if chosen & {os.path.normcase(os.path.normpath(c)) for c in content} and f.stat().st_mtime > best[1]:
                best = (str(f), f.stat().st_mtime)
        return best[0]
