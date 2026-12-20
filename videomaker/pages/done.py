"""Done step: the final video, clean up, publish on YouTube (PublishDialog)."""
from __future__ import annotations

import hashlib
import os
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import TYPE_CHECKING

from PIL import Image

from studio.i18n import _, N_, ngettext
from .. import identify as idf
from .. import cleanup, history, shorts, youtube
from ..engine import VIDEO_EXT
from ..engine import Project, output_default, probe, videos_dir
from studio.look import (YELLOW, YELLOW_INK, WHITE, DIM, FAINT, UI, UI_SEMI, YELLOW_HEX, GOLD_HEX, rounded_picture,
                          Paint)
from .common import THUMBS, short_path

if TYPE_CHECKING:
    from ..launcher import Recordings

PRIVACY = {"private": N_("private"), "unlisted": N_("unlisted"), "public": N_("public")}   # YouTube's values stay English


def privacy_name(value: str) -> str:
    return _(PRIVACY[value]) if value in PRIVACY else value


class DonePage:
    """Done step: the final video, clean up, publish on YouTube (PublishDialog).
    A mixin of videomaker.launcher.Recordings (no __init__)."""
    @staticmethod
    def phases_saved_at(take: str, preset: str) -> float:
        """When the take's phases were last saved in Study (0: not in the library)."""
        try:
            from ..phases import Library, video_id
            f = Library(preset).dir / f"{video_id(take)}.json"
            return f.stat().st_mtime if f.exists() else 0.0
        except Exception:
            return 0.0

    def final_video(self, cols) -> tuple[str, str]:
        """(project, rendered video) — the video may not exist yet. With no run in the recordings folder (takes
        cleaned up or moved), the newest render of the game shown instead (past_render), so its Shorts can still
        be edited. Not while the folder is still being read: its run may be the one to show."""
        pp = self.find_project(cols)
        self.past_render = ""
        if not pp and not self.pending and not any(s.chosen for c in cols for s in c):
            pp = self.past_render = self.last_render(self.folder_game())
        if not pp:
            return "", ""
        try:
            return pp, output_default(Project.load(pp))
        except Exception:
            return pp, ""

    def last_render(self, game: str = "") -> str:
        """The project of the newest finished video of this game (its preset's rules.json "game" / "tags_game";
        "" = any game): per video, the newest .vmproj saved before it was written (several projects of a preset
        write the same <preset>.mp4). Looked up at most every 5 s per game."""
        now = time.monotonic()
        cache = getattr(self, "_last_render", None)
        if cache and cache[0] == game and now - cache[1] < 5:
            return cache[2]
        from .common import APP_DIR
        best = {}                                       # video -> (project mtime, project, video mtime)
        for f in APP_DIR.glob("*/*.vmproj"):
            try:
                proj = Project.load(f)
                if not proj.preset or f.parent.name != proj.preset:
                    continue
                if game and self.preset_game(proj.preset) != game:
                    continue
                video = output_default(proj)
                vt, pt = os.path.getmtime(video), f.stat().st_mtime
            except Exception:
                continue
            key = os.path.normcase(video)
            if pt <= vt + 60 and pt > best.get(key, (0.0,))[0]:
                best[key] = (pt, str(f), vt)
        pick = max(best.values(), key=lambda b: b[2])[1] if best else ""
        self._last_render = (game, now, pick)
        return pick

    def run_preset(self) -> str:
        """The run's preset; for a past render, its project's."""
        if self.preset() or not getattr(self, "past_render", ""):
            return self.preset()
        try:
            return Project.load(self.past_render).preset
        except Exception:
            return ""

    def take_sets(self, cols, loose) -> dict[str, list[str]]:
        used = [s.chosen for c in cols for s in c if s.chosen]
        others = [t.path for c in cols for s in c for t in s.takes if t.path != s.chosen]
        return {"used": used, "others": others, "loose": [r.path for r in loose]}

    def final_thumb(self, video: str) -> str:
        """A frame of the finished video (made in the background, then redrawn)."""
        try:
            key = f"{video}|{os.path.getmtime(video)}"
        except OSError:
            return ""
        if key not in self._final_thumbs:
            self._final_thumbs[key] = ""
            out = THUMBS / (hashlib.md5(key.encode()).hexdigest()[:16] + "_final.jpg")

            def work():
                try:
                    if not out.exists():
                        THUMBS.mkdir(parents=True, exist_ok=True)
                        img = idf.grab(video, probe(video).duration * 0.35)
                        img.resize((640, 360), Image.LANCZOS).save(out, quality=88)
                    self.calls.put(lambda: (self._final_thumbs.__setitem__(key, str(out)), self.redraw()))
                except Exception:
                    pass
            threading.Thread(target=work, daemon=True).start()
        return self._final_thumbs[key]

    def done_ribbon(self, cols) -> list[str]:
        pp, video = self.final_video(cols)
        if not pp:
            return [_("Done?"), _("no project yet")]
        if not video or not Path(video).exists():
            return [_("Done?"), Path(pp).stem[:40], _("not rendered yet")]
        title = cleanup.title_of(video)
        return [_("Past render") if self.past_render else _("Finished video"), title if len(title) <= 46 else title[:44] + "…"]

    def layout_done(self, p: "Paint", w: float, h: float, cols, loose):
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20)
        pp, video = self.final_video(cols)
        rendered = bool(video) and Path(video).exists()
        # left: the finished video
        vx0, vy0 = px0 + 26, py0 + 24
        fight_shorts = rendered and shorts.per_fight(self.short_cfg())     # a row of Shorts under Publish
        main_up = rendered and self.uploading_of(video)    # the video's upload bar: the Shorts go on a row under it
        gap = 66 if main_up else 48                         # Publish row → Shorts row (the bar is 58 high)
        vw = min((px1 - px0) * 0.5, (py1 - py0 - (110 + gap + 2 if fight_shorts or main_up else 110)) * 16 / 9)
        vh = vw * 9 / 16
        if rendered:
            pic = self.picture(self.final_thumb(video))
            if pic is not None:
                x0, y0, x1, y1 = p.B((vx0, vy0, vx0 + vw, vy0 + vh))
                p.composite(rounded_picture(pic, (x1 - x0, y1 - y0), p.K(14)), x0, y0)
            else:
                p.glass((vx0, vy0, vx0 + vw, vy0 + vh), 14, tint=(0, 0, 0, 60))
            hot = self.hover_key == "watch"
            p.outline((vx0, vy0, vx0 + vw, vy0 + vh), 14, (255, 255, 255, 150 if hot else 70), 1)
            p.circle(vx0 + vw / 2, vy0 + vh / 2, 64, (20, 16, 40, 210 if hot else 170))
            p.icon(vx0 + vw / 2 + 2, vy0 + vh / 2, "play", 18, YELLOW_HEX)
            self.hits.append(((vx0, vy0, vx0 + vw, vy0 + vh), lambda v=video: os.startfile(v), "watch"))
            try:
                info = probe(video)
                dur = f"{int(info.duration // 60)}:{int(info.duration % 60):02d}"
            except Exception:
                dur = "?"
            stamp = time.strftime("%d/%m %H:%M", time.localtime(os.path.getmtime(video)))
            has_txt = Path(video).with_suffix(".txt").exists()
            p.text(vx0, vy0 + vh + 14, self.fit(cleanup.title_of(video), 11, "semi", vw), 11, "semi")
            facts = [Path(video).name, dur, cleanup.fmt_size(cleanup.size_of([video])),
                     _("rendered {stamp}").format(stamp=stamp), _("description ✓") if has_txt else _("no description")]
            p.text(vx0, vy0 + vh + 40, "  ·  ".join(facts), 9, fill=FAINT, width=vw, lines=2)
            # Publish on YouTube
            py = vy0 + vh + 72
            done = youtube.published(video)
            outs = [shorts.short_path(video)] + [shorts.short_path(video, n) for n in range(1, 10)]
            up_short = any(self.uploading_of(o) for o in outs)
            # The video and its Shorts are published independently (each has its own <file>.youtube.json):
            # a Short's Publish stays usable before, after or while the video uploads (then it waits its turn).
            if main_up:
                self.draw_upload(p, vx0, py, vw)
                label = None
            elif done:
                label = _("On YouTube ({privacy}) · open in Studio").format(privacy=privacy_name(done.get("privacy", "")))
                fn = lambda u=done.get("studio") or done.get("url"): os.startfile(u)
            elif self.queued_of(video):
                label, fn = _("Publish queued · click to unqueue"), (lambda v=video: self.unqueue(v))
            else:
                label, fn = _("Publish on YouTube"), (lambda v=video, pj=pp: self.open_publish(v, pj))
            if label:
                label = self.fit(label, 10, "semi", vw - 56)
                box = (vx0, py, vx0 + 56 + p.tw(label, 10, "semi"), py + 38)
                p.glass(box, 19, tint=(255, 60, 60, 90 if self.hover_key == "yt" else 60) if not done
                        else (255, 255, 255, 50 if self.hover_key == "yt" else 26))
                p.icon(vx0 + 20, py + 19, "check" if done else "clock" if self.queued_of(video) else "play", 10)
                p.text(vx0 + 38, py + 19, label, 10, "semi", anchor="w")
                self.hits.append((box, fn, "yt"))
                self.draw_short(p, box[2] + 12, py, vx0 + vw, video, pp, cols)
            else:                                           # the video uploads: its Short on the row under the bar
                self.draw_short(p, vx0, py + gap, vx0 + vw, video, pp, cols)
            by = py
            if fight_shorts:
                by = self.draw_fight_shorts(p, vx0, py + gap, vw, video, pp, cols) - 38
            if up_short:                                    # the Short's upload: its bar under the buttons
                self.draw_upload(p, vx0, by + 52, vw, _("Uploading the Short"))
        else:
            p.glass((vx0, vy0, vx0 + vw, vy0 + vh), 14, tint=(0, 0, 0, 60))
            lines = ((_("No project yet"), _("Recordings → Make project, render it in Video Maker, then come back here."))
                     if not pp else
                     (_("Not rendered yet"),
                      _("Render {name} in Video Maker: it shows up here when it's written.").format(name=Path(pp).stem)))
            p.text(vx0 + vw / 2, vy0 + vh / 2 - 14, self.fit(lines[0], 14, "semi", vw - 20), 14, "semi", fill=DIM,
                   anchor="center")
            p.text(vx0 + vw / 2, vy0 + vh / 2 + 14, lines[1], 10, fill=FAINT, anchor="n", width=vw - 40, lines=3)

        # right: what happens on confirm
        sets = self.take_sets(cols, loose)
        dest = self.cfg.data.get("finished_folder") or str(videos_dir())
        rx0, rx1 = vx0 + vw + 40, px1 - 26
        y = py0 + 24
        p.text(rx0, y, self.fit(_("WHEN YOU CONFIRM"), 10, "semi", rx1 - rx0), 10, "semi", fill=GOLD_HEX)
        y += 32
        rows = [("move", _("Move the video and its description"),
                 _("to {folder}, named after its title").format(folder=short_path(dest)), rendered)]
        for key, label in (("used", _("Takes used in the video")), ("others", _("Other takes of this run")),
                           ("loose", _("Files not recognised"))):
            files = cleanup.with_sidecars(sets[key])
            if sets[key]:
                rows.append((key, f"{label}  ({len(sets[key])})",
                             _("to the Recycle Bin  ·  {size}").format(size=cleanup.fmt_size(cleanup.size_of(files))), True))
        for key, label, detail, possible in rows:
            on = self.done_opts[key] and possible
            box = (rx0, y - 4, rx1, y + 44)
            hot = self.hover_key == f"opt:{key}"
            if hot:
                p.glass(box, 12, tint=(255, 255, 255, 22))
            if on:
                p.circle(rx0 + 18, y + 14, 24, YELLOW + (255,))
                p.icon(rx0 + 18, y + 14, "check", 8, YELLOW_INK)
            else:
                p.outline((rx0 + 6, y + 2, rx0 + 30, y + 26), 12, (255, 255, 255, 120), 1)
            p.text(rx0 + 42, y + 2, self.fit(label, 11, "semi", rx1 - rx0 - 50), 11, "semi", fill=WHITE if possible else FAINT)
            p.text(rx0 + 42, y + 24, detail, 9, fill=DIM if possible else FAINT, width=rx1 - rx0 - 50, lines=2)
            if possible:
                self.hits.append((box, lambda k=key: self.toggle_opt(k), f"opt:{key}"))
            y += 58
        y += 6
        p.text(rx0, y, self.fit(_("ALWAYS KEPT"), 10, "semi", rx1 - rx0), 10, "semi", fill=GOLD_HEX)
        y += 26
        for line in (_("The card and its description (Template Generator output)"),
                     _("The project file (.vmproj) and the preset folders, Output included"),
                     _("Nothing is deleted for good: the Recycle Bin can restore every take")):
            p.text(rx0, y, line, 9, fill=DIM, width=rx1 - rx0, lines=2)
            y += max(20, p.text_h(line, 9, "", rx1 - rx0, 2) + 6)
        study = self.preset() == "SUPERSTRING" and sets["used"]
        if study:
            y += 12
            box = (rx0, y, rx0 + 330, y + 36)
            p.glass(box, 18, tint=(255, 255, 255, 50 if self.hover_key == "study" else 26))
            p.icon(rx0 + 22, y + 18, "edit", 11)
            p.text(rx0 + 42, y + 18, self.fit(_("Label the fight in Study first (phase library)"), 10, "semi", 330 - 50), 10, "semi",
                   anchor="w")
            self.hits.append((box, lambda v=sets["used"][0]: self.open_study(v), "study"))
        if rendered and pp:
            # the description is older than what it is made of: the phases (Study) or the card's .txt (Week…)
            txt = Path(video).with_suffix(".txt")
            why = ""
            if txt.exists():
                made = txt.stat().st_mtime
                if study and self.phases_saved_at(sets["used"][0], "SUPERSTRING") > made:
                    why = _("phases changed")
                else:
                    try:
                        card = Project.load(pp).card
                        ctxt = Path(card[0]).with_suffix(".txt") if card else None
                        if ctxt and ctxt.exists() and ctxt.stat().st_mtime > made:
                            why = _("card changed")
                    except Exception:
                        pass
            stale = bool(why)
            label = _("Rewrite description") + (f"  ·  {why}" if why else "")
            y += 46 if study else 12
            label = self.fit(label, 10, "semi", rx1 - rx0 - 60)
            box = (rx0, y, rx0 + max(330, 60 + p.tw(label, 10, "semi")), y + 36)
            p.glass(box, 18, tint=(255, 214, 64, 110 if self.hover_key == "redesc" else 80) if stale
                    else (255, 255, 255, 50 if self.hover_key == "redesc" else 26))
            p.icon(rx0 + 22, y + 18, "edit", 11)
            p.text(rx0 + 42, y + 18, label, 10, "semi", anchor="w")
            self.hits.append((box, lambda pj=pp: self.write_description(pj), "redesc"))

        past = _("No run in the recordings folder: this is the last render. Its Shorts can be edited and made "
                 "again (✎ next to each); clean up needs the run's takes.")
        self.notices(p, w, h, self.message or (past if self.past_render and rendered else
                                               _("Watch it once more, then confirm: it's done.") if rendered else
                                               _("This step tidies up once the video is rendered and OK.")))
        ready = (rendered and not self.cleaning and not self.pending and not self.uploading and not self.rendering
                 and not self.past_render)
        bx, by, bw, bh = self.big_button(p, w, h, _("Cleaning up…") if self.cleaning else _("It's done · Clean up"),
                                         self.clean_up if ready else self.not_done, ready, "clean",
                                         primary=False)    # recycles the run's takes: a click, never Enter
        self.round_button(p, w - 36 - 37, by + bh / 2, "back", lambda: self.show_page("video"), "back")

    # ------------------------------------------------------------ publish on YouTube
    def uploading_of(self, video) -> bool:
        """True while this video (the final one or its Short) is the one uploading."""
        up = getattr(self, "up_video", "")
        return bool(self.uploading and up and os.path.normcase(str(up)) == os.path.normcase(str(video)))

    def queued_of(self, video) -> bool:
        """True while this file waits for the upload in progress to finish (Publish pressed during it)."""
        key = os.path.normcase(str(video))
        return any(os.path.normcase(str(post.video)) == key for post, _t in getattr(self, "up_queue", []))

    def unqueue(self, video):
        key = os.path.normcase(str(video))
        self.up_queue = [q for q in getattr(self, "up_queue", []) if os.path.normcase(str(q[0].video)) != key]
        self.message = _("{name} won't be uploaded (taken out of the queue).").format(name=Path(video).name)
        self.redraw()

    def open_publish(self, video: str, project: str):
        """The Publish window of the video or of one of its Shorts. Each file is published on its own (its own
        <file>.youtube.json): a Short needs neither the video's upload nor its end. During an upload, Upload
        queues it (one upload at a time, the next starts when it ends)."""
        if youtube.published(video):
            return self.already_up(video)
        if self.uploading_of(video) or self.queued_of(video):
            self.message = (_("{name} is already uploading.") if self.uploading_of(video)
                            else _("{name} is already queued.")).format(name=Path(video).name)
            return self.redraw()
        PublishDialog(self, video, project)

    def already_up(self, video):
        """The guard against a second upload: say where the video already is."""
        done = youtube.published(video) or {}
        self.message = _("{name} is already on YouTube ({url}): it won't be uploaded again.").format(
            name=Path(video).name, url=done.get("url") or done.get("studio") or "")
        self.redraw()

    def start_upload(self, post: "youtube.Post", playlist_title: str):
        if youtube.published(post.video):
            return self.already_up(post.video)          # never twice
        if self.uploading_of(post.video) or self.queued_of(post.video):
            return
        if self.uploading:                              # one at a time: it starts when this one ends
            self.up_queue = getattr(self, "up_queue", []) + [(post, playlist_title)]
            self.message = _("Queued “{title}” ({privacy}): it uploads when the current upload ends "
                             "(click it again to take it out).").format(title=post.title, privacy=privacy_name(post.privacy))
            return self.redraw()
        self.uploading = _("Uploading… {percent} %").format(percent=0)
        self.up_video = str(post.video)
        self.up_prog = (0.0, _("Signing in…"))
        self.up_cancel = cancel = threading.Event()
        self.message = _("Uploading “{title}” ({privacy})…").format(title=post.title, privacy=privacy_name(post.privacy))
        self.redraw()

        def progress(frac, msg):
            self.calls.put(lambda: (setattr(self, "uploading", _("Uploading… {percent} %").format(percent=f"{frac * 100:.0f}")),
                                    setattr(self, "up_prog", (frac, msg)), self.redraw_later()))

        def work():
            try:
                yt = youtube.service(interactive=False)
                res = youtube.upload(yt, post, progress, cancel)
                msg = (_("On YouTube: {url}  ({privacy}, goes public {when} UTC)").format(
                           url=res["url"], privacy=privacy_name(res["privacy"]),
                           when=post.publish_at[:16].replace("T", " "))
                       if post.publish_at else
                       _("On YouTube: {url}  ({privacy})").format(url=res["url"], privacy=privacy_name(res["privacy"])))
                if playlist_title and not res["warnings"]:
                    msg += "  ·  " + _("playlist {title}").format(title=playlist_title)
                if res["warnings"]:
                    msg += "  ·  ⚠ " + "; ".join(res["warnings"])
            except youtube.Cancelled as c:
                if c.removed:
                    msg = _("Upload cancelled, and the unfinished video was deleted from your channel.")
                else:
                    msg = _("Upload cancelled. ⚠ The unfinished video couldn't be found to delete: check YouTube Studio "
                            "→ Content and delete it there.")
            except youtube.UploadFailed as f:
                err = youtube._reason(f.error) if hasattr(f.error, "content") else f.error
                if f.removed:
                    msg = _("⚠ Upload failed: {error}. The unfinished video was deleted from your channel.").format(error=err)
                elif f.left:
                    msg = _("⚠ Upload failed: {error}. A partial video may be left on your channel: check YouTube Studio "
                            "→ Content ({url}) and delete it there.").format(error=err, url=youtube.STUDIO_CONTENT)
                else:
                    msg = _("⚠ Upload failed: {error}").format(error=err)
            except Exception as e:
                msg = _("⚠ Upload failed: {error}").format(error=youtube._reason(e) if hasattr(e, "content") else e)
            self.calls.put(lambda: self.upload_ended(msg))
        threading.Thread(target=work, daemon=True).start()

    def upload_ended(self, msg: str):
        """Back on the Tk thread: the upload's result, then the next queued one (if any)."""
        self.uploading, self.up_cancel, self.up_prog = "", None, (0.0, "")
        while getattr(self, "up_queue", []):
            post, playlist_title = self.up_queue.pop(0)
            if youtube.published(post.video) or not Path(post.video).exists():
                continue                                # uploaded meanwhile, or gone: never twice
            self.start_upload(post, playlist_title)
            self.message = f"{msg}  ·  " + _("Next: “{title}”").format(title=post.title)
            return self.redraw()
        self.message = msg
        self.redraw()

    def draw_upload(self, p, x0, y, w, what: str = ""):
        """The upload's bar under the video: percentage, MB sent, speed, time left, and Cancel."""
        frac, msg = self.up_prog
        stopping = self.up_cancel is not None and self.up_cancel.is_set()
        bx1 = x0 + w - 130
        head = _("Cancelling…") if stopping else f"{what or _('Uploading to YouTube')}  {frac * 100:.0f} %"
        p.text(x0, y + 4, self.fit(head, 11, "semi", bx1 - x0), 11, "semi")
        p.rect((x0, y + 28, bx1, y + 36), (255, 255, 255, 30))
        p.rect((x0, y + 28, x0 + (bx1 - x0) * max(0.0, min(1.0, frac)), y + 36), (255, 70, 70, 255))
        p.text(x0, y + 44, self.fit(msg, 9, "", bx1 - x0), 9, fill=FAINT)
        if not stopping:
            box = (x0 + w - 110, y + 6, x0 + w, y + 40)
            p.glass(box, 17, tint=(255, 255, 255, 56 if self.hover_key == "upcancel" else 24))
            p.icon(box[0] + 20, y + 23, "close", 9)
            p.text(box[0] + 36, y + 23, self.fit(_("Cancel"), 10, "semi", box[2] - box[0] - 42), 10, "semi", anchor="w")
            self.hits.append((box, self.cancel_upload, "upcancel"))

    def cancel_upload(self):
        if self.up_cancel is not None and not self.up_cancel.is_set():
            self.up_cancel.set()
            self.message = _("Stopping the upload after the piece being sent…")
            self.redraw()

    def toggle_opt(self, key: str):
        self.done_opts[key] = not self.done_opts[key]
        self.redraw()

    def not_done(self):
        if not self.cleaning:
            self.message = (_("A past render: clean up works on a run in the recordings folder.") if self.past_render
                            else _("Render the video in Video Maker first: this step needs the finished file."))
            self.redraw()

    def open_study(self, video: str):
        """The Phase Study page on the fight; back here, the description is rewritten if phases were saved."""
        self._study_wait = (video, self.phases_saved_at(video, "SUPERSTRING"))
        self.message = _("Back from Phase Study: the description is rewritten if you saved the phases.")
        self.shell.switch("study", video=video, preset="SUPERSTRING", back=True)

    def clean_up(self):
        cols, loose = self.slots()
        pp, video = self.final_video(cols)
        if not video or not Path(video).exists() or self.cleaning or self.past_render:
            return
        sets = self.take_sets(cols, loose)
        dest = self.cfg.data.get("finished_folder") or str(videos_dir())
        trash = [f for k in ("used", "others", "loose") if self.done_opts[k] for f in cleanup.with_sidecars(sets[k])]
        lines = []
        if self.done_opts["move"]:
            lines.append("• " + _("Move {name} (+ .txt) to {folder}, as “{title}”").format(
                name=Path(video).name, folder=dest, title=cleanup.file_name(cleanup.title_of(video))))
        if trash:
            n_takes = len([f for f in trash if f.suffix.lower() in VIDEO_EXT])
            lines.append("• " + ngettext("Send {n} take ({size}) to the Recycle Bin",
                                         "Send {n} takes ({size}) to the Recycle Bin", n_takes).format(
                n=n_takes, size=cleanup.fmt_size(cleanup.size_of(trash))))
        if not lines:
            self.message = _("Nothing ticked: nothing to do.")
            return self.redraw()
        msg = _("The video is OK and finished?") + chr(10) * 2 + chr(10).join(lines) + chr(10) * 2 + \
            _("The Recycle Bin can restore the takes.")
        if not messagebox.askyesno(_("It's done?"), msg, parent=self):
            return
        self.cleaning = True
        self.message = _("Cleaning up…")
        self.redraw()
        move = self.done_opts["move"]
        run = self.history_run(cols, video)

        def work():
            report = []
            try:
                final = video
                if move:
                    moved = cleanup.move_final(video, dest)
                    final = str(moved[0])
                    report.append(_("Video moved to {folder}").format(folder=short_path(moved[0].parent)))
                try:
                    best = [f"{f['boss']} {f['score']:,}".replace(",", " ") for f in run["fights"]
                            if isinstance(f.get("score"), int) and history.is_new_best(run["preset"], f["boss"], f["score"])]
                    history.record(video=final, **run)
                    if best:
                        report.append(_("★ New best: {list}").format(list=", ".join(best)))
                except Exception as e:              # the history is a bonus: never stops the clean-up
                    report.append(_("⚠ history not saved: {error}").format(error=e))
                done, failed = cleanup.recycle(trash)
                if done:
                    report.append(ngettext("{n} file in the Recycle Bin", "{n} files in the Recycle Bin", len(done)).format(n=len(done)))
                no_bin = [f for f in failed if not cleanup.has_recycle_bin(f)]   # kept: Windows would delete them for good
                failed = [f for f in failed if f not in no_bin]
                if no_bin:
                    report.append(ngettext("⚠ {n} kept: its drive has no Recycle Bin: {names}",
                                           "⚠ {n} kept: their drive has no Recycle Bin: {names}", len(no_bin)).format(
                        n=len(no_bin), names=", ".join(f.name for f in no_bin[:3])))
                if failed:
                    report.append(ngettext("⚠ {n} could not be moved (open in a player?): {names}",
                                           "⚠ {n} could not be moved (open in a player?): {names}", len(failed)).format(
                        n=len(failed), names=", ".join(f.name for f in failed[:3])))
            except Exception as e:
                report.append(f"⚠ {e}")
            self.calls.put(lambda: self.cleaned("  ·  ".join(report)))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ Short (videomaker/shorts.py)
    def short_cfg(self) -> dict:
        return self.book.short(self.run_preset())       # with the user's Short title (Settings › Presets)

    def card_fight_names(self, cols) -> list[str]:
        """The boss of each fight line of the run's card .txt, in order ("Nikador ► Acheron - 0 Cycle" ->
        Nikador; "WoP ► Alien Guard: Supplement ► 47904" -> Alien Guard: Supplement)."""
        from .. import description
        try:
            proj = Project.load(self.find_project(cols))
            blocks = description.card_blocks(proj.card[0]) if proj.card else []
        except Exception:
            blocks = []
        return [n for n in (shorts.fight_name(l) for b in blocks for l in b.split("\n")) if n]

    def short_fights(self, cols) -> list[dict]:
        """The run's fights in video order: {take, boss, score, cycles, what (the score as the Short shows it)}.
        The boss's name: its full title as the game writes it (when the reading matched a known one), else the
        card's name for that fight, else "Fight n"; never raw OCR text."""
        recs = {r.path: r for r in self.recs.values()}
        fights, names = [], None
        for c in cols:
            for s in c:
                i = recs[s.chosen].ident if s.chosen in recs else None
                if s.kind == "fight" and i:
                    boss = idf.shown_boss(i)
                    if not boss:
                        names = self.card_fight_names(cols) if names is None else names
                        boss = names[len(fights)] if len(fights) < len(names) else _("Fight {n}").format(n=len(fights) + 1)
                    f = {"take": s.chosen, "boss": boss, "score": i.score, "cycles": i.cycles}
                    if f["cycles"] is not None:
                        f["what"] = f"{f['cycles']} cycle{'s' if f['cycles'] != 1 else ''}"
                    else:
                        f["what"] = f"{f['score']:,}".replace(",", " ") if isinstance(f["score"], int) else ""
                    fights.append(f)
        return fights

    def render_places(self, video: str, project: str) -> list[dict]:
        """shorts.render_fights, kept until the video, its description or the project change."""
        try:
            key = (video, project, os.path.getmtime(video), os.path.getmtime(Path(video).with_suffix(".txt")),
                   os.path.getmtime(project))
        except OSError:
            return []
        cache = getattr(self, "_places", None)
        if not cache or cache[0] != key:
            self._places = cache = (key, shorts.render_fights(video, project))
        return cache[1]

    def done_fights(self, cols, video: str, project: str) -> list[dict]:
        """The fights the per-fight Shorts show: the run's (short_fights), else for a past render the content
        clips found in the video's chapters. Each with its place in the video (start / end: a remake cuts it from
        there when the take is gone) and the name / score / title an edit saved (<video>.shorts.json)."""
        places = self.render_places(video, project) if video and project else []
        at = {os.path.normcase(os.path.normpath(pl["path"])): pl for pl in places}
        if not self.past_render:
            fights = [dict(f) for f in self.short_fights(cols)]
            for f in fights:
                pl = at.get(os.path.normcase(os.path.normpath(f["take"])))
                if pl:
                    f.update(start=pl["start"], end=pl["end"])
        else:
            fights = []
            for pl in [pl for pl in places if "►" in pl["label"]] or places:
                score, cycles = shorts.line_score(pl["label"])
                fights.append({"take": pl["path"], "boss": shorts.fight_name(pl["label"]) or _("Fight {n}").format(n=len(fights) + 1),
                               "score": score, "cycles": cycles, "what": shorts.what_of(score, cycles),
                               "start": pl["start"], "end": pl["end"]})
        edits = shorts.saved_edits(video) if video else {}
        for n, f in enumerate(fights, 1):
            f.update({k: v for k, v in edits.get(n, {}).items() if k in ("boss", "what", "title") and v})
        return fights

    def short_source(self, cols) -> tuple[str, str, str]:
        """(take, boss, score text) of the fight the Short shows: the best score, else the last fight."""
        f = shorts.best_fight(self.short_fights(cols))
        return (f["take"], f["boss"], f["what"]) if f else ("", "", "")

    def short_values(self, project: str, f: dict, n: int) -> tuple[list[str], dict]:
        """(card name parts, values) for fight n's Short title: the description's values ({version} {week}…)
        and the fight's {boss} {score} {cycles} {n} {pair}."""
        from .. import description
        cfg, dv = self.book.description(self.run_preset())
        values = {**dv, **{k: v for k, v in description.title_values(cfg, "", "").items() if v}}
        parts, card = [], None
        try:
            proj = Project.load(project)
            card = proj.card[0] if proj.card else None
            parts = description.card_parts(card)
        except Exception:
            pass
        values.update(description.game_values(cfg, card))   # the Card page's Version / Round
        fv = description.fight_values(cfg, card, parts)
        score = f["cycles"] if f.get("cycles") is not None else f.get("score")
        # {rank} {short}: the card's rank and short boss name of this fight (Memorial Arena: "SSS Kalpas")
        values.update({"rank": fv.get(f"rank{n}", ""), "short": fv.get(f"boss{n}") or f["boss"]})
        values.update({"boss": f["boss"], "n": n, "score": "" if score is None else str(score),
                       "cycles": "" if f.get("cycles") is None else str(f["cycles"]),
                       "pair": " ".join(parts[2 * n - 2:2 * n]) if len(parts) >= 2 * n else ""})
        return parts, values

    def draw_short(self, p, x, y, x1, video: str, project: str, cols):
        """Make a Short / Short ✓ · open + Publish Short, right of the Publish button (when there is room).
        One Short per fight ("per_fight"): their own row, under it (draw_fight_shorts)."""
        if shorts.per_fight(self.short_cfg()):
            return
        out = shorts.short_path(video)
        busy = getattr(self, "shorting", "") or (_("Uploading the Short…") if self.uploading_of(out) else "")
        if busy:
            items = [(busy, None, "", "short")]
        elif out.exists():
            done = youtube.published(out)
            items = [(_("Short ✓ · open"), lambda: os.startfile(out), "play", "short")]
            if done:
                items.append((_("Short on YouTube"), lambda u=done.get("studio") or done.get("url"): os.startfile(u),
                              "check", "short_yt"))
            elif self.queued_of(out):
                items.append((_("Short queued · unqueue"), lambda: self.unqueue(out), "clock", "short_yt"))
            else:
                items.append((_("Publish Short"), lambda: self.open_publish(str(out), project), "play", "short_yt"))
        else:
            items = [(_("Make a Short"), lambda: self.make_short(video, cols), "add", "short")]
        for label, fn, icon, key in items:
            bw = (56 if icon else 32) + p.tw(label, 10, "semi")
            if x + bw > x1:
                return
            box = (x, y, x + bw, y + 38)
            p.glass(box, 19, tint=(255, 255, 255, 50 if self.hover_key == key and fn else 26))
            if icon:
                p.icon(x + 20, y + 19, icon, 10)
            p.text(x + (38 if icon else 16), y + 19, label, 10, "semi", anchor="w")
            if fn:
                self.hits.append((box, fn, key))
            x += bw + 10

    def make_short(self, video: str, cols):
        take, boss, score = self.short_source(cols)
        if not take or not Path(take).exists():
            self.message = _("⚠ No fight take to make a Short from (the takes were cleaned up?).")
            return self.redraw()
        seconds = self.book.short(self.preset()).get("seconds", shorts.DEFAULT_SECONDS)
        title = cleanup.title_of(video)
        self.shorting = _("Short… {percent} %").format(percent=0)
        self.message = _("Making a {seconds} s Short from the end of {name}…").format(seconds=f"{seconds:g}", name=Path(take).name)
        self.redraw()

        def progress(frac):
            self.calls.put(lambda: (setattr(self, "shorting", _("Short… {percent} %").format(percent=f"{frac * 100:.0f}")),
                                    self.redraw_later()))

        def work():
            try:
                out = shorts.make_short(take, shorts.short_path(video), title, boss, score, seconds, progress)
                shorts.write_txt(video, out)
                msg = _("Short ready: {name} (Publish Short uploads it; YouTube files it under Shorts).").format(name=out.name)
            except Exception as e:
                msg = _("⚠ Short failed: {error}").format(error=e)
            self.calls.put(lambda: (setattr(self, "shorting", ""), setattr(self, "message", msg), self.redraw()))
        threading.Thread(target=work, daemon=True).start()

    def draw_fight_shorts(self, p, x0, y, w, video: str, project: str, cols) -> float:
        """One Short per fight: a row with Make Shorts (the missing ones), then per fight its name (opens it)
        and a round Publish / On YouTube button. Returns the row's bottom."""
        fights = self.done_fights(cols, video, project)
        if not fights:
            return y
        outs = [shorts.short_path(video, n) for n in range(1, len(fights) + 1)]
        busy = getattr(self, "shorting", "") or next(
            (_("Uploading Short {n}…").format(n=n) for n, o in enumerate(outs, 1) if self.uploading_of(o)), "")
        x, x1 = x0, x0 + w
        missing = [n for n, o in enumerate(outs, 1) if not o.exists()]
        label = busy or ((_("Make the Shorts") if len(missing) == len(outs) else _("Make {n} more").format(n=len(missing)))
                         if missing else "")
        if label:
            bw = (32 if busy else 56) + p.tw(label, 10, "semi")
            box = (x, y, x + bw, y + 38)
            p.glass(box, 19, tint=(255, 255, 255, 50 if self.hover_key == "shorts" and not busy else 26))
            if not busy:
                p.icon(x + 20, y + 19, "add", 10)
            p.text(x + (16 if busy else 38), y + 19, label, 10, "semi", anchor="w")
            if not busy:
                self.hits.append((box, lambda: self.make_shorts(video, project, cols), "shorts"))
            x += bw + 10
        made = [(n, o, f) for n, (o, f) in enumerate(zip(outs, fights), 1) if o.exists()]
        if made:
            share = (x1 - x - 10 * (len(made) - 1)) / len(made)
            for n, o, f in made:
                if share < 130:
                    break
                done = youtube.published(o)
                nb = (x, y, x + share - 88, y + 38)
                p.glass(nb, 19, tint=(255, 255, 255, 50 if self.hover_key == f"sh{n}" else 26))
                p.icon(x + 20, y + 19, "play", 10)
                p.text(x + 36, y + 19, self.fit(f"{n}. {f['boss']}", 10, "semi", share - 88 - 50), 10, "semi",
                       anchor="w")
                self.hits.append((nb, lambda o=o: os.startfile(o), f"sh{n}"))
                ex, key = x + share - 63, f"shed{n}"            # ✎: edit the name / title, make it again
                p.circle(ex, y + 19, 38, (255, 255, 255, 56 if self.hover_key == key and not busy else 26))
                p.icon(ex, y + 19, "edit", 9, WHITE if not busy else FAINT)
                if not busy:
                    self.hits.append(((ex - 19, y, ex + 19, y + 38),
                                      lambda n=n: self.edit_short(video, project, cols, n), key))
                cx, key = x + share - 19, f"shyt{n}"
                queued = not done and self.queued_of(o)          # Publish pressed during another upload
                p.circle(cx, y + 19, 19, (255, 255, 255, 50) if done else
                         (255, 255, 255, 56 if self.hover_key == key else 30) if queued else
                         (255, 60, 60, 120 if self.hover_key == key else 80))
                p.icon(cx + (0 if done or queued else 1), y + 19, "check" if done else "clock" if queued else "play", 9)
                fn = ((lambda u=done.get("studio") or done.get("url"): os.startfile(u)) if done
                      else (lambda o=o: self.unqueue(o)) if queued
                      else (lambda o=o: self.open_publish(str(o), project)))
                self.hits.append(((cx - 19, y, cx + 19, y + 38), fn, key))
                x += share + 10
        return y + 38

    def make_shorts(self, video: str, project: str, cols):
        """The missing per-fight Shorts, one after the other (each from the end of its own fight)."""
        cfg = self.short_cfg()
        fights = self.done_fights(cols, video, project)
        todo = []
        for n, f in enumerate(fights, 1):
            out = shorts.short_path(video, n)
            if out.exists():
                continue
            if (not f["take"] or not Path(f["take"]).exists()) and f.get("end") is None:
                self.message = _("⚠ Fight {n}'s take is gone (cleaned up?): no Short for {boss}.").format(n=n, boss=f["boss"])
                continue
            todo.append((n, f, out, f.get("title") or shorts.fight_title(cfg, *self.short_values(project, f, n))))
        if not todo:
            return self.redraw()
        seconds = cfg.get("seconds", shorts.DEFAULT_SECONDS)
        self.shorting = _("Shorts… {percent} %").format(percent=0)
        self.message = ngettext("Making {n} Short of {seconds} s, one per fight…", "Making {n} Shorts of {seconds} s, one per fight…",
                                len(todo)).format(n=len(todo), seconds=f"{seconds:g}")
        self.redraw()

        def work():
            made, errs = 0, []
            for k, (n, f, out, title) in enumerate(todo):
                def progress(frac, k=k):
                    pc = (k + frac) / len(todo) * 100
                    self.calls.put(lambda: (setattr(self, "shorting", _("Short {k}/{total}… {percent} %").format(
                        k=k + 1, total=len(todo), percent=f"{pc:.0f}")),
                                            self.redraw_later()))
                try:
                    if f["take"] and Path(f["take"]).exists():
                        shorts.make_short(f["take"], out, title.replace(" #Shorts", ""), f["boss"], f["what"],
                                          seconds, progress)
                    else:                                   # the take is gone: cut from the finished video
                        shorts.make_short(video, out, title.replace(" #Shorts", ""), f["boss"], f["what"],
                                          seconds, progress, start=f["start"], end=shorts.cut_end(video, f["end"]))
                    shorts.write_txt(video, out, title)
                    made += 1
                except Exception as e:
                    errs.append(f"{f['boss']}: {e}")
            msg = (ngettext("{n} Short ready, one per fight (each has its own Publish button).",
                            "{n} Shorts ready, one per fight (each has its own Publish button).", made).format(n=made)
                   + (f"  ⚠ {'; '.join(errs)}" if errs else ""))
            self.calls.put(lambda: (setattr(self, "shorting", ""), setattr(self, "message", msg), self.redraw()))
        threading.Thread(target=work, daemon=True).start()

    def edit_short(self, video: str, project: str, cols, n: int):
        """✎ on a per-fight Short: a sheet with its name, score text, title (pre-filled: the last edit, else what
        Make the Shorts uses) and description; Remake makes just this Short again (shorts.remake)."""
        from studio import sheet as sh
        if getattr(self, "shorting", ""):
            return
        fights = self.done_fights(cols, video, project)
        if not 0 < n <= len(fights):
            return
        f, out, cfg = dict(fights[n - 1]), shorts.short_path(video, n), self.short_cfg()
        if not out.exists():                            # not made yet: Make the Shorts (with any saved edit)
            return
        if self.uploading_of(out):
            self.message = _("This Short is uploading: edit it once the upload is done.")
            return self.redraw()
        auto = lambda boss: shorts.fight_title(cfg, *self.short_values(project, {**f, "boss": boss}, n))
        title0 = f.get("title") or auto(f["boss"])
        take_ok = bool(f.get("take")) and Path(f["take"]).exists()
        place = f.get("end") is not None
        data = {"boss": f["boss"], "what": f.get("what", ""), "title": title0}
        fields = [sh.Field("boss", _("Name on the Short"), "text", 520),
                  sh.Field("what", _("Score (yellow pill)"), "text", 200, hint=_("empty: no pill")),
                  sh.Field("title", _("Title"), "text", 620)]
        KEEP, AGAIN = _("Keep this Short's own description"), _("Again from the video's description")
        if out.with_suffix(".txt").exists():
            data["text"] = KEEP
            fields.append(sh.Field("text", _("Description (.txt)"), "choice", 330, (KEEP, AGAIN)))
        TAKE, VIDEO = _("Its take (the recording)"), _("The finished video ({name})").format(name=Path(video).name)
        if take_ok and place:
            data["source"] = TAKE
            fields.append(sh.Field("source", _("Cut from"), "choice", 330, (TAKE, VIDEO)))
        src = (_("from its take {name}").format(name=Path(f["take"]).name) if take_ok else
               _("from {name} at {start}–{end} (the take is gone)").format(
                   name=Path(video).name, start=f"{int(f['start'] // 60)}:{int(f['start'] % 60):02d}",
                   end=f"{int(f['end'] // 60)}:{int(f['end'] % 60):02d}") if place else "")
        if not src:
            self.message = _("⚠ Short {n} can't be made again: its take is gone and {name}'s description "
                             "has no chapters to find the fight in.").format(n=n, name=Path(video).name)
            return self.redraw()
        yt = youtube.published(out)
        sub = (_("Made again {src}; the old file goes to the Recycle Bin. ⚠ Already on YouTube: that copy keeps the old "
                 "version (replace it in YouTube Studio); it is never uploaded twice.") if yt
               else _("Made again {src}; the old file goes to the Recycle Bin. Publish uploads the new one.")
               ).format(src=src)

        def save():
            boss = " ".join((data.get("boss") or "").split())
            if not boss:
                raise ValueError(_("The name can't be empty."))
            title = " ".join((data.get("title") or "").split())
            if not title or (title == title0 and boss != f["boss"]):    # the title follows the new name
                saved = f.get("title") and f["boss"] and f["boss"] in title0
                title = shorts.clamp_title(title0.replace(f["boss"], boss)) if saved else auto(boss)
            if len(title) > shorts.TITLE_MAX:
                raise ValueError(_("The title is {n} characters: YouTube takes {max} at most.").format(
                    n=len(title), max=shorts.TITLE_MAX))
            what = " ".join((data.get("what") or "").split())
            self.remake_short(video, n, {**f, "boss": boss, "what": what}, title,
                              from_take=data.get("source", TAKE) == TAKE, keep_text=data.get("text", KEEP) == KEEP)
            self.sheet.saved_msg = self.message
        self.sheet = sh.Sheet(_("Short {n}: {boss}").format(n=n, boss=f["boss"]), sub,
                              [sh.Form(_("This Short"), data, fields)], save, save_label=_("Remake"))
        self.redraw()

    def remake_short(self, video: str, n: int, f: dict, title: str, from_take: bool = True, keep_text: bool = True):
        """Make per-fight Short n again in the background (shorts.remake), its progress on the Shorts row."""
        seconds = self.short_cfg().get("seconds", shorts.DEFAULT_SECONDS)
        take_ok = from_take and bool(f.get("take")) and Path(f["take"]).exists()
        self.shorting = _("Short {n}… {percent} %").format(n=n, percent=0)
        self.message = _("Making Short {n} again ({boss}) from {name}…").format(
            n=n, boss=f["boss"], name=Path(f["take"]).name if take_ok else Path(video).name)
        self.redraw()

        def progress(frac):
            self.calls.put(lambda: (setattr(self, "shorting", _("Short {n}… {percent} %").format(
                n=n, percent=f"{frac * 100:.0f}")), self.redraw_later()))

        def work():
            try:
                out = shorts.remake(video, n, f, title, seconds, from_take, keep_text, progress)
                msg = _("Short {n} made again: {name} (the old one is in the Recycle Bin).").format(n=n, name=out.name)
                if youtube.published(out):
                    msg += "  " + _("On YouTube the old version stays: replace it in YouTube Studio.")
            except Exception as e:
                msg = _("⚠ Short {n} not made again: {error}").format(n=n, error=e)
            self.calls.put(lambda: (setattr(self, "shorting", ""), setattr(self, "message", msg), self.redraw()))
        threading.Thread(target=work, daemon=True).start()

    def history_run(self, cols, video: str) -> dict:
        """The run as the score history keeps it (videomaker/history.py): each fight's chosen take."""
        recs = {r.path: r for r in self.recs.values()}
        fights = []
        for c in cols:
            for s in c:
                r = recs.get(s.chosen)
                i = r.ident if r else None
                if s.kind == "fight" and i:
                    fights.append({"boss": i.boss or i.boss_read or s.title, "score": i.score, "cycles": i.cycles})
        game = next((s.ident.game for s in recs.values() if s.ident and s.ident.game), "")
        link = (youtube.published(video) or {}).get("url", "")
        return {"preset": self.preset(), "title": cleanup.title_of(video), "fights": fights, "game": game,
                "youtube": link}

    def cleaned(self, report: str):
        self.cleaning = False
        self.project_path, self.card_out, self.draft_key = "", "", None
        self.choices.clear()
        self.scan()
        self.message = report or _("Done.")
        self.redraw()


