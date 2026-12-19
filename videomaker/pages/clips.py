"""Clips step: the project's sections and their clips."""
from __future__ import annotations

from pathlib import Path
from tkinter import filedialog

from studio.i18n import _, N_, ngettext
from ..engine import IMAGE_EXT, VIDEO_EXT
from ..rules import SECTIONS
from studio.look import WHITE, DIM, FAINT, GOLD_HEX, rounded_picture, Paint
from .common import APP_DIR, fmt_len


class ClipsPage:
    """Clips step: the project's sections and their clips.
    A mixin of videomaker.launcher.Recordings (no __init__)."""
    # ------------------------------------------------------------ done page
    # ================================================================ Clips page
    SECTION_NAMES = {"intro": N_("Intro"), "card": N_("Card"), "content": N_("Content"),
                     "characters": N_("Character cards"), "outro": N_("Outro")}

    def sec_name(self, sec: str) -> str:
        return _(self.SECTION_NAMES[sec])

    def clips_ribbon(self, cols) -> list[str]:
        proj = self.clips_project(cols)
        if not proj:
            return [_("Clips"), _("no project yet")]
        rows = self.clip_rows(self.clip_rules())
        n = sum(len(r) for r in rows.values())
        total = sum(k or 0 for r in rows.values() for *_x, k in r)
        return [ngettext("{n} clip", "{n} clips", n).format(n=n), _("{length} of video").format(length=fmt_len(total)),
                Path(self.cproj_key[0]).stem[:40]]

    def folded(self) -> set:
        return set(self.cfg.data.get("folded_sections", []))

    def toggle_section(self, sec: str):
        f = self.folded()
        f.symmetric_difference_update({sec})
        self.cfg.data["folded_sections"] = sorted(f)
        self.cfg.save()
        self.redraw()

    def add_clips(self, sec: str):
        images = sec in ("card", "characters")
        exts = (VIDEO_EXT | IMAGE_EXT) if sec in ("intro", "outro", "card", "characters") else VIDEO_EXT
        types = [(_("Videos & images") if exts != VIDEO_EXT else _("Videos"), " ".join(f"*{e}" for e in sorted(exts))),
                 (_("All files"), "*.*")]
        start = self.cfg.card_folder if images and Path(self.cfg.card_folder).is_dir() else (
            str(APP_DIR / self.cproj.preset) if sec in ("intro", "outro") and (APP_DIR / self.cproj.preset).is_dir()
            else self.folder)
        paths = filedialog.askopenfilenames(parent=self, filetypes=types, initialdir=start or None,
                                            title=_("Add to {section}").format(section=self.sec_name(sec)))
        if paths:
            getattr(self.cproj, sec).extend(str(Path(x)).replace("\\", "/") for x in paths)
            self.save_clips()
            self.message = ngettext("{section}: added {n} file", "{section}: added {n} files", len(paths)).format(
                section=self.sec_name(sec), n=len(paths))
            self.redraw()

    def remove_clip(self, sec: str, i: int):
        files = getattr(self.cproj, sec)
        if i < len(files):
            name = Path(files.pop(i)).name
            self.save_clips()
            self.message = _("{section}: removed {name} (from the project only: the file stays)").format(
                section=self.sec_name(sec), name=name)
            self.redraw()

    def move_clip(self, sec: str, i: int, d: int):
        files = getattr(self.cproj, sec)
        j = i + d
        if 0 <= i < len(files) and 0 <= j < len(files):
            files[i], files[j] = files[j], files[i]
            self.save_clips()
            self.redraw()

    def layout_clips(self, p: "Paint", w: float, h: float, cols):
        proj = self.clips_project(cols)
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20)
        self.notices(p, w, h, self.message or _("Double-click a clip to watch it. Click a section's title to fold it."))
        if not proj:
            p.text((px0 + px1) / 2, (py0 + py1) / 2 - 14, _("No project yet"), 15, "semi", anchor="center")
            p.text((px0 + px1) / 2, (py0 + py1) / 2 + 16, self.fit(_("Pick the takes on Recordings, then Make project."), 11, "", px1 - px0 - 40), 11,
                   fill=DIM, anchor="center")
            self.big_button(p, w, h, _("Recordings"), lambda: self.show_page("video"), True, "next")
            return
        rules = self.clip_rules()
        self.clip_media([f for sec in SECTIONS for f in getattr(proj, sec)])
        rows = self.clip_rows(rules)
        ix0, ix1 = px0 + 24, px1 - 24
        y = py0 + 20

        # the video from start to end, each clip as long as it lasts in the video
        items = [(sec, k or 0) for sec in SECTIONS for *_x, k in rows[sec]]
        total = sum(k for _s, k in items)
        if total > 0:
            x, tw = ix0, ix1 - ix0
            for sec, k in items:
                seg = tw * k / total
                p.rect((x, y, x + max(1, seg - 2), y + 10), self.SECTION_COLORS[sec] + (210,))
                x += seg
            x = ix0
            for sec in SECTIONS:
                k = sum(kk or 0 for *_x, kk in rows[sec])
                if k > 0:
                    seg = tw * k / total
                    label = f"{self.sec_name(sec)}  {fmt_len(k)}"
                    if seg > 60:
                        p.text(x, y + 16, self.fit(label, 8, "", seg - 6), 8, fill=FAINT)
                    x += seg
        y += 44

        # sections, in the order they play
        folded = self.folded()
        avail = py1 - 16 - y
        # row height: everything fits when it can (rows shrink down to 38), else the list scrolls
        fixed = len(SECTIONS) * (34 + 6)
        n_rows = sum(len(rows[s]) for s in SECTIONS if s not in folded)
        rh = max(38, min(72, (avail - fixed) / max(1, n_rows) - 6))
        blocks = []                                   # (kind, sec, i, height)
        for sec in SECTIONS:
            blocks.append(("head", sec, -1, 34))          # an empty section is just its title ("0 files", Add)
            if sec not in folded:
                blocks += [("row", sec, i, rh + 6) for i in range(len(rows[sec]))]
            blocks.append(("gap", sec, -1, 6))
        full = sum(b[3] for b in blocks)
        self.clips_scroll = min(self.clips_scroll, max(0.0, full - avail))
        top, bottom = y, y + avail
        cy = y - self.clips_scroll
        for kind, sec, i, bh in blocks:
            if cy >= top - 0.5 and cy + bh <= bottom + 0.5:
                if kind == "head":
                    self.draw_clip_head(p, sec, rows[sec], folded, ix0, ix1, cy)
                elif kind == "row":
                    self.draw_clip_row(p, sec, i, rows[sec], ix0, ix1, cy, rh)
            cy += bh
        if full > avail:                              # scroll bar
            sx = px1 - 12
            p.rect((sx, top, sx + 3, bottom), (255, 255, 255, 25))
            th = max(30, avail * avail / full)
            ty = top + (avail - th) * (self.clips_scroll / (full - avail))
            p.rect((sx, ty, sx + 3, ty + th), (255, 255, 255, 110))

        bx, by, bw, bh = self.big_button(p, w, h, _("Next: Music"), lambda: self.show_page("music"), True, "next")
        self.round_button(p, w - 36 - 37, by + bh / 2, "edit", self.edit_rules, "rules")

    def draw_clip_head(self, p, sec, rows, folded, ix0, ix1, y):
        is_folded = sec in folded
        hot = self.hover_key == ("chead", sec)
        y -= 1
        p.icon(ix0 + 8, y + 18, "right" if is_folded else "down", 9, WHITE if hot else DIM)
        p.rect((ix0 + 22, y + 11, ix0 + 26, y + 25), self.SECTION_COLORS[sec] + (255,))
        title = self.sec_name(sec).upper()
        title_w = min(p.tw(title, 11, "semi"), (ix1 - ix0) * 0.35)
        p.text(ix0 + 36, y + 18, self.fit(title, 11, "semi", title_w), 11, "semi", fill=GOLD_HEX, anchor="w")
        kept = sum(k or 0 for *_x, k in rows)
        info = ngettext("{n} file", "{n} files", len(rows)).format(n=len(rows)) + (f"  ·  {fmt_len(kept)}" if kept else "")
        ix = ix0 + 36 + title_w + 18
        p.text(ix, y + 18, self.fit(info, 10, "", ix1 - 110 - 8 - ix), 10, fill=FAINT, anchor="w")
        self.hits.append(((ix0, y, ix1 - 110, y + 34), lambda: self.toggle_section(sec), ("chead", sec)))
        box = (ix1 - 92, y + 5, ix1, y + 31)
        hot = self.hover_key == ("cadd", sec)
        p.glass(box, 13, tint=(255, 255, 255, 50 if hot else 22))
        p.icon(box[0] + 18, y + 18, "add", 9)
        p.text(box[0] + 32, y + 18, self.fit(_("Add"), 10, "semi", box[2] - box[0] - 36), 10, "semi", anchor="w")
        self.hits.append((box, lambda: self.add_clips(sec), ("cadd", sec)))

    def draw_clip_row(self, p, sec, i, rows, ix0, ix1, y, rh):
        f, info, cut, kept = rows[i]
        key = ("clip", sec, i)
        hot = self.hover_key == key or (isinstance(self.hover_key, tuple) and self.hover_key[1:] == (sec, i))
        box = (ix0, y, ix1, y + rh)
        p.glass(box, 12, tint=(255, 255, 255, 34 if hot else 14))
        self.hits.append((box, None, key))
        # picture
        th = rh - 12
        tw = th * 16 / 9
        pic = self.picture(self.cthumb.get(f, ""))
        if pic is not None:
            x0, y0, x1, y1 = p.B((ix0 + 6, y + 6, ix0 + 6 + tw, y + 6 + th))
            p.composite(rounded_picture(pic, (x1 - x0, y1 - y0), p.K(8)), x0, y0)
        else:
            p.glass((ix0 + 6, y + 6, ix0 + 6 + tw, y + 6 + th), 8, tint=(0, 0, 0, 60))
            if not Path(f).exists():
                p.icon(ix0 + 6 + tw / 2, y + rh / 2, "warn", 12, "#ff9f9f")
        # actions (right), kept part (middle right), name (left)
        acts = [("cdel", "close", lambda: self.remove_clip(sec, i), True),
                ("cdown", "down", lambda: self.move_clip(sec, i, 1), i < len(rows) - 1),
                ("cup", "up", lambda: self.move_clip(sec, i, -1), i > 0)]
        ax = ix1 - 24
        for k, ic, fn, ok in acts:
            hk = (k, sec, i)
            if ok:
                p.circle(ax, y + rh / 2, 30, (255, 255, 255, (70 if self.hover_key == hk else 28) if hot else 14))
                p.icon(ax, y + rh / 2, ic, 9, WHITE if hot else FAINT)
                self.hits.append(((ax - 15, y + rh / 2 - 15, ax + 15, y + rh / 2 + 15), fn, hk))
            ax -= 36
        bx1 = ax - 4
        bx0 = bx1 - min(300, (ix1 - ix0) * 0.28)
        cyc = y + rh / 2
        if not Path(f).exists():
            p.text(bx1, cyc, self.fit(_("file not found"), 10, "", bx1 - bx0 + 80), 10, fill="#ff9f9f", anchor="e")
        elif info is None:
            p.text(bx1, cyc, _("reading…"), 10, fill=FAINT, anchor="e")
        elif info.is_image:
            p.text(bx1, cyc, self.fit(_("still picture  ·  {length}").format(length=fmt_len(kept or 0)), 10, "", bx1 - bx0 + 80), 10, fill=DIM, anchor="e")
        elif cut and info.duration:
            start, length = cut.window(info.duration)
            end = info.duration if length is None else start + length
            extra = ([f"x{cut.speed:g}"] if cut.speed != 1 else []) + ([_("muted")] if cut.mute else [])
            p.text(bx0, cyc - 7, "  ·  ".join([f"{start:.1f} s → {end:.1f} s"] + extra), 9, fill=FAINT, anchor="sw")
            p.text(bx1, cyc - 6, f"{kept:.1f} s" if kept else "?", 11, "semi", anchor="se")
            p.rect((bx0, cyc, bx1, cyc + 5), (255, 255, 255, 40))
            k0 = bx0 + (bx1 - bx0) * start / info.duration
            k1 = bx0 + (bx1 - bx0) * min(1.0, end / info.duration)
            p.rect((k0, cyc, max(k0 + 2, k1), cyc + 5), self.SECTION_COLORS[sec] + (255,))
        tx = ix0 + 6 + tw + 16
        room = bx0 - 24 - tx
        p.text(tx, cyc - 3, self.fit(Path(f).name, 11, "semi", room), 11, "semi", anchor="sw")
        sub = [fmt_len(info.duration) if info and info.duration else ""]
        if cut:
            sub.append(cut.rule_name)
        p.text(tx, cyc + 3, self.fit("  ·  ".join(x for x in sub if x), 9, "", room), 9, fill=FAINT, anchor="nw")
