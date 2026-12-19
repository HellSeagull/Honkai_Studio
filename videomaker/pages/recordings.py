"""Recordings step: the takes of each team and fight, the take list, Make project."""
from __future__ import annotations

import os
import time
from pathlib import Path

from PIL import Image

from studio.i18n import _, ngettext
from ..engine import Project, default_rules_path, scan_folder
from studio.look import YELLOW, YELLOW_INK, GOLD, WHITE, DIM, FAINT, GOLD_HEX, tile_picture, fmt_score, Paint
from .common import APP_DIR, Rec, Slot, take_rank


class RecordingsPage:
    """Recordings step: the takes of each team and fight, the take list, Make project.
    A mixin of videomaker.launcher.Recordings (no __init__)."""
    def layout_video(self, p: "Paint", w: float, h: float, card, cols, loose):
        """The Recordings page (below the title and the top bar drawn by layout)."""
        # the takes on the left (down to the bottom), a column on the right for notices (and later tools)
        side = self.side_box(w, h)
        px0, py0, px1, py1 = 120, 160, side[0] - 20, h - 24
        p.glass((px0, py0, px1, py1), 20)
        if cols:
            self.draw_columns(p, card, cols, (px0 + 22, py0 + 18, px1 - 22, py1 - 18))
        else:
            p.text((px0 + px1) / 2, (py0 + py1) / 2, self.message or "…", 13, "semi", fill=DIM, anchor="center",
                   width=px1 - px0 - 80, lines=3)

        # notices: right column
        self.notices(p, w, h, box=side, extra=[
            _("Not used: {files}").format(files=", ".join(Path(r.path).name for r in loose)) if loose else ""])

        # the yellow button + the round one next to it (card folder)
        # an unchecked slot (a wrong reading) is left out of the project; a slot with no take still blocks
        ready = bool(cols) and not self.pending and all(s.takes for c in cols for s in c) \
            and any(s.chosen for c in cols for s in c)
        if card or not cols:
            bx, by, bw, bh = self.big_button(p, w, h, _("Make project"), self.make_project if ready else self.not_ready,
                                             ready)
        else:   # no card for this run yet: the next step is the card
            bx, by, bw, bh = self.big_button(p, w, h, _("Next: Card"), lambda: self.show_page("card"), ready, "next")
        self.round_button(p, w - 36 - 37, by + bh / 2, "card", self.open_card_folder, "cards")
        slot = next((s for c in cols for s in c if s.key == self.takes_open), None)
        if slot:
            self.draw_take_list(p, w, h, slot)
        else:
            self.takes_open = None

    def draw_columns(self, p, card, cols, box):
        x0, y0, x1, y1 = box
        gap = 22
        n = len(cols)
        cw = min((x1 - x0 - gap * (n - 1)) / n, 760)       # one lone fight doesn't fill the whole panel (left)
        head, space = 28, 16
        rows = max(len(c) for c in cols)
        chips = 60 if any(len(s.takes) > 1 for c in cols for s in c if s.kind == "fight") else 0
        avail = (y1 - y0) - rows * head - (rows - 1) * space - chips
        cap = cw * 9 / 16
        if rows == 2:
            team_h = min(avail * 0.44, cap)
            fight_h = min(avail - team_h, cap)
        else:
            team_h, fight_h = 0, min(avail, cap)
        for ci, col in enumerate(cols):
            cx = x0 + ci * (cw + gap)
            y = y0
            for slot in col:
                is_team = slot.kind == "team"
                count = (ngettext("{n} take", "{n} takes", len(slot.takes)).format(n=len(slot.takes))
                         if slot.takes else _("missing"))
                count_w = p.tw(count, 9)
                p.text(cx + 2, y, slot.title.upper() if is_team else slot.title, 10 if is_team else 12, "semi",
                       fill=GOLD_HEX if is_team else WHITE, width=cw - 12 - count_w, lines=1)
                p.text(cx + cw - 2, y + 3, count, 9, fill=FAINT if slot.takes else "#ff9f9f", anchor="ne")
                y += head
                if is_team:
                    names = card.teams.get(int(slot.key[4:]), []) if card else []
                    self.draw_team(p, slot, names, cx, y, cw, team_h)
                    y += team_h + space
                else:
                    self.draw_fights(p, slot, cx, y, cw, fight_h)

    def draw_team(self, p, slot, names, x, y, w, th):
        chosen = next((r for r in slot.takes if r.path == slot.chosen), None)
        shown = chosen or max(slot.takes, key=lambda r: r.mtime, default=None)   # unchecked: the newest, dimmed
        box = (x, y, x + w, y + th)
        self.tile(p, shown, box, selected=bool(chosen), dim=not chosen and self.hover_key != ("tile", getattr(shown, "path", "")))
        if shown:
            label = (", ".join(names) or ", ".join(shown.ident.chars[:3]) or _("Team screen")) if chosen \
                else _("Left out  ·  click to use it")
            p.text(x + 14, y + th - 12, label, 10, "semi", fill=WHITE if chosen else DIM, anchor="sw",
                   width=w - 28, lines=1)
            self.hits.append((box, lambda s=slot, r=shown: self.choose(s, r), ("tile", shown.path)))
        else:
            p.text(x + w / 2, y + th / 2, self.fit(_("No team clip yet"), 10, "", w - 16), 10, fill=FAINT, anchor="center")

    def draw_fights(self, p, slot, x, y, w, th):
        takes = sorted(slot.takes, key=take_rank, reverse=True)
        if not takes:
            p.glass((x, y, x + w, y + th), 14, tint=(0, 0, 0, 40))
            p.text(x + w / 2, y + th / 2, self.fit(_("No fight recorded yet"), 10, "", w - 16), 10, fill=FAINT, anchor="center")
            return
        chosen = next((r for r in takes if r.path == slot.chosen), None)
        shown = chosen or takes[0]          # unchecked (a wrong reading): the best take, dimmed, click to use it
        box = (x, y, x + w, y + th)
        self.tile(p, shown, box, selected=bool(chosen), dim=not chosen and self.hover_key != ("tile", shown.path))
        sc = shown.ident.score
        big = fmt_score(sc) if sc is not None or shown.ident.game != "HSR" else shown.ident.mode
        p.text(x + 14, y + th - 32, big, 20 if sc is not None else 15, "semi", fill=WHITE if chosen else DIM,
               anchor="sw", width=w - 28, lines=1)
        line = self.take_line(shown) if chosen else _("Left out  ·  click to use it")
        p.text(x + 14, y + th - 12, line, 9, fill=DIM, anchor="sw", width=w - 28, lines=1)
        self.hits.append((box, lambda s=slot, r=shown: self.choose(s, r), ("tile", shown.path)))
        # the other takes: a row of chips, best score first
        others = [r for r in takes if r is not shown]
        y += th + 10
        chip_w, chip_h = 88, 50
        per_row = max(1, int((w + 8) // (chip_w + 8)))
        for i, r in enumerate(others[:per_row]):
            bx = x + i * (chip_w + 8)
            if i == per_row - 1 and len(others) > per_row:
                hot = self.hover_key == f"more:{slot.key}"
                p.glass((bx, y, bx + chip_w, y + chip_h), 10, tint=(255, 255, 255, 60 if hot else 30))
                p.text(bx + chip_w / 2, y + chip_h / 2, self.fit(_("+{n} more").format(n=len(others) - per_row + 1), 9, "semi",
                                                                 chip_w - 8), 9, "semi",
                       fill=WHITE if hot else DIM, anchor="center")
                self.hits.append(((bx, y, bx + chip_w, y + chip_h), lambda k=slot.key: self.open_takes(k),
                                  f"more:{slot.key}"))
                break
            self.tile(p, r, (bx, y, bx + chip_w, y + chip_h), selected=False, r=10,
                      dim=self.hover_key != ("tile", r.path))
            p.text(bx + chip_w / 2, y + chip_h - 5, fmt_score(r.ident.score), 9, "semi", anchor="s")
            self.hits.append(((bx, y, bx + chip_w, y + chip_h), lambda s=slot, rr=r: self.choose(s, rr),
                              ("tile", r.path)))

    def open_takes(self, key):
        self.takes_open, self.take_page = key, 0
        self.redraw()

    def close_takes(self):
        if self.takes_open:
            self.takes_open = None
            self.redraw()

    def draw_take_list(self, p, w, h, slot):
        """Every take of one fight (or team), best score first, over the page. Click one to use it."""
        p.composite(Image.new("RGBA", p.img.size, (6, 4, 20, 150)))
        p.texts.clear()                     # the page's text is canvas text, drawn on top: drop it under the list
        p.icons.clear()
        self.hits.append(((0, 0, w, h), self.close_takes, "shade"))       # click outside: close
        takes = sorted(slot.takes, key=take_rank, reverse=True)
        x0, y0, x1, y1 = 150, 70, w - 60, h - 50
        p.glass((x0, y0, x1, y1), 22, tint=(24, 18, 60, 200))
        self.hits.append(((x0, y0, x1, y1), lambda: None, "takes"))       # clicks inside don't close
        p.text(x0 + 28, y0 + 22, slot.title, 18, "semi")
        p.text(x0 + 28, y0 + 56, ngettext("{n} take", "{n} takes", len(takes)).format(n=len(takes)) + "  ·  "
               + _("best score first  ·  click one to use it, the checked one to leave this out, double-click to "
                   "watch it"), 10, fill=DIM, width=x1 - x0 - 200, lines=2)
        cx, cy = x1 - 34, y0 + 34
        hot = self.hover_key == "close"
        p.circle(cx, cy, 36, (255, 255, 255, 60 if hot else 30))
        p.text(cx, cy, "✕", 11, "semi", anchor="center")
        self.hits.append(((cx - 18, cy - 18, cx + 18, cy + 18), self.close_takes, "close"))
        gx0, gy0, gx1, gy1 = x0 + 28, y0 + 92, x1 - 28, y1 - 24
        gap = 14
        n = len(takes)
        cols_n = max(3, min(6, int((gx1 - gx0 + gap) // 230)))
        tw = (gx1 - gx0 - gap * (cols_n - 1)) / cols_n
        th = tw * 9 / 16
        rows_fit = max(1, int((gy1 - gy0 + gap) // (th + 34 + gap)))
        pages = max(1, -(-n // (cols_n * rows_fit)))
        self.take_page = min(getattr(self, "take_page", 0), pages - 1)
        start = self.take_page * cols_n * rows_fit
        for i, r in enumerate(takes[start:start + cols_n * rows_fit]):
            bx = gx0 + (i % cols_n) * (tw + gap)
            by = gy0 + (i // cols_n) * (th + 34 + gap)
            sel = r.path == slot.chosen
            self.tile(p, r, (bx, by, bx + tw, by + th), selected=sel, r=12,
                      dim=not sel and self.hover_key != ("tile", r.path))
            p.text(bx + 10, by + th - 8, fmt_score(r.ident.score), 14, "semi", anchor="sw")
            when = time.strftime("%H:%M", time.localtime(r.mtime)) if r.mtime else ""
            p.text(bx + 2, by + th + 8, f"#{start + i + 1}  ·  {when}  ·  {self.take_line(r).split('  ·  ', 1)[-1]}",
                   9, fill=DIM, width=tw, lines=1)
            self.hits.append(((bx, by, bx + tw, by + th),
                              lambda s=slot, rr=r: (self.choose(s, rr), self.close_takes()), ("tile", r.path)))
        if pages > 1:
            for d, label, cx in ((-1, "‹", x1 - 120), (1, "›", x1 - 70)):
                ok = 0 <= self.take_page + d < pages
                key = f"page{d}"
                p.circle(cx, y0 + 64, 34, (255, 255, 255, (60 if self.hover_key == key else 30) if ok else 10))
                p.text(cx, y0 + 64, label, 14, "semi", fill=WHITE if ok else FAINT, anchor="center")
                if ok:
                    self.hits.append(((cx - 17, y0 + 47, cx + 17, y0 + 81),
                                      lambda dd=d: (setattr(self, "take_page", self.take_page + dd), self.redraw()), key))
            p.text(x1 - 145, y0 + 64, f"{self.take_page + 1}/{pages}", 9, fill=DIM, anchor="e")

    def take_line(self, r: Rec) -> str:
        i = r.ident
        bits = [Path(r.path).name, f"{int(i.duration // 60)}:{int(i.duration % 60):02d}"]
        if i.kind == "fight" and i.game == "HI3" and not i.finished:
            bits.append(_("no results screen: unfinished?"))
        elif i.score_from == "hud":
            bits.append(_("score from HUD: check"))
        elif any("check" in n for n in i.notes):
            bits.append(_("score: check"))
        return "  ·  ".join(bits)

    def tile(self, p, rec: Rec | None, box, selected=False, r=14, dim=False):
        x0, y0, x1, y1 = p.B(box)
        size = (max(2, x1 - x0), max(2, y1 - y0))
        R = p.K(r)
        pic = self.picture(rec.thumb) if rec else None
        if pic is None:
            p.glass(box, r, tint=(0, 0, 0, 50))
            return
        p.composite(tile_picture(pic, size, R, dim), x0, y0)
        if selected:
            p.outline(box, r, GOLD + (255,), 2)
            p.circle(box[2] - 21, box[1] + 21, 26, YELLOW + (255,))
            p.icon(box[2] - 21, box[1] + 21, "check", 9, YELLOW_INK)
        else:
            hot = self.hover_key == ("tile", rec.path)
            p.outline(box, r, (255, 255, 255, 150 if hot else 60), 1)

    def ribbon_parts(self, card, cols) -> list[str]:
        n = len(self.recs)
        parts = [ngettext("{n} recording", "{n} recordings", n).format(n=n)]
        if card:
            title = card.title
            for word in ("Honkai Impact 3rd", "Exalted", "Memorial Arena"):
                title = title.replace(word, "")
            parts.append(title.strip() or Path(card.path).stem)
        else:
            parts.append(_("no card yet"))
        if self.pending:
            parts.append(_("reading…"))
        else:
            ok = sum(1 for c in cols for s in c if s.chosen)
            out = sum(1 for c in cols for s in c if s.takes and not s.chosen)
            parts.append((_("{ok}/{total} ready").format(ok=ok, total=sum(len(c) for c in cols))
                          + (("  ·  " + _("{n} left out").format(n=out)) if out else ""))
                         if cols else _("nothing found"))
        return parts

    def choose(self, slot: Slot, rec: Rec):
        """Click a take to use it; click the checked one again to uncheck it (a wrong reading or pick):
        the slot is then left out of the project until a take of it is clicked."""
        if rec.path == slot.chosen:
            self.choices[slot.key] = ""
            self.message = _("{title}: left out (click a take to use it again)").format(title=slot.title)
        else:
            self.choices[slot.key] = rec.path
            self.message = _("{title}: using {name}").format(title=slot.title, name=Path(rec.path).name)
        self.redraw()

    def open_card_folder(self):
        if Path(self.cfg.card_folder).is_dir():
            os.startfile(self.cfg.card_folder)

    def not_ready(self):
        self.message = _("Still reading…") if self.pending else self.summary()
        self.redraw()

    # ------------------------------------------------------------ result
    def make_project(self):
        cols, _loose = self.slots()
        content = [s.chosen for c in cols for s in c if s.chosen]
        preset = self.preset()
        if preset not in self.book.presets:
            self.message = _("Can't tell which preset this is (no results screen read).")
            return self.redraw()
        pdir = APP_DIR / preset
        last = pdir / f"{preset}.vmproj"
        proj = Project.load(last) if last.exists() else scan_folder(pdir)
        proj.preset = preset
        proj.content = content
        proj.settings["output"] = ""        # a new video: Settings › Folders › Rendered videos (Render › Change… for this one)
        card = self.card()
        png = None
        if self.card_out and Path(self.card_out).exists():       # the card just made in the Card step
            png = Path(self.card_out)
        elif card:
            png = next((Path(card.path).with_suffix(e) for e in (".png", ".jpg")
                        if Path(card.path).with_suffix(e).exists()), None)
        if png:
            proj.card = [str(png).replace("\\", "/")]
        thumb = self.run_thumbnail()
        if thumb:
            proj.thumbnail = thumb.replace("\\", "/")
        proj.rules_file = str(default_rules_path())
        name = png.stem if png else Path(card.path).stem if card else preset
        out = pdir / f"{name}.vmproj"
        proj.save(out)
        self.project_path = str(out)
        self.cproj_key = ("", 0.0)              # read it again
        self.show_page("clips")
        self.message = _("Project saved: {name}. Check the clips, then Music & Render.").format(name=out.name)
        self.redraw()
