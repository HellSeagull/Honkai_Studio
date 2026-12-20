"""Music step: the music tracks, the sound settings and the music picker."""
from __future__ import annotations

import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog

from PIL import Image

from studio.i18n import _, N_, ngettext
from ..engine import AUDIO_EXT
from ..engine import loops_in, per_clip_slots, probe
from ..rules import MUSIC_DURING, SECTIONS, during_sections, parse_repeat
from studio.look import YELLOW, YELLOW_HI, YELLOW_INK, WHITE, DIM, FAINT, UI, YELLOW_HEX, GOLD_HEX, Paint
from .common import APP_DIR, fmt_len


class MusicPage:
    """Music step: the music tracks, the sound settings and the music picker.
    A mixin of videomaker.launcher.Recordings (no __init__)."""
    # ================================================================ Music page
    TRACK_COLORS = [(255, 180, 90), (120, 220, 170), (255, 130, 200), (150, 170, 255), (240, 230, 120)]
    SOUND = [  # group, [(key, label, kind, hint)]
        (N_("VOLUME"), [("music_volume", N_("Music volume"), "num", "0 - 1"), ("clip_volume", N_("Clip sound"), "num", "0 - 1")]),
        (N_("MUSIC"), [("music_during", N_("Plays during"), "during", ""), ("music_loop", N_("Loop the music"), "bool", ""),
                       ("music_per_clip", N_("One track per clip"), "bool", ""),
                       ("music_fade_in", N_("Fade in"), "num", "s"), ("music_fade_out", N_("Fade out"), "num", "s")]),
        (N_("DUCKING  (music dips under the clips' sound)"),
         [("duck", N_("Duck under clips"), "bool", ""), ("duck_threshold_db", N_("Threshold"), "num", "dB"),
          ("duck_ratio", N_("Ratio"), "num", ""), ("duck_release_ms", N_("Release"), "num", "ms")]),
        (N_("LOUDNESS"), [("loudness_lufs", N_("Target"), "num", N_("LUFS, 0 = off"))]),
    ]

    def music_tracks(self, rules) -> list[dict]:
        """Every use of every music file: its cut, length, part of the video, repeat."""
        proj = self.cproj
        out = []
        for i, f in enumerate(proj.music):
            info = self.cinfo.get(f)
            cuts = rules.music_cuts(f) if rules else []
            for cut in cuts:
                if proj.music_repeat.get(f) not in (None, ""):
                    cut.repeat = parse_repeat(proj.music_repeat[f])
                length = None
                if info and info.duration:
                    start, length = cut.window(info.duration)
                out.append({"file": f, "i": i, "info": info, "cut": cut, "len": length,
                            "during": cut.during or proj.settings.get("music_during", "all")})
        return out

    def music_lanes(self, seq, tracks) -> list[dict]:
        """Where each part's music plays in the video, track by track (as the renderer does it)."""
        loop = bool(self.cproj.settings.get("music_loop", True))
        lanes = {}
        for t in tracks:
            lanes.setdefault(t["during"], []).append(t)
        out = []
        main = self.cproj.settings.get("music_during", "all")
        for during, ts in lanes.items():
            loop = bool(self.cproj.settings.get("music_loop", True)) and loops_in(during, main)
            lane = {"during": during, "range": None, "segs": [], "error": ""}
            out.append(lane)
            try:
                wanted = during_sections(during)
            except ValueError:
                lane["error"] = _("unknown part “{name}”").format(name=during)
                continue
            t0, m0, m1 = 0.0, None, None
            for sec, k in seq:
                if sec in wanted:
                    m0 = t0 if m0 is None else m0
                    m1 = t0 + k
                t0 += k
            if m0 is None or any(t["len"] is None for t in ts):
                continue
            lane["range"] = (m0, m1)
            slots = per_clip_slots(seq, during, len(ts)) if self.cproj.settings.get("music_per_clip") else None
            if slots:       # one track per content clip: cut (faded) at the clip's end, or looped to it
                for a, b, k in slots:
                    t = ts[k]
                    end = b if loop or t["len"] >= b - a else a + t["len"]
                    lane["segs"].append((a, end, t, True))
                continue
            span = m1 - m0
            fixed = sum(t["len"] * (t["cut"].repeat if isinstance(t["cut"].repeat, int) else 1)
                        for t in ts if t["cut"].repeat != "fill")
            fills = [t for t in ts if t["cut"].repeat == "fill"]
            slot = max(0.0, span - fixed) / len(fills) if fills else 0.0
            order = []
            for t in ts:
                n = slot if t["cut"].repeat == "fill" else t["len"] * (
                    t["cut"].repeat if isinstance(t["cut"].repeat, int) else 1)
                if n > 0.05:
                    order.append((t, n))
            x, first = 0.0, True
            while order and x < span - 0.05:
                for t, n in order:
                    if x >= span - 0.05:
                        break
                    lane["segs"].append((m0 + x, m0 + min(span, x + n), t, first))
                    x += n
                first = False
                if fills or not loop:
                    break
        return out

    def music_ribbon(self, cols) -> list[str]:
        proj = self.clips_project(cols)
        if not proj:
            return [_("Music"), _("no project yet")]
        rules = self.clip_rules()
        tracks = self.music_tracks(rules)
        total = sum(t["len"] or 0 for t in tracks)
        return [ngettext("{n} track", "{n} tracks", len(proj.music)).format(n=len(proj.music)),
                _("{length} of music").format(length=fmt_len(total)),
                _("plays during {part}").format(part=proj.settings.get("music_during", "all"))]

    def layout_music(self, p: "Paint", w: float, h: float, cols):
        proj = self.clips_project(cols)
        self.sound_box = None
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20)
        self.notices(p, w, h, self.message or _("The bars show where each track plays in the video. "
                                                   "Pick… chooses from your music library."))
        if not proj:
            p.text((px0 + px1) / 2, (py0 + py1) / 2 - 14, _("No project yet"), 15, "semi", anchor="center")
            p.text((px0 + px1) / 2, (py0 + py1) / 2 + 16, self.fit(_("Pick the takes on Recordings, then Make project."), 11, "", px1 - px0 - 40), 11,
                   fill=DIM, anchor="center")
            self.big_button(p, w, h, _("Recordings"), lambda: self.show_page("video"), True, "next")
            return
        rules = self.clip_rules()
        self.clip_media([f for sec in SECTIONS for f in getattr(proj, sec)] + list(proj.music))
        rows = self.clip_rows(rules)
        seq = [(sec, k) for sec in SECTIONS for *_x, k in rows[sec]]
        tracks = self.music_tracks(rules)
        ix0, ix1 = px0 + 24, px1 - 24

        # ---- timeline: the video, then one lane per part the music plays over
        y = py0 + 20
        gut = 120
        tx0, tx1 = ix0 + gut, ix1
        known = all(k is not None for _s, k in seq)
        total = sum(k or 0 for _s, k in seq)
        X = lambda t: tx0 + (tx1 - tx0) * t / total if total else tx0
        p.text(ix0, y + 5, self.fit(_("VIDEO"), 9, "semi", gut - 10), 9, "semi", fill=FAINT, anchor="w")
        if total and known:
            t = 0.0
            for sec, k in seq:
                p.rect((X(t), y, max(X(t) + 1, X(t + k) - 2), y + 10), self.SECTION_COLORS[sec] + (210,))
                t += k
            p.text(tx0, y + 16, "0:00", 8, fill=FAINT)
            p.text(tx1, y + 16, fmt_len(total), 8, fill=FAINT, anchor="ne")
        else:
            p.text(tx0, y + 5, _("reading the clips…"), 9, fill=FAINT, anchor="w")
        y += 36
        lanes = self.music_lanes(seq, tracks) if known and total else []
        colors = {f: self.TRACK_COLORS[i % len(self.TRACK_COLORS)] for i, f in enumerate(proj.music)}
        for lane in lanes:
            p.text(ix0, y + 9, self.fit(lane["during"].upper(), 9, "semi", gut - 10), 9, "semi", fill=FAINT,
                   anchor="w")
            if lane["error"]:
                p.text(tx0, y + 9, self.fit("⚠ " + lane["error"], 9, "", tx1 - tx0), 9, fill="#ff9f9f", anchor="w")
            elif lane["range"]:
                m0, m1 = lane["range"]
                p.rect((X(m0), y + 2, X(m1), y + 16), (255, 255, 255, 18))
                for a, b, t, first in lane["segs"]:
                    p.rect((X(a), y + 2, max(X(a) + 1, X(b) - 1), y + 16), colors[t["file"]] + (200 if first else 90,))
                    if X(b) - X(a) > 70:
                        p.text(X(a) + 5, y + 9, self.fit(Path(t["file"]).stem, 8, "", X(b) - X(a) - 10), 8,
                               fill="#1c1838", anchor="w")
                covered = sum(b - a for a, b, *_x in lane["segs"])
                if covered < (m1 - m0) - 0.5:           # in the silent gap if it fits, else just after the lane
                    label = _("silent {length}").format(length=fmt_len((m1 - m0) - covered))
                    lw = p.tw(label, 8, "")
                    if X(m1) - X(m0 + covered) >= lw + 10:
                        p.text(X(m1) - 5, y + 9, label, 8, fill="#ffb27a", anchor="e")
                    elif X(m1) + 8 + lw <= tx1:
                        p.text(X(m1) + 8, y + 9, label, 8, fill="#ffb27a", anchor="w")
            else:
                p.text(tx0, y + 9, self.fit(_("that part of the video is empty: this music doesn't play"), 9, "",
                                            tx1 - tx0), 9, fill=FAINT, anchor="w")
            y += 24
        if not proj.music:
            p.text(tx0, y + 9, _("No music."), 9, fill=FAINT, anchor="w")
            y += 24
        y += 14

        # ---- tracks (left) and sound settings (right)
        sx = ix0 + (ix1 - ix0) * 0.58
        self.draw_tracks(p, tracks, colors, ix0, sx - 24, y, py1 - 16)
        self.draw_sound(p, sx, ix1, y, py1 - 16)

        bx, by, bw, bh = self.big_button(p, w, h, _("Next: Render"), lambda: self.show_page("render"), True, "next")
        self.round_button(p, w - 36 - 37, by + bh / 2, "edit", self.edit_rules, "rules")
        if self.pk:
            self.draw_picker(p, w, h)

    def draw_tracks(self, p, tracks, colors, x0, x1, y, y1):
        proj = self.cproj
        head = _("TRACKS")
        p.text(x0, y + 16, head, 11, "semi", fill=GOLD_HEX, anchor="w")
        hx = x0 + p.tw(head, 11, "semi") + 14
        p.text(hx, y + 16, self.fit(ngettext("{n} file", "{n} files", len(proj.music)).format(n=len(proj.music)), 10, "",
                                    x1 - 340 - hx), 10, fill=FAINT, anchor="w")
        mixing = getattr(self, "_mixing", False)
        bx1 = x1
        for label, ic, fn, key in ((_("Add"), "add", self.add_music, "madd"),
                                   (_("Pick…"), "note", self.pick_music, "mpick"),
                                   (_("Mixing…") if mixing else _("Auto mix"), "\ue9e9", self.auto_mix, "mauto")):
            bw = max(92, p.tw(label, 10, "semi") + 44)          # as wide as its label needs
            box = (bx1 - bw, y + 3, bx1, y + 29)
            bx1 -= bw + 8
            if key == "mauto":                                  # one click: the music balanced with the game sound
                p.pill(box, YELLOW + ((255 if self.hover_key == key else 215) if not mixing else 120,), False)
                p.icon(box[0] + 18, y + 16, ic, 9, YELLOW_INK)
                p.text(box[0] + 32, y + 16, self.fit(label, 10, "semi", box[2] - box[0] - 38), 10, "semi",
                       fill=YELLOW_INK, anchor="w")
                self.hits.append((box, fn, key))
                continue
            p.glass(box, 13, tint=(255, 255, 255, 50 if self.hover_key == key else 22))
            p.icon(box[0] + 18, y + 16, ic, 9)
            p.text(box[0] + 32, y + 16, self.fit(label, 10, "semi", box[2] - box[0] - 38), 10, "semi", anchor="w")
            self.hits.append((box, fn, key))
        y += 40
        by_file = {}
        for t in tracks:
            by_file.setdefault(t["i"], []).append(t)
        rh = 58
        room = int((y1 - y) // (rh + 6))
        n = len(proj.music)
        first = min(int(self.clips_scroll // (rh + 6)), max(0, n - room))
        if not n:
            p.text(x0 + 6, y + 14, self.fit(_("No music yet: Pick… chooses from your library."), 10, "", x1 - x0 - 12), 10,
                   fill=FAINT, anchor="w")
        for i in range(first, min(n, first + room)):
            f = proj.music[i]
            uses = by_file.get(i, [])
            info = self.cinfo.get(f)
            key = ("mtrack", i)
            hot = isinstance(self.hover_key, tuple) and self.hover_key[-1:] == (i,) and self.hover_key[0][0] == "m"
            box = (x0, y, x1, y + rh)
            p.glass(box, 12, tint=(255, 255, 255, 34 if hot else 14))
            self.hits.append((box, None, key))
            col = colors.get(f, (200, 200, 200))
            p.circle(x0 + 26, y + rh / 2, 32, col + (230,))
            p.icon(x0 + 26, y + rh / 2, "note", 10, "#1c1838")
            # actions
            ax = x1 - 22
            for k, ic, fn, ok in (("mdel", "close", lambda i=i: self.remove_music(i), True),
                                  ("mdown", "down", lambda i=i: self.move_music(i, 1), i < n - 1),
                                  ("mup", "up", lambda i=i: self.move_music(i, -1), i > 0)):
                if ok:
                    hk = (k, i)
                    p.circle(ax, y + rh / 2, 28, (255, 255, 255, (70 if self.hover_key == hk else 28) if hot else 14))
                    p.icon(ax, y + rh / 2, ic, 9, WHITE if hot else FAINT)
                    self.hits.append(((ax - 14, y + rh / 2 - 14, ax + 14, y + rh / 2 + 14), fn, hk))
                ax -= 32
            # repeat chip: rule's choice, or 1x 2x 3x 4x fill
            rep = proj.music_repeat.get(f)
            eff = uses[0]["cut"].repeat if uses else None
            label = (_("fills the time") if eff == "fill"
                     else _("plays {n}×").format(n=eff) if isinstance(eff, int) and eff > 1 else _("plays once"))
            cw = 104
            label = self.fit(label, 9, "semi", cw - 14)
            cbox = (ax - cw + 12, y + rh / 2 - 13, ax + 12, y + rh / 2 + 13)
            hk = ("mrep", i)
            p.glass(cbox, 13, tint=(255, 225, 74, 70 if self.hover_key == hk else 40) if rep
                    else (255, 255, 255, 46 if self.hover_key == hk else 18))
            p.text((cbox[0] + cbox[2]) / 2, y + rh / 2, label, 9, "semi", anchor="center")
            self.hits.append((cbox, lambda f=f: self.cycle_repeat(f), hk))
            # name + what is used
            tx = x0 + 52
            room_w = cbox[0] - 14 - tx
            p.text(tx, y + rh / 2 - 3, self.fit(Path(f).stem, 11, "semi", room_w), 11, "semi", anchor="sw")
            if not Path(f).exists():
                sub = _("file not found")
            elif info is None:
                sub = _("reading…")
            else:
                parts = [fmt_len(info.duration or 0)]
                for u in uses[:2]:
                    c = u["cut"]
                    st, ln = c.window(info.duration)
                    seg = f"{st:.0f}-{st + ln:.0f} s" if ln and (st > 0.05 or ln < (info.duration or 0) - 0.1) \
                        else _("whole track")
                    use = _("{seg} · during {part}").format(seg=seg, part=u["during"])
                    parts.append(use + (" · " + _("vol {volume}").format(volume=f"{c.volume:g}") if c.volume != 1 else ""))
                if len(uses) > 2:
                    parts.append(_("+{n} more uses").format(n=len(uses) - 2))
                parts.append(uses[0]["cut"].rule_name if uses else "")
                sub = "  ·  ".join(x for x in parts if x)
            p.text(tx, y + rh / 2 + 3, self.fit(sub, 9, "", room_w), 9,
                   fill="#ff9f9f" if not Path(f).exists() else FAINT, anchor="nw")
            y += rh + 6
        if n > room:
            p.text(x1, y1 - 2, _("{first}-{last} of {n}  ·  scroll for more").format(
                first=first + 1, last=min(n, first + room), n=n), 8, fill=FAINT, anchor="se")

    def draw_sound(self, p, x0, x1, y, y1):
        s = self.cproj.settings
        p.glass((x0, y, x1, y1), 16, tint=(10, 8, 30, 70))
        top = y
        y += 16
        # fields where the longest hint (and the ‹ during › box, 180 wide) still fit inside the panel
        hint_w = max((p.tw(_(it[3]), 8) for _g, items in self.SOUND for it in items if it[3]), default=0)
        fx = x1 - 20 - max(110, 72 + hint_w)
        # rows closer together when the panel is short (down to 25, smaller fields); still too short (150 % on a
        # 1080p screen): the groups that fit, the wheel over the panel shows the others
        n_groups = len(self.SOUND)
        first = max(0, min(getattr(self, "sound_first", 0), n_groups - 1))
        shown = self.SOUND[first:]
        n_rows = sum(len(items) for _g, items in shown)
        step = max(25, min(34, (y1 - y - 16 - len(shown) * 32) / n_rows))
        gap = 8 if step >= 28 else 4
        fh = min(28, step - 2)                           # field height
        c = fh / 2                                       # row centre
        need = sum(24 + len(items) * step + gap for _g, items in shown)
        more = first > 0 or y + need > y1 - 8
        bottom = y1 - (22 if more else 8)
        last = first
        for gi, (group, items) in enumerate(shown):
            if gi and y + 24 + len(items) * step > bottom:
                break
            last = first + gi
            p.text(x0 + 20, y + 8, self.fit(_(group), 9, "semi", x1 - x0 - 36), 9, "semi", fill=GOLD_HEX, anchor="w")
            y += 24
            for key, label, kind, hint in items:
                p.text(x0 + 28, y + c, self.fit(_(label), 10, "", fx - (70 if kind == "during" else 0) - x0 - 36), 10,
                       fill=DIM, anchor="w")
                if kind == "num":
                    e = self.sound_entry(key, s.get(key, ""))
                    self.widgets.append((e.frame, (fx, y, fx + 64, y + fh)))
                    if hint:
                        p.text(fx + 72, y + c, self.fit(_(hint), 8, "", x1 - 12 - fx - 72), 8, fill=FAINT, anchor="w")
                elif kind == "bool":
                    on = bool(s.get(key))
                    hk = ("sbool", key)
                    box = (fx, y + c - 11, fx + 46, y + c + 11)
                    p.pill(box, (YELLOW if on else (90, 84, 130)) + (255,))
                    kx = box[2] - 11 if on else box[0] + 11
                    p.circle(kx, y + c, 16, (28, 26, 18, 255) if on else (220, 215, 240, 255))
                    p.text(fx + 54, y + c, _("on") if on else _("off"), 9, fill=WHITE if on else FAINT, anchor="w")
                    self.hits.append((box, lambda k=key: self.toggle_setting(k), hk))
                else:   # during: ‹ value ›
                    cur = s.get(key, "all")
                    box = (fx - 70, y + 1, fx + 110, y + fh - 1)
                    p.glass(box, 13, tint=(255, 255, 255, 30))
                    p.text((box[0] + box[2]) / 2, y + c, cur, 10, "semi", anchor="center")
                    for d, ic, bx in ((-1, "left", box[0] + 14), (1, "right", box[2] - 14)):
                        hk = ("sdur", d)
                        p.icon(bx, y + c, ic, 8, WHITE if self.hover_key == hk else DIM)
                        self.hits.append(((bx - 13, box[1], bx + 13, box[3]), lambda d=d: self.cycle_during(d), hk))
                y += step
            y += gap
        self.sound_box = (x0, top, x1, y1, first, last < n_groups - 1)    # on_wheel: the other groups
        if more:
            n = sum(len(items) for _g, items in self.SOUND)
            a = sum(len(items) for _g, items in self.SOUND[:first])
            b = sum(len(items) for _g, items in self.SOUND[:last + 1])
            p.text(x1 - 14, y1 - 6, _("{first}-{last} of {n}  ·  scroll for more").format(first=a + 1, last=b, n=n), 8,
                   fill=FAINT, anchor="se")

    def wheel_sound(self, e) -> bool:
        """The wheel over the sound settings, when they don't all fit: one group up / down."""
        box = getattr(self, "sound_box", None)
        x, y = e.x / self.k, e.y / self.k
        if not box or not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
            return False
        first, can_down = box[4], box[5]
        if e.delta < 0 and can_down:
            self.sound_first = first + 1
        elif e.delta > 0 and first > 0:
            self.sound_first = first - 1
        else:
            return True
        self.redraw_later()
        return True

    # -- music edits
    def remember_music(self):
        """Save the project, and the playlist for this preset (as Video Maker's window does)."""
        proj = self.cproj
        self.save_clips()
        own = str(APP_DIR / proj.preset).replace("\\", "/").lower()
        mine = [f for f in proj.music if not f.replace("\\", "/").lower().startswith(own + "/")]
        self.cfg.set_playlist(proj.preset, mine, proj.music_repeat)

    # -- music picker (a panel over the Music page)
    REPEATS = ("1", "2", "3", "4", "fill")
    REPEAT_LABELS = {"1": "1×", "2": "2×", "3": "3×", "4": "4×", "fill": N_("fill")}

    def own_music(self) -> set:
        """Music that comes with the preset's folder (e.g. the intro/outro theme): not part of the remembered picks."""
        own = str(APP_DIR / self.cproj.preset).replace("\\", "/").lower() + "/"
        return {f for f in self.cproj.music if f.replace("\\", "/").lower().startswith(own)}

    def pick_music(self):
        proj = self.cproj
        self.commit_sound()
        self.pk = {"playlist": list(proj.music), "repeats": {f: str(v) for f, v in proj.music_repeat.items()},
                   "own": self.own_music(), "lib": [], "lib_scroll": 0, "pl_scroll": 0, "split": 0, "busy": False}
        self.load_library()
        self.redraw()

    def load_library(self):
        root = self.cfg.data.get("music_library") or ""
        files = []
        if root and Path(root).is_dir():
            files = sorted((str(p).replace("\\", "/") for p in Path(root).rglob("*") if p.suffix.lower() in AUDIO_EXT),
                           key=str.lower)
        self.pk["lib"], self.pk["lib_scroll"] = files, 0
        todo = [f for f in files + self.pk["playlist"] if f not in self.cinfo]
        if todo and not self.pk["busy"]:
            self.pk["busy"] = True

            def work():
                got = {}
                for n, f in enumerate(todo, 1):
                    try:
                        got[f] = probe(f)
                    except Exception:
                        got[f] = None
                    if n % 25 == 0 or n == len(todo):
                        batch, got = got, {}
                        self.calls.put(lambda b=batch: (self.cinfo.update(b), self.redraw_later()))
                self.calls.put(lambda: self.pk and self.pk.__setitem__("busy", False))
            threading.Thread(target=work, daemon=True).start()

    def choose_library(self):
        d = filedialog.askdirectory(parent=self, initialdir=self.cfg.data.get("music_library") or None,
                                    title=_("Music library folder (subfolders included)"))
        if d:
            self.cfg.data["music_library"] = d
            self.cfg.save()
            self.load_library()
            self.redraw()

    def close_picker(self, keep=False):
        pk, self.pk = self.pk, None
        if pk and keep:
            proj = self.cproj
            proj.music = list(pk["playlist"])
            proj.music_repeat = {f: v for f, v in pk["repeats"].items() if v != "1" and f in proj.music}
            self.remember_music()
            self.message = ngettext("{n} track: remembered for {preset}", "{n} tracks: remembered for {preset}",
                                    len(proj.music)).format(n=len(proj.music), preset=proj.preset)
        self.redraw()

    def pk_label(self, f) -> str:
        if f in self.pk["own"]:
            return _("{name}   (preset folder)").format(name=Path(f).name)
        root = (self.cfg.data.get("music_library") or "").replace("\\", "/").rstrip("/")
        g = f.replace("\\", "/")
        return g[len(root) + 1:] if root and g.lower().startswith(root.lower() + "/") else Path(f).name

    def pk_len(self, f) -> float | None:
        i = self.cinfo.get(f)
        return i.duration if i else None

    def pk_search_entry(self):
        e = getattr(self, "_pk_search", None)
        if e is None:
            box = tk.Frame(self.cv, bg="#1b1640", highlightthickness=1, highlightbackground="#4b4385",
                           highlightcolor=YELLOW_HEX)
            var = tk.StringVar()
            e = tk.Entry(box, textvariable=var, bg="#1b1640", fg=WHITE, insertbackground=WHITE, relief="flat", bd=0,
                         font=(UI, 11), highlightthickness=0, selectbackground="#5b4fc0", selectforeground=WHITE)
            e.pack(fill="both", expand=True, padx=round(8 * self.k), pady=round(2 * self.k))
            e.frame, e.var = box, var
            var.trace_add("write", lambda *a: (self.pk and self.pk.__setitem__("lib_scroll", 0), self.redraw_later()))
            e.bind("<Return>", lambda ev: self.pk_add_first())
            self._pk_search = e
        return e

    def pk_matches(self) -> list[str]:
        q = self.pk_search_entry().var.get().lower().split()
        return [f for f in self.pk["lib"] if all(w in self.pk_label(f).lower() for w in q)]

    def pk_add(self, f):
        self.pk["playlist"].append(f)
        self.pk["pl_scroll"] = max(0, len(self.pk["playlist"]) - 6)
        self.redraw()

    def pk_add_first(self):
        m = self.pk_matches() if self.pk else []
        if m:
            self.pk_add(m[0])

    def pk_move(self, i, d):
        pl = self.pk["playlist"]
        if 0 <= i + d < len(pl):
            pl[i], pl[i + d] = pl[i + d], pl[i]
            self.redraw()

    def pk_remove(self, i):
        f = self.pk["playlist"].pop(i)
        if f not in self.pk["playlist"]:
            self.pk["repeats"].pop(f, None)
        self.redraw()

    def pk_cycle(self, f):
        cur = self.pk["repeats"].get(f, "1")
        self.pk["repeats"][f] = self.REPEATS[(self.REPEATS.index(cur) + 1) % len(self.REPEATS)] if cur in self.REPEATS else "1"
        self.redraw()

    def listen(self, f):
        if Path(f).exists():
            os.startfile(f)                       # the default music player

    def draw_picker(self, p, w, h):
        pk = self.pk
        p.composite(Image.new("RGBA", p.img.size, (6, 4, 20, 170)))
        p.texts.clear()
        p.icons.clear()
        self.hits.append(((0, 0, w, h), lambda: None, "pkshade"))
        self.widgets = []                          # the page's fields go under the panel
        x0, y0, x1, y1 = 150, 70, w - 70, h - 40
        p.glass((x0, y0, x1, y1), 22, tint=(24, 18, 60, 215))
        p.text(x0 + 32, y0 + 26, self.fit(_("Pick music"), 20, "semi", x1 - x0 - 140), 20, "semi")
        p.text(x0 + 32, y0 + 64, self.fit(_("for {name}  ·  plays in the order of the playlist").format(name=self.headline()),
                                          10, "", x1 - x0 - 140), 10, fill=FAINT)
        hk = "pkclose"
        p.circle(x1 - 40, y0 + 40, 40, (255, 255, 255, 60 if self.hover_key == hk else 30))
        p.icon(x1 - 40, y0 + 40, "close", 12)
        self.hits.append(((x1 - 60, y0 + 20, x1 - 20, y0 + 60), lambda: self.close_picker(), hk))

        split = x0 + (x1 - x0) * 0.52
        pk["split"] = split
        lx0, lx1, rx0, rx1 = x0 + 32, split - 16, split + 16, x1 - 32
        top = y0 + 100
        # ---- library (left)
        root = self.cfg.data.get("music_library") or ""
        head = _("LIBRARY")
        p.text(lx0, top + 12, head, 11, "semi", fill=GOLD_HEX, anchor="w")
        hx = lx0 + p.tw(head, 11, "semi") + 14
        p.text(hx, top + 12, self.fit(root or _("no folder chosen"), 9, "", lx1 - 150 - hx), 9, fill=FAINT,
               anchor="w")
        box = (lx1 - 140, top, lx1, top + 26)
        p.glass(box, 13, tint=(255, 255, 255, 50 if self.hover_key == "pklib" else 22))
        p.icon(box[0] + 18, top + 13, "folder", 9)
        p.text(box[0] + 32, top + 13, self.fit(_("Choose folder…"), 10, "semi", box[2] - box[0] - 38), 10, "semi", anchor="w")
        self.hits.append((box, self.choose_library, "pklib"))
        e = self.pk_search_entry()
        sy = top + 40
        self.widgets.append((e.frame, (lx0, sy, lx1, sy + 32)))
        matches = self.pk_matches()
        ly = sy + 46
        rh = 34
        room = max(1, int((y1 - 100 - ly) // rh))
        pk["lib_scroll"] = min(pk["lib_scroll"], max(0, len(matches) - room))
        in_pl = {g.replace("\\", "/").lower() for g in pk["playlist"]}   # the project may hold "\\" paths
        for n, f in enumerate(matches[pk["lib_scroll"]:pk["lib_scroll"] + room]):
            y = ly + n * rh
            key = ("pkl", f)
            hot = self.hover_key == key or self.hover_key == ("pklisten", f)
            used = f.lower() in in_pl
            if hot:
                p.rect((lx0, y, lx1, y + rh - 2), (255, 255, 255, 26))
            self.hits.append(((lx0, y, lx1, y + rh - 2), lambda f=f: self.pk_add(f), key))
            lk = ("pklisten", f)
            p.circle(lx0 + 14, y + rh / 2 - 1, 24, (255, 255, 255, 70 if self.hover_key == lk else 22))
            p.icon(lx0 + 15, y + rh / 2 - 1, "play", 8, WHITE if self.hover_key == lk else DIM)
            self.hits.append(((lx0 + 2, y + 4, lx0 + 26, y + rh - 6), lambda f=f: self.listen(f), lk))
            ln = self.pk_len(f)
            p.text(lx1 - 8, y + rh / 2 - 1, fmt_len(ln)[:-2] if ln else "…", 9, fill=FAINT, anchor="e")
            p.text(lx0 + 36, y + rh / 2 - 1, self.fit(self.pk_label(f), 10, "", lx1 - lx0 - 36 - 110),
                   10, fill=DIM if used else WHITE, anchor="w")
            if used:
                p.icon(lx1 - 62, y + rh / 2 - 1, "check", 9, GOLD_HEX)
            elif hot:
                p.icon(lx1 - 62, y + rh / 2 - 1, "add", 9, WHITE)
        if not matches:
            p.text(lx0 + 6, ly + 14, _("Choose your music library folder (subfolders included).") if not root
                   else _("Nothing matches the search.") if pk["lib"] else _("No audio files in this folder."), 10,
                   fill=FAINT, width=lx1 - lx0 - 12, lines=2)
        elif len(matches) > room:
            p.text(lx1, y1 - 90, _("{first}-{last} of {n}  ·  scroll for more").format(
                first=pk["lib_scroll"] + 1, last=min(len(matches), pk["lib_scroll"] + room), n=len(matches)), 8,
                fill=FAINT, anchor="e")
        p.text(lx0, y1 - 74, _("Click a track to add it  ·  ▶ to listen  ·  Enter adds the first match"), 8, fill=FAINT,
               width=lx1 - lx0, lines=2)

        # ---- playlist (right)
        pl = pk["playlist"]
        head = _("PLAYLIST")
        p.text(rx0, top + 12, head, 11, "semi", fill=GOLD_HEX, anchor="w")
        hx = rx0 + p.tw(head, 11, "semi") + 14
        p.text(hx, top + 12, self.fit(ngettext("{n} track", "{n} tracks", len(pl)).format(n=len(pl)), 9, "",
                                      rx1 - 90 - hx), 9, fill=FAINT, anchor="w")
        if pl:
            box = (rx1 - 80, top, rx1, top + 26)
            p.glass(box, 13, tint=(255, 255, 255, 50 if self.hover_key == "pkclear" else 22))
            p.text((box[0] + box[2]) / 2, top + 13, self.fit(_("Clear"), 10, "semi", 70), 10, "semi", anchor="center")
            self.hits.append((box, lambda: (pl.clear(), self.redraw()), "pkclear"))
        py_ = sy
        rh2 = 46
        room2 = max(1, int((y1 - 120 - py_) // (rh2 + 4)))
        pk["pl_scroll"] = min(pk["pl_scroll"], max(0, len(pl) - room2))
        for n in range(pk["pl_scroll"], min(len(pl), pk["pl_scroll"] + room2)):
            f = pl[n]
            y = py_ + (n - pk["pl_scroll"]) * (rh2 + 4)
            key = ("pkp", n)
            hot = isinstance(self.hover_key, tuple) and self.hover_key[0].startswith("pkp") and self.hover_key[1] == n
            p.glass((rx0, y, rx1, y + rh2), 12, tint=(255, 255, 255, 34 if hot else 14))
            self.hits.append(((rx0, y, rx1, y + rh2), None, key))
            col = self.TRACK_COLORS[n % len(self.TRACK_COLORS)]
            p.circle(rx0 + 22, y + rh2 / 2, 26, col + (230,))
            p.text(rx0 + 22, y + rh2 / 2, str(n + 1), 9, "semi", fill="#1c1838", anchor="center")
            ax = rx1 - 20
            for k, ic, fn, ok in (("pkpdel", "close", lambda n=n: self.pk_remove(n), True),
                                  ("pkpdown", "down", lambda n=n: self.pk_move(n, 1), n < len(pl) - 1),
                                  ("pkpup", "up", lambda n=n: self.pk_move(n, -1), n > 0),
                                  ("pkplay", "play", lambda f=f: self.listen(f), True)):
                if ok:
                    hk = (k, n)
                    p.circle(ax, y + rh2 / 2, 26, (255, 255, 255, (70 if self.hover_key == hk else 28) if hot else 12))
                    p.icon(ax, y + rh2 / 2, ic, 8, WHITE if hot else FAINT)
                    self.hits.append(((ax - 13, y + rh2 / 2 - 13, ax + 13, y + rh2 / 2 + 13), fn, hk))
                ax -= 30
            r = pk["repeats"].get(f, "1")
            cbox = (ax - 46, y + rh2 / 2 - 12, ax + 10, y + rh2 / 2 + 12)
            hk = ("pkprep", n)
            p.glass(cbox, 12, tint=(255, 225, 74, 70 if self.hover_key == hk else 40) if r != "1"
                    else (255, 255, 255, 46 if self.hover_key == hk else 18))
            p.text((cbox[0] + cbox[2]) / 2, y + rh2 / 2, _(self.REPEAT_LABELS.get(r, r)), 9, "semi", anchor="center")
            self.hits.append((cbox, lambda f=f: self.pk_cycle(f), hk))
            ln = self.pk_len(f)
            room_w = cbox[0] - 12 - (rx0 + 44)
            p.text(rx0 + 44, y + rh2 / 2 - 2, self.fit(Path(f).stem, 10, "semi", room_w), 10, "semi", anchor="sw")
            p.text(rx0 + 44, y + rh2 / 2 + 2, (fmt_len(ln)[:-2] if ln else "…")
                   + ("   ·   " + _("preset folder") if f in pk["own"] else ""), 8, fill=FAINT, anchor="nw")
        if not pl:
            p.text(rx0 + 6, py_ + 14, self.fit(_("Empty: click tracks on the left to add them."), 10, "", rx1 - rx0 - 12), 10,
                   fill=FAINT, anchor="w")
        elif len(pl) > room2:
            p.text(rx1, y1 - 100, _("scroll for more ({n})").format(n=len(pl)), 8, fill=FAINT, anchor="e")

        # ---- time check + buttons
        rows = self.clip_rows(self.clip_rules())
        content = sum(k or 0 for *_x, k in rows["content"])
        picks = [f for f in pl if f not in pk["own"]]
        fill = any(pk["repeats"].get(f) == "fill" for f in picks)
        total = sum((self.pk_len(f) or 0) * int(pk["repeats"].get(f, "1")) for f in picks
                    if pk["repeats"].get(f, "1") != "fill")
        msg = (_("Picked music {length} + fill   ·   content to cover {content}") if fill
               else _("Picked music {length}   ·   content to cover {content}")).format(
                   length=fmt_len(total)[:-2], content=fmt_len(content)[:-2])
        n_clips = len(rows["content"])
        arrow = "   →  "
        if self.cproj.settings.get("music_per_clip") and picks:
            msg += arrow + _("one track per clip: {tracks} for {clips}").format(
                tracks=ngettext("{n} track", "{n} tracks", len(picks)).format(n=len(picks)),
                clips=ngettext("{n} clip", "{n} clips", n_clips).format(n=n_clips))
            if len(picks) < n_clips:
                msg += "  " + _("(then from the first again)")
            elif len(picks) > n_clips:
                msg += "  " + _("(the last ones unused)")
        elif fill:
            msg += arrow + (_("covered") if total < content else _("already longer: the fill track won't play"))
        elif picks and total < content:
            msg += arrow + (_("shorter: the playlist starts again (Loop is on)")
                            if self.cproj.settings.get("music_loop", True)
                            else _("shorter: silence at the end (Loop is off)"))
        elif picks:
            msg += arrow + _("covered")
        p.text(rx0, y1 - 82, msg, 9, fill=DIM, width=rx1 - rx0, lines=2)
        by = y1 - 52
        for label, fn, key, yellow, bw in ((_("Use this playlist"), lambda: self.close_picker(True), "pkok", True, 190),
                                           (_("Cancel"), lambda: self.close_picker(), "pkcancel", False, 100)):
            box = (rx1 - bw, by, rx1, by + 38)
            if yellow:
                p.pill(box, ((YELLOW_HI if self.hover_key == key else YELLOW) + (255,)))
                p.text((box[0] + box[2]) / 2, by + 19, label, 11, "semi", fill=YELLOW_INK, anchor="center")
            else:
                p.glass(box, 19, tint=(255, 255, 255, 50 if self.hover_key == key else 22))
                p.text((box[0] + box[2]) / 2, by + 19, label, 11, "semi", anchor="center")
            self.hits.append((box, fn, key))
            rx1 -= bw + 12

    def auto_mix(self):
        """Auto mix: listens to the clips and the music, then sets Clip sound / Music volume / ducking / loudness
        so the music sits just under the game sound (videomaker/automix.py). Runs in the background."""
        if getattr(self, "_mixing", False) or not self.cproj:
            return
        self.commit_sound()
        rules = self.clip_rules()
        if rules is None:
            self.message = _("⚠ No rules for this preset: fix rules.json first.")
            return self.redraw()
        proj = self.cproj
        self._mixing = True
        self.message = _("Auto mix: listening to the clips and the music…")
        self.redraw()

        from ..automix import tr_msg

        def say(text):
            text = tr_msg(text, _)
            self.calls.put(lambda: (setattr(self, "message", _("Auto mix: {text}").format(text=text[:1].lower() + text[1:])),
                                    self.redraw_later()))

        def work():
            from ..automix import automix
            try:
                got, msg = automix(proj, rules, say)
                msg = tr_msg(msg, _)
            except Exception as e:
                got, msg = None, _("⚠ Auto mix failed: {error}").format(error=e)
            self.calls.put(lambda: self._auto_mix_done(proj, got, msg))
        threading.Thread(target=work, daemon=True).start()

    def _auto_mix_done(self, proj, got, msg):
        self._mixing = False
        if got and proj is self.cproj:
            proj.settings.update(got)
            self.save_clips()
        self.message = msg
        self.redraw()

    def add_music(self):
        types = [(_("Audio"), " ".join(f"*{e}" for e in sorted(AUDIO_EXT))), (_("All files"), "*.*")]
        lib = self.cfg.data.get("music_library") or None
        paths = filedialog.askopenfilenames(parent=self, filetypes=types, initialdir=lib, title=_("Add music"))
        if paths:
            self.cproj.music.extend(str(Path(x)).replace("\\", "/") for x in paths)
            self.remember_music()
            self.message = ngettext("Music: added {n} track", "Music: added {n} tracks", len(paths)).format(n=len(paths))
            self.redraw()

    def remove_music(self, i):
        proj = self.cproj
        if i < len(proj.music):
            f = proj.music.pop(i)
            if f not in proj.music:
                proj.music_repeat.pop(f, None)
            self.remember_music()
            self.message = _("Music: removed {name} (from the project only: the file stays)").format(name=Path(f).name)
            self.redraw()

    def move_music(self, i, d):
        m = self.cproj.music
        j = i + d
        if 0 <= i < len(m) and 0 <= j < len(m):
            m[i], m[j] = m[j], m[i]
            self.remember_music()
            self.redraw()

    def cycle_repeat(self, f):
        """The rule's choice → 2× → 3× → 4× → fill → back to the rule."""
        order = [None, "2", "3", "4", "fill"]
        cur = self.cproj.music_repeat.get(f)
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else None
        if nxt is None:
            self.cproj.music_repeat.pop(f, None)
        else:
            self.cproj.music_repeat[f] = nxt
        self.remember_music()
        name = Path(f).stem
        self.message = (_("{name}: as the rule says") if nxt is None else _("{name}: fills the time left")
                        if nxt == "fill" else _("{name}: plays {n}×")).format(name=name, n=nxt)
        self.redraw()

    def toggle_setting(self, key):
        self.commit_sound()
        self.cproj.settings[key] = not bool(self.cproj.settings.get(key))
        self.save_clips()
        self.redraw()

    def cycle_during(self, d):
        self.commit_sound()
        cur = self.cproj.settings.get("music_during", "all")
        opts = list(MUSIC_DURING)
        i = opts.index(cur) if cur in opts else 0
        self.cproj.settings["music_during"] = opts[(i + d) % len(opts)]
        self.save_clips()
        self.redraw()