class PublishDialog(tk.Toplevel):
    """What goes to YouTube, from the video's .txt, editable; Upload starts it in the background."""
    BG, FIELD, LINE = "#16123a", "#221c52", "#4b4385"

    def __init__(self, app: Recordings, video: str, project: str):
        super().__init__(app)
        self.app, self.video = app, video
        self.title(_("Publish on YouTube"))
        self.configure(bg=self.BG)
        self.transient(app.winfo_toplevel())
        k = app.k
        self.geometry(f"{int(760 * k)}x{int(720 * k)}+{app.winfo_rootx() + int(200 * k)}+{app.winfo_rooty() + int(40 * k)}")
        self.post = youtube.read_post(video)
        try:
            self.post.thumbnail = Project.load(project).cover() if project else ""
        except Exception:
            self.post.thumbnail = ""
        self.preset = app.preset()
        self.lists: list[tuple[str, str]] = []
        pad = dict(padx=int(18 * k), pady=(int(10 * k), 0))
        f = (UI, 10)

        def label(text):
            tk.Label(self, text=text, bg=self.BG, fg=GOLD_HEX, font=(UI_SEMI, 9), anchor="w").pack(fill="x", **pad)

        def entry(value):
            e = tk.Entry(self, bg=self.FIELD, fg=WHITE, insertbackground=WHITE, relief="flat", font=f,
                         highlightthickness=1, highlightbackground=self.LINE, highlightcolor=YELLOW_HEX)
            e.insert(0, value)
            e.pack(fill="x", padx=int(18 * k), pady=(int(4 * k), 0), ipady=int(4 * k))
            return e

        self.account = tk.Label(self, bg=self.BG, fg=DIM, font=f, anchor="w", justify="left", wraplength=int(720 * k))
        self.account.pack(fill="x", padx=int(18 * k), pady=(int(14 * k), 0))
        label(_("TITLE"))
        self.e_title = entry(self.post.title)
        row = tk.Frame(self, bg=self.BG)
        row.pack(fill="x", **pad)
        for i, (lab, attr) in enumerate(((_("VISIBILITY"), "vis"), (_("GOES PUBLIC AT (optional, your time)"), "when"))):
            col = tk.Frame(row, bg=self.BG)
            col.pack(side="left", fill="x", expand=i == 1, padx=(0 if i == 0 else int(14 * k), 0))
            tk.Label(col, text=lab, bg=self.BG, fg=GOLD_HEX, font=(UI_SEMI, 9), anchor="w").pack(fill="x")
            if attr == "vis":
                self.vis = ttk.Combobox(col, values=[privacy_name(v) for v in PRIVACY], state="readonly", width=12)
                self.vis.current(0)
                self.vis.pack(anchor="w", pady=(int(4 * k), 0))
            else:
                from studio.datepick import DateTimePicker
                picks = self.time_picks()
                first = next((v for _t, v in picks if v), "")
                from datetime import datetime
                self.when = DateTimePicker(col, self.BG, self.FIELD, self.LINE, WHITE, YELLOW_HEX, YELLOW_INK, f,
                                           datetime.strptime(first, "%Y-%m-%d %H:%M") if first else datetime.now(),
                                           empty_label=_("Now (no schedule)"))
                self.when.pack(anchor="w", pady=(int(4 * k), 0))
                picks = tk.Frame(col, bg=self.BG)
                picks.pack(fill="x", pady=(int(4 * k), 0))
                for text, value in self.time_picks():
                    tk.Button(picks, text=text, bg=self.FIELD, fg=WHITE, relief="flat", font=(UI, 9),
                              activebackground=self.LINE, activeforeground=WHITE, cursor="hand2",
                              command=lambda v=value: (self.when.delete(0, "end"), self.when.insert(0, v))
                              ).pack(side="left", padx=(0, int(6 * k)))
        label(_("PLAYLIST"))
        self.none = _("(none)")
        self.pl = ttk.Combobox(self, values=[self.none], state="readonly")
        self.pl.set(self.none)
        self.pl.pack(fill="x", padx=int(18 * k), pady=(int(4 * k), 0))
        label(_("THUMBNAIL"))
        trow = tk.Frame(self, bg=self.BG)
        trow.pack(fill="x", padx=int(18 * k), pady=(int(4 * k), 0))
        self.thumb_lbl = tk.Label(trow, text=Path(self.post.thumbnail).name or _("(none: YouTube picks a frame)"),
                                  bg=self.BG, fg=DIM, font=f, anchor="w")
        self.thumb_lbl.pack(side="left", fill="x", expand=True)
        tk.Button(trow, text=_("Change…"), command=self.pick_thumb, bg=self.FIELD, fg=WHITE, relief="flat",
                  activebackground=self.LINE, activeforeground=WHITE, font=f).pack(side="right")
        label(_("TAGS ({n})").format(n=len(self.post.tags)))
        self.e_tags = entry(", ".join(self.post.tags))
        label(_("DESCRIPTION"))
        self.desc = tk.Text(self, bg=self.FIELD, fg=WHITE, insertbackground=WHITE, relief="flat", font=(UI, 9),
                            height=9, wrap="word", highlightthickness=1, highlightbackground=self.LINE)
        self.desc.insert("1.0", self.post.description)
        self.desc.pack(fill="both", expand=True, padx=int(18 * k), pady=(int(4 * k), 0))
        self.note = tk.Label(self, bg=self.BG, fg=FAINT, font=(UI, 9), anchor="w", justify="left",
                             wraplength=int(720 * k))
        self.note.pack(fill="x", padx=int(18 * k), pady=(int(8 * k), 0))
        bar = tk.Frame(self, bg=self.BG)
        bar.pack(fill="x", padx=int(18 * k), pady=int(14 * k))
        self.go = tk.Button(bar, text="  " + _("Upload") + "  ", command=self.upload, bg=YELLOW_HEX, fg=YELLOW_INK, relief="flat",
                            activebackground="#ffec80", font=(UI_SEMI, 11), state="disabled")
        self.go.pack(side="right")
        tk.Button(bar, text=_("Cancel"), command=self.destroy, bg=self.FIELD, fg=WHITE, relief="flat",
                  activebackground=self.LINE, activeforeground=WHITE, font=f).pack(side="right", padx=int(10 * k))
        self.bind("<Escape>", lambda e: self.destroy())
        self.connect()

    # -- account
    def connect(self):
        if not youtube.ready():
            self.account.configure(text=_("⚠ Not set up yet: put client_secret.json in the youtube folder "
                                          "(README → Publish on YouTube), then open this again."), fg="#ff9f9f")
            self.note.configure(text=_("Folder: {folder}").format(folder=youtube.YT_DIR))
            youtube.YT_DIR.mkdir(parents=True, exist_ok=True)
            return
        self.account.configure(text=_("Signing in to YouTube… (a browser tab opens the first time)")
                               if not youtube.signed_in() else _("Connecting to YouTube…"))
        q = self.app.calls

        def work():
            try:
                yt = youtube.service(interactive=True)
                name, lists = youtube.channel(yt), youtube.playlists(yt)
                q.put(lambda: self.connected(name, lists))
            except Exception as e:                  # e is cleared after the except block: bind it now
                q.put(lambda e=e: self.signin_failed(e))
        threading.Thread(target=work, daemon=True).start()

    def signin_failed(self, e):
        if self.winfo_exists():
            self.account.configure(text=_("⚠ Sign-in failed: {error}").format(
                error=youtube._reason(e) if hasattr(e, "content") else e),
                                   fg="#ff9f9f")

    def connected(self, name, lists):
        if not self.winfo_exists():
            return
        self.lists = lists
        self.account.configure(text=_("Posting on: {name}").format(name=name), fg=WHITE)
        self.pl.configure(values=[self.none] + [t for _i, t in lists])
        want = self.app.cfg.data.get("youtube_playlists", {}).get(self.preset)
        self.pl.set(next((t for i, t in lists if i == want), self.none))
        self.note.configure(text=_("Uploads from your own Google project stay private until you switch them in "
                                   "YouTube Studio (or schedule them there), unless the project has been audited by Google."))
        self.go.configure(state="normal")

    def pick_thumb(self):
        f = filedialog.askopenfilename(parent=self, title=_("Thumbnail"), filetypes=[(_("Pictures"), "*.png *.jpg *.jpeg")],
                                       initialdir=str(Path(self.app.cfg.card_folder)))
        if f:
            self.post.thumbnail = f
            self.thumb_lbl.configure(text=Path(f).name)

    def time_picks(self) -> list[tuple[str, str]]:
        """One-click times for "goes public at": now (blank), today / tomorrow / next Saturday at the hour
        used last time (user_settings.json "publish_hour", 18:00 at first)."""
        from datetime import datetime, timedelta
        hour = self.app.cfg.data.get("publish_hour") or "18:00"
        try:
            h, m = (int(x) for x in hour.split(":"))
        except ValueError:
            h, m = 18, 0
        now = datetime.now()
        at = lambda d: d.replace(hour=h, minute=m, second=0, microsecond=0)
        out = [(_("Now"), "")]
        if at(now) > now + timedelta(minutes=20):
            out.append((_("Today {hour}").format(hour=hour), at(now).strftime("%Y-%m-%d %H:%M")))
        out.append((_("Tomorrow {hour}").format(hour=hour), at(now + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")))
        sat = now + timedelta(days=(5 - now.weekday()) % 7 or 7)
        if (sat - now).days > 1:
            out.append((_("Saturday {hour}").format(hour=hour), at(sat).strftime("%Y-%m-%d %H:%M")))
        return out

    def upload(self):
        from datetime import datetime, timezone
        p = self.post
        p.title = youtube.clean_title(self.e_title.get())
        p.description = youtube.clean_description(self.desc.get("1.0", "end").strip())
        p.tags = youtube.fit_tags([t.strip() for t in self.e_tags.get().split(",") if t.strip()])
        p.privacy = list(PRIVACY)[self.vis.current()]
        when = self.when.get().strip()
        if when:
            try:
                local = datetime.strptime(when, "%Y-%m-%d %H:%M").astimezone()
                p.publish_at = local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
                self.app.cfg.data["publish_hour"] = local.strftime("%H:%M")     # the next picks use this hour
                self.app.cfg.save()
            except ValueError:
                self.note.configure(text=_("⚠ Pick a date and a time"), fg="#ff9f9f")
                return
            if local <= datetime.now().astimezone():
                self.note.configure(text=_("⚠ That time has passed: pick a later one, or Now"), fg="#ff9f9f")
                return
        title = self.pl.get()
        p.playlist = next((i for i, t in self.lists if t == title), "")
        if p.playlist:
            self.app.cfg.data.setdefault("youtube_playlists", {})[self.preset] = p.playlist
            self.app.cfg.save()
        ask = (_("Upload “{title}” to YouTube as {privacy}, going public {when}?").format(
                   title=p.title, privacy=privacy_name(p.privacy), when=when) if when
               else _("Upload “{title}” to YouTube as {privacy}?").format(title=p.title, privacy=privacy_name(p.privacy)))
        if not messagebox.askyesno(_("Publish on YouTube"), ask, parent=self):
            return
        self.destroy()
        self.app.start_upload(p, "" if title == self.none else title)
