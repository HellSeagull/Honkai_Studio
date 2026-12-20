"""Render step: video settings, the render, the YouTube description and tags."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path
from tkinter import filedialog, messagebox

from studio.i18n import _, N_, ngettext
from .. import cardstep as cs
from .. import cleanup
from .. import description
from ..engine import CODECS, Cancelled, Renderer, plan, tr_message
from ..engine import Project, output_default
from ..rules import SECTIONS
from studio.look import YELLOW, WHITE, DIM, FAINT, GOLD_HEX, rounded_picture, Paint
from .common import fmt_len


class RenderPage:
    """Render step: video settings, the render, the YouTube description and tags.
    A mixin of videomaker.launcher.Recordings (no __init__)."""
    # ================================================================ Render page
    RESOLUTIONS = ["2560x1440", "1920x1080", "1280x720", "3840x2160", "1080x1920"]
    CODEC_HINTS = {"av1-gpu": N_("NVIDIA AV1: about half the size of x264, as fast (RTX 40+; else x264 is used)"),
                   "x264": N_("plays everywhere, the biggest file"),
                   "x265": N_("15-20 % smaller than x264, about 8× slower")}

    def render_ribbon(self, cols) -> list[str]:
        proj = self.clips_project(cols)
        if not proj:
            return [_("Render"), _("no project yet")]
        s = proj.settings
        return [f"{s.get('width')}×{s.get('height')}  {s.get('fps')} fps", str(s.get("codec")),
                Path(output_default(proj)).name]

    def layout_render(self, p: "Paint", w: float, h: float, cols):
        proj = self.clips_project(cols)
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20)
        if not proj:
            self.notices(p, w, h)
            p.text((px0 + px1) / 2, (py0 + py1) / 2 - 14, _("No project yet"), 15, "semi", anchor="center")
            p.text((px0 + px1) / 2, (py0 + py1) / 2 + 16, self.fit(_("Pick the takes on Recordings, then Make project."), 11, "", px1 - px0 - 40), 11,
                   fill=DIM, anchor="center")
            self.big_button(p, w, h, _("Recordings"), lambda: self.show_page("video"), True, "next")
            return
        s = proj.settings
        rules = self.clip_rules()
        self.clip_media([f for sec in SECTIONS for f in getattr(proj, sec)] + list(proj.music))
        rows = self.clip_rows(rules)
        total = sum(k or 0 for r in rows.values() for *_x, k in r)
        n_clips = sum(len(r) for r in rows.values())
        out = output_default(proj)
        self.notices(p, w, h, self.message or _("Check the settings, then Render video. The description (.txt) is "
                                                 "written next to the video at the end."))

        # ---- left: what will be made
        ix0, ix1 = px0 + 28, px1 - 28
        lx1 = ix0 + (ix1 - ix0) * 0.42
        y = py0 + 24
        if not proj.thumbnail and self.run_thumbnail():          # made after Make project
            self.set_thumbnail(self.run_thumbnail())
            proj.thumbnail = self.run_thumbnail()
        cover = proj.cover()
        pic = self.picture(cover) if cover else None
        cw = lx1 - ix0
        txt = Path(out).with_suffix(".txt")
        chips = [(_("Change…"), "folder", self.pick_output, "rout"),
                 (_("Open folder"), "folder", lambda: self.open_output(out), "ropen"),
                 (_("Write description"), "edit", self.write_description, "rdesc"),
                 (_("Copy tags"), "check", self.copy_tags, "rtags")]
        # a short window (150 % on a 1080p screen): the gaps shrink by f and the picture gets smaller (still 16:9),
        # so the lines under it stay in the panel
        chip_rows, cx = 1, ix0
        for label, *_x in chips:
            bw = 46 + p.tw(label, 10, "semi")
            if cx + bw > lx1 + 4:
                chip_rows, cx = chip_rows + 1, ix0
            cx += bw + 10
        under = 18 + 52 + 20 + 26 + chip_rows * 38 + 6 + (2 * p.line_h(9) if Path(out).exists() else 0)
        room = py1 - 16 - y
        f = 1.0 if room >= cw * 9 / 16 + under else 0.8
        ch = max(60, min(cw * 9 / 16, room - under * f))
        tw_pic = ch * 16 / 9                                     # = cw unless the window is short
        if pic is not None:
            x0, y0, x1, y1 = p.B((ix0, y, ix0 + tw_pic, y + ch))
            p.composite(rounded_picture(pic, (x1 - x0, y1 - y0), p.K(14)), x0, y0)
            is_thumb = cover == proj.thumbnail
            tag = (_("THUMBNAIL") if is_thumb else _("CARD  ·  no thumbnail yet") if cs.thumb_templates(proj.preset)
                   else _("CARD"))
            tag = self.fit(tag, 8, "semi", tw_pic - 44)
            tb = (ix0 + 10, y + 10, ix0 + 26 + p.tw(tag, 8, "semi"), y + 32)
            p.glass(tb, 11, tint=(10, 8, 30, 150))
            p.text(tb[0] + 8, y + 21, tag, 8, "semi", fill=GOLD_HEX, anchor="w")
        else:
            p.glass((ix0, y, ix0 + tw_pic, y + ch), 14, tint=(0, 0, 0, 60))
            p.text(ix0 + tw_pic / 2, y + ch / 2, self.fit(_("no thumbnail or card"), 11, "", tw_pic - 20), 11, fill=FAINT,
                   anchor="center")
        y += ch + 18 * f
        p.text(ix0, y, fmt_len(total), 26, "semi")
        p.text(ix0 + 150, y + 10, self.fit(ngettext("{n} clip", "{n} clips", n_clips).format(n=n_clips) + "  ·  "
                                           + ngettext("{n} music track", "{n} music tracks", len(proj.music)).format(
                                               n=len(proj.music)), 11, "", lx1 - ix0 - 150), 11, fill=DIM)
        y += 52 * f
        p.text(ix0, y, _("OUTPUT"), 9, "semi", fill=GOLD_HEX)
        y += 20 * f
        p.text(ix0, y, self.fit(out, 10, "", cw), 10, fill=WHITE)
        y += 26 * f
        cx, bh = ix0, 30 * f
        for label, ic, fn, key in chips:
            bw = 46 + p.tw(label, 10, "semi")
            if cx + bw > lx1 + 4:
                cx, y = ix0, y + 38 * f
            box = (cx, y, cx + bw, y + bh)
            p.glass(box, 15, tint=(255, 255, 255, 50 if self.hover_key == key else 22))
            p.icon(cx + 18, y + bh / 2, ic, 9)
            p.text(cx + 32, y + bh / 2, label, 10, "semi", anchor="w")
            self.hits.append((box, fn, key))
            cx += bw + 10
        y += 44 * f
        if Path(out).exists():
            st = Path(out).stat()
            when, size = time.strftime("%d/%m %H:%M", time.localtime(st.st_mtime)), cleanup.fmt_size(st.st_size)
            if not self.drive_has_bin(out):
                text = _("Already rendered {when}, {size}: this drive has no Recycle Bin, so rendering again asks you first.")
            elif txt.exists():
                text = _("Already rendered {when}, {size}: rendering again moves it (and its description) to the Recycle Bin.")
            else:
                text = _("Already rendered {when}, {size}: rendering again moves it to the Recycle Bin.")
            p.text(ix0, y, text.format(when=when, size=size), 9, fill=FAINT, width=cw, lines=2)

        # ---- right: video settings
        rx0 = lx1 + 40
        p.glass((rx0, py0 + 24, ix1, py1 - 24), 16, tint=(10, 8, 30, 70))
        y = py0 + 40
        rows_v = ((_("Resolution"), "res", "cycle", ""), (_("Frames per second"), "fps", "num", "fps"),
                  (_("Codec"), "codec", "cycle", ""), (_("Quality"), "crf", "num", _("lower = better, bigger (23 = good)")),
                  (_("Fade between clips"), "fade", "num", _("s, 0 = hard cut")),
                  (_("Still pictures last"), "image_duration", "num", _("s (when the rule doesn't say)")),
                  (_("Videos fill the frame"), "fill", "bool", _("scaled up, edges cut: no black bars")))
        # the fields' column starts where the longest hint still fits inside the panel
        fx = ix1 - 20 - max(230, 80 + max(p.tw(r[3], 8) for r in rows_v))
        fx = max(fx, rx0 + 28 + max(p.tw(r[0], 10) for r in rows_v) + 16)
        p.text(rx0 + 20, y + 8, _("VIDEO"), 9, "semi", fill=GOLD_HEX, anchor="w")
        y += 30
        res = f"{s.get('width')}x{s.get('height')}"
        # rows 38 apart, closer in a short window (smaller fields below 30), the progress line kept under them
        prog = 40 if (self.rendering or self.rprog[1]) else 0
        step = max(25, min(38, (py1 - 32 - prog - y) / (len(rows_v) + 30 / 38)))
        fh = min(28, step - 2)
        c = fh / 2
        for label, key, kind, hint in rows_v:
            p.text(rx0 + 28, y + c, label, 10, fill=DIM, anchor="w")
            if kind == "num":
                e = self.sound_entry(key, s.get(key, ""))
                self.widgets.append((e.frame, (fx, y, fx + 70, y + fh)))
                p.text(fx + 80, y + c, self.fit(hint, 8, "", ix1 - 12 - fx - 80), 8, fill=FAINT, anchor="w")
            elif kind == "bool":
                on = bool(s.get(key, True))
                box = (fx, y + c - 11, fx + 46, y + c + 11)
                p.pill(box, (YELLOW if on else (90, 84, 130)) + (255,))
                p.circle(box[2] - 11 if on else box[0] + 11, y + c, 16, (28, 26, 18, 255) if on else (220, 215, 240, 255))
                p.text(fx + 80, y + c, self.fit(hint if on else _("fitted whole, black bars"), 8, "", ix1 - 12 - fx - 80), 8,
                       fill=FAINT, anchor="w")
                self.hits.append((box, lambda k=key: self.toggle_video(k), ("rbool", key)))
            else:
                cur = res if key == "res" else str(s.get(key))
                box = (fx, y + 1, fx + 230, y + fh - 1)
                p.glass(box, 13, tint=(255, 255, 255, 30))
                p.text((box[0] + box[2]) / 2, y + c, cur, 10, "semi", anchor="center")
                for d, ic, bx in ((-1, "left", box[0] + 14), (1, "right", box[2] - 14)):
                    hk = ("rcyc", key, d)
                    p.icon(bx, y + c, ic, 8, WHITE if self.hover_key == hk else DIM)
                    self.hits.append(((bx - 13, box[1], bx + 13, box[3]), lambda k=key, d=d: self.cycle_video(k, d), hk))
                if key == "codec":
                    y += 30 * step / 38
                    p.text(fx + 230, y + 8 * step / 38, self.fit(_(self.CODEC_HINTS[cur]) if cur in self.CODEC_HINTS else "", 8, "", fx + 230 - rx0 - 28), 8,
                           fill=FAINT, anchor="e")
            y += step

        # ---- progress
        f, msg = self.rprog
        if self.rendering or msg:
            by0 = min(py1 - 90, max(y, py1 - 32 - prog) + 4)
            p.rect((rx0 + 28, by0, ix1 - 28, by0 + 8), (255, 255, 255, 30))
            p.rect((rx0 + 28, by0, rx0 + 28 + (ix1 - rx0 - 56) * max(0.0, min(1.0, f)), by0 + 8), YELLOW + (255,))
            p.text(rx0 + 28, by0 + 18, self.fit(f"{f * 100:4.1f} %   {msg}", 10, "", ix1 - rx0 - 56), 10, fill=DIM)

        if self.rendering:
            bx, by, bw, bh = self.big_button(p, w, h, _("Rendering… {percent} %").format(percent=f"{self.rprog[0] * 100:.0f}"), lambda: None, False,
                                             "render")
            self.round_button(p, w - 36 - 37, by + bh / 2, "close", self.cancel_render, "rcancel")
        else:
            # over an existing video (recycled first) Enter doesn't start it: a render replaces it and takes minutes
            bx, by, bw, bh = self.big_button(p, w, h, _("Render video"), self.start_render, True, "render",
                                             primary=not Path(out).exists())
            self.round_button(p, w - 36 - 37, by + bh / 2, "folder", lambda: self.open_output(out), "rfolder")

    def toggle_video(self, key):
        self.commit_sound()
        self.cproj.settings[key] = not bool(self.cproj.settings.get(key, True))
        self.save_clips()
        self.redraw()

    def cycle_video(self, key, d):
        self.commit_sound()
        s = self.cproj.settings
        if key == "res":
            cur = f"{s.get('width')}x{s.get('height')}"
            opts = self.RESOLUTIONS if cur in self.RESOLUTIONS else [cur] + self.RESOLUTIONS
            wv, hv = opts[(opts.index(cur) + d) % len(opts)].split("x")
            s["width"], s["height"] = int(wv), int(hv)
        else:
            opts = list(CODECS)
            cur = s.get("codec")
            s["codec"] = opts[((opts.index(cur) if cur in opts else 0) + d) % len(opts)]
        self.save_clips()
        self.redraw()

    def pick_output(self):
        proj = self.cproj
        cur = output_default(proj)
        f = filedialog.asksaveasfilename(parent=self, defaultextension=".mp4", filetypes=[("MP4", "*.mp4")],
                                         initialdir=str(Path(cur).parent), initialfile=Path(cur).name)
        if f:
            proj.settings["output"] = str(Path(f)).replace("\\", "/")
            self.save_clips()
            self.redraw()

    def open_output(self, out):
        out = Path(out)
        if out.exists():
            subprocess.Popen(f'explorer /select,"{out}"')
        elif out.parent.is_dir():
            os.startfile(out.parent)

    def render_inputs(self):
        """(project, rules, output) ready to use, or None with the reason in the notices."""
        self.commit_sound()
        proj, rules = self.cproj, self.clip_rules()
        if rules is None:
            self.message = _("⚠ No rules for this preset: fix rules.json (✎ on the Clips page).")
        elif not any(getattr(proj, sec) for sec in SECTIONS):
            self.message = _("Add some clips first (Clips page).")
        elif missing := [f for sec in SECTIONS for f in getattr(proj, sec) if not Path(f).exists()]:
            self.message = _("⚠ File not found: {name}").format(name=Path(missing[0]).name) + (
                f" (+{len(missing) - 1})" if len(missing) > 1 else "")
        else:
            return proj, rules, output_default(proj)     # the automatic name isn't saved: it follows the folder
        self.redraw()
        return None

    def description_text(self, proj, rules) -> str:
        cfg, values = self.book.description(proj.preset)
        return description.build(plan(proj, rules), proj.card[0] if proj.card else None, cfg, values, proj.music,
                                 preset=proj.preset)

    def start_render(self):
        if self.rendering:
            return
        got = self.render_inputs()
        if not got:
            return
        proj, rules, out = got
        out, note = self.make_room(proj, out)
        if out is None:
            return
        self.remember_music()
        import copy
        proj = copy.deepcopy(proj)                 # edits made while it renders don't change this render
        self.rendering, self.rprog = True, (0.0, _("Starting…"))
        self.message = _("Rendering {name}…").format(name=Path(out).name) + (f"  ·  {note}" if note else "")
        self.renderer = Renderer(proj, rules, lambda f, m: self.calls.put(
            lambda f=f, m=m: (setattr(self, "rprog", (f, tr_message(m, _))), self.redraw_later())))

        def work():
            try:
                self.renderer.render(out)
                left = 0
                try:
                    self.calls.put(lambda: (setattr(self, "rprog", (1.0, _("Writing the description (looking up the "
                                                                            "songs on YouTube)…"))), self.redraw_later()))
                    text = self.description_text(proj, rules)
                    description.write(out, text)
                    left = text.count("?:??")
                except Exception:                  # never fail a render over the description
                    pass
                self.calls.put(lambda: self.render_done(out, left))
            except Cancelled:
                self.calls.put(lambda: self.render_end(_("Render cancelled."), (0.0, "")))
            except Exception as e:
                msg = tr_message(str(e), _)
                self.calls.put(lambda: self.render_end(_("⚠ Render failed: {error}").format(error=msg[:300]), (0.0, "")))
        threading.Thread(target=work, daemon=True).start()
        self.redraw()

    def drive_has_bin(self, path) -> bool:
        """cleanup.has_recycle_bin, remembered per drive (asked at every repaint of the note)."""
        drive = os.path.splitdrive(os.path.abspath(str(path)))[0].lower()
        bins = self.__dict__.setdefault("_drive_bins", {})
        if drive not in bins:
            bins[drive] = cleanup.has_recycle_bin(path)
        return bins[drive]

    def make_room(self, proj, out) -> tuple[str | None, str]:
        """Before a render over an existing video: the old one (and its description) goes to the Recycle Bin, never
        deleted for good. Returns (output to render to, note for the notices), or (None, "") to not render."""
        old = Path(out)
        if not old.exists():
            return out, ""
        files = [old] + ([old.with_suffix(".txt")] if old.with_suffix(".txt").exists() else [])
        _done, failed = cleanup.recycle(files)
        if not old.exists():
            return out, _("the previous render is in the Recycle Bin")
        new = cleanup.free_path(old)
        if old in failed and self.drive_has_bin(old):    # open in a player, or "No" to Windows' question
            self.message = _("⚠ Couldn't move the old {name} to the Recycle Bin (is it open in a player?): close it, "
                             "then render again.").format(name=old.name)
            self.redraw()
            return None, ""
        if old in failed:                                # a drive without a Recycle Bin (USB stick, network share)
            ans = messagebox.askyesnocancel(
                _("Render again"),
                _("{name} is on a drive without a Recycle Bin: replacing it would delete the old video for good.\n\n"
                  "Yes: render to a new file, {new}.\nNo: replace the old video for good.\nCancel: don't render.")
                .format(name=old.name, new=new.name), parent=self)
            if ans is None:
                return None, ""
            if ans is False:
                return out, ""
            note = _("rendered to a new file, {new}").format(new=new.name)
        else:                                            # a test file (checks.json): recycle() never touches it
            note = _("{name} is a test file (checks.json): rendered to {new} instead").format(name=old.name, new=new.name)
        proj.settings["output"] = str(new).replace("\\", "/")   # the project's output from now on (Done page)
        self.save_clips()
        return str(new), note

    def render_end(self, message, prog):
        self.rendering, self.renderer, self.rprog = False, None, prog
        self.message = message
        self.redraw()

    def render_done(self, out, left):
        self._final_thumbs.pop(out, None)
        done = _("Done: {name} (+ its description)").format(name=Path(out).name)
        if left:
            done += ". " + ngettext("{n} chapter time left as ?:??", "{n} chapter times left as ?:??", left).format(n=left)
        self.render_end(done, (1.0, _("Done")))
        if self.page == "render":
            self.show_page("done")
            self.message = _("Rendered {name}. Publish it, or clean up.").format(name=Path(out).name)
            self.redraw()

    def cancel_render(self):
        if self.renderer:
            self.renderer.cancel()
            self.rprog = (self.rprog[0], _("Cancelling…"))
            self.redraw()

    def write_description(self, project_file: str = "", why: str = ""):
        """Write (again) the video's .txt: the open project's, or project_file's (the Done page's)."""
        if project_file:
            try:
                proj = Project.load(project_file)
                self.clip_rules()
                rules = self.book.ruleset(proj.preset)
                out = output_default(proj)
            except Exception as e:
                self.message = _("⚠ Description failed: {error}").format(error=e)
                return self.redraw()
        else:
            got = self.render_inputs()
            if not got:
                return
            proj, rules, out = got
        self.message = (why + " " if why else "") + _("Writing the description (looking up the songs on YouTube)…")
        self.redraw()

        def work():
            try:
                text = self.description_text(proj, rules)
                path = description.write(out, text)
                n = text.count("?:??")
                msg = (why + " " if why else "") + (
                    ngettext("Description written: {name} ({n} chapter time left as ?:??: they are filled in by the render)",
                             "Description written: {name} ({n} chapter times left as ?:??: they are filled in by the render)",
                             n).format(name=Path(path).name, n=n) if n
                    else _("Description written: {name}").format(name=Path(path).name))
            except Exception as e:
                msg = _("⚠ Description failed: {error}").format(error=e)
            self.calls.put(lambda: (setattr(self, "message", msg), self.redraw()))
        threading.Thread(target=work, daemon=True).start()

    def copy_tags(self):
        got = self.render_inputs()
        if not got:
            return
        proj, rules, out = got
        cfg, values = self.book.description(proj.preset)

        def work():
            try:
                tags = description.tags_text(plan(proj, rules), proj.card[0] if proj.card else None, cfg, values,
                                             preset=proj.preset)
            except Exception as e:
                tags = None
                err = str(e)

            def ui():
                if tags:
                    self.clipboard_clear()
                    self.clipboard_append(tags)
                    self.update()
                    ntags = tags.count(",") + 1
                    self.message = ngettext("Tags copied: {n} tag, {used}/{limit} characters",
                                            "Tags copied: {n} tags, {used}/{limit} characters", ntags).format(
                        n=ntags, used=description.yt_len(tags.split(",")), limit=description.TAGS_LIMIT)
                elif tags is None:
                    self.message = _("⚠ Tags failed: {error}").format(error=err)
                else:
                    self.message = _("No tags for this preset (\"tags\" in rules.json)")
                self.redraw()
            self.calls.put(ui)
        threading.Thread(target=work, daemon=True).start()
