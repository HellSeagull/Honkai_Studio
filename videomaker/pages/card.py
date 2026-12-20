"""Card step glue: the Template Generator page (videomaker.tgpage) fed from the recordings."""
from __future__ import annotations

from pathlib import Path

from studio.i18n import _
from .. import cardstep as cs
from ..engine import Project
from studio.look import DIM, FAINT, GOLD_HEX, WHITE, Paint
from .common import PRESET_NAMES
from ..tgpage import PANEL_TINT


class CardPage:
    """Card step glue: the Template Generator page (videomaker.tgpage) fed from the recordings.
    A mixin of videomaker.launcher.Recordings (no __init__)."""
    def chosen_fights(self, cols) -> list:
        recs = {r.path: r for r in self.recs.values()}
        return [recs[s.chosen].ident for c in cols for s in c
                if s.kind == "fight" and s.chosen in recs and recs[s.chosen].ident]

    def sync_draft(self, cols):
        """(Re)build the run's card (and Hi3rd's thumbnail) when the chosen takes change; values typed stay
        while they don't."""
        preset = self.preset()
        fights = self.chosen_fights(cols)
        key = (preset, tuple(sorted((i.path, i.score or 0) for i in fights)))
        if key == self.draft_key or self.pending or self.tg_rendering is not None:
            return
        stems = cs.card_templates(preset, self.tg_dir()) if preset in cs.TEMPLATE_OF else []
        stem = stems[0] if stems else ""
        if stem and (self.tg_reading or stem in self.tg_failed):
            return                                   # its layers are being read (or can't be): wait
        self.draft_key = key
        self.draft, self.card_error = None, ""
        self.card_drafts = {}
        if not stem:
            return
        fs = cs.fights_from(fights)
        for other in stems[1:]:                      # the other templates made for this mode (template.json)
            try:
                self.card_drafts[other] = cs.prefill(preset, fs, self.tg_dir(), other)
            except Exception as e:
                self.tg_failed[other] = f"{other}: {e}"
        try:
            self.draft = self.card_drafts[stem] = cs.prefill(preset, fs, self.tg_dir(), stem)
        except cs.NoLayers:
            self.draft_key = None
            self.tg_read_layers(stem)
            return
        except Exception as e:
            self.card_error = _("Template Generator: {error}").format(error=e)
            return
        for thumb in cs.thumb_templates(preset, self.tg_dir()):
            try:
                self.tg_drafts[thumb] = cs.prefill_thumb(preset, fs, stem=thumb)
            except cs.NoLayers:
                self.tg_drafts.pop(thumb, None)      # read when its tab is opened
            except Exception as e:
                self.tg_failed[thumb] = f"{thumb}: {e}"
        self.card_state, self.card_out = "edit", ""
        if self.tg_stem in self.card_drafts:         # the card template chosen last stays chosen
            self.draft = self.card_drafts[self.tg_stem]
        else:
            self.tg_stem = stem

    def tg_dir(self) -> str:
        # the Template Generator's code lives in the app (Honkai_Studio/Template_Generator); the card folder
        # (Settings › Folders) is only where cards are saved, anywhere the user likes
        d = self.cfg.data.get("template_generator_dir")
        return d if d and (Path(d) / "template_engine.py").exists() else cs.DEFAULT_DIR

    # TemplatePage hooks
    def tg_tabs(self) -> list[str]:
        """The run's card, and its thumbnail for Hi3rd (Star Rail has none); before the recordings say which
        mode it is, every template of the game shown at the top right."""
        try:
            avail = cs.templates(self.tg_dir())
        except Exception:
            return []
        preset = self.preset()
        if preset in cs.TEMPLATE_OF:
            return [t for t in cs.card_templates(preset, self.tg_dir()) + cs.thumb_templates(preset, self.tg_dir())
                    if t in avail]
        game = self.folder_game()
        return [t for t in avail if not game or cs.game_of(t) == game]

    def tg_prefilled(self, stem: str):
        if self.draft is not None and self.draft.stem == stem:
            return self.draft
        return getattr(self, "card_drafts", {}).get(stem)

    def tg_set_tab(self, stem: str):
        """Another card template of the run (the starter one, a GIMP one…) becomes the run's card."""
        super().tg_set_tab(stem)
        got = getattr(self, "card_drafts", {}).get(stem)
        if got is not None and got is not self.draft:
            self.draft = got
            self.card_state = "done" if got.made and got.made == self.card_out else "edit"
            self.redraw()

    def tg_layers_done(self, stem: str):
        preset = self.preset()
        if self.draft is not None and self.draft.stem == stem:
            try:
                self.draft = self.card_drafts[stem] = cs.reload_draft(self.draft)
            except Exception as e:
                self.card_error = _("Template Generator: {error}").format(error=e)
        elif stem in cs.thumb_templates(preset) and stem not in self.tg_drafts:
            try:
                self.tg_drafts[stem] = cs.prefill_thumb(preset, self.draft.fights if self.draft else [], stem=stem)
            except Exception as e:
                self.tg_failed[stem] = f"{stem}: {e}"
        elif stem in cs.card_templates(preset):
            self.draft_key = None                   # first read: fill it from the recordings now

    def tg_changed(self, d):
        if d is self.draft and self.card_state == "done":
            self.card_state = "edit"
        super().tg_changed(d)

    def tg_rendered(self, d, res):
        if d is self.draft and not res.get("warning"):
            self.card_state, self.card_out = "done", d.made
            self.message += " " + _("Make project when you're ready.")
            self.relink()
        elif d.stem in cs.thumb_templates(self.preset()) and d.made:
            self.set_thumbnail(d.made)

    def run_thumbnail(self) -> str:
        """The YouTube thumbnail made for this run in the Card step ("" for Star Rail, or none made yet)."""
        for stem in cs.thumb_templates(self.preset()):
            try:
                d = self.tg_drafts.get(stem) or cs.load_draft(stem)     # (not kept: the Card step fills its own)
                out = cs.last_output(d) if d is not None else ""
            except Exception:
                out = ""
            if out:
                return out
        return ""

    def set_thumbnail(self, path: str):
        """Write the thumbnail into the run's project (Render shows it, Publish uploads it)."""
        pp = self.project_path
        if not pp or not Path(pp).exists():
            return
        try:
            proj = Project.load(pp)
            if proj.thumbnail != path:
                proj.thumbnail = path.replace("\\", "/")
                proj.save(pp)
                self.cproj_key = ("", 0.0)
        except Exception:
            pass

    def card_ribbon(self) -> list[str]:
        stem, d = self.tg_current()
        if d is None:
            return [_("Card"), _("reading the template…") if self.tg_reading else _("not ready")]
        if self.tg_rendering is d:
            state = _("generating…")
        elif d is self.draft and self.card_state == "done":
            state = _("card made")
        else:
            state = _("made") if d.made else _("ready to generate")
        name = cs.output_path(d).stem
        return [d.title.title(), name if len(name) <= 44 else name[:42] + "…", state]

    def layout_card(self, p: "Paint", w: float, h: float):
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        preset = self.preset()
        if preset in cs.TEMPLATE_OF and not cs.card_templates(preset, self.tg_dir()):
            return self.layout_no_template(p, (px0, py0, px1, py1), w, h, preset)
        self.tg_panel(p, (px0, py0, px1, py1), _("for this {name} run").format(name=PRESET_NAMES[preset])
                      if preset in PRESET_NAMES else "")
        stem, d = self.tg_current()
        self.notices(p, w, h, self.card_error or self.tg_notice(d))
        if self.tg_rendering is not None:
            bx, by, bw, bh = self.big_button(p, w, h, _("Generating…"), lambda: None, False, "gen")
        elif d is not None and d is self.draft and self.card_state == "done":
            bx, by, bw, bh = self.big_button(p, w, h, _("Make project"), self.make_project, True, "make")
        else:
            thumb = d is not None and "THUMBNAIL" in d.title.upper()
            ready = d is not None and not self.tg_reading and not self.sf_missing(d)
            bx, by, bw, bh = self.big_button(p, w, h, _("Generate thumbnail") if thumb else _("Generate card"),
                                             self.tg_generate if ready else lambda: None, ready, "gen",
                                             primary=not self.tg_overwrites(d))
        self.round_button(p, w - 36 - 37, by + bh / 2, "back", lambda: self.show_page("video"), "back")

    def layout_no_template(self, p: "Paint", box, w: float, h: float, preset: str):
        """No card template at all for this mode (no .xcf, no template.json): what to do, instead of an empty page."""
        x0, y0, x1, y1 = box
        name = PRESET_NAMES.get(preset, preset.title())
        cx, tw = (x0 + x1) / 2, min(640, x1 - x0 - 80)
        lines = [(_("No card template for {name} yet").format(name=name), 15, "semi", WHITE),
                 (_("Honkai Studio ships a starter template for each mode (Template_Generator\\templates\\Starter_…): "
                    "they draw the card with Pillow, no GIMP and no game art needed. If they are missing, get them back "
                    "from the repository, or make your own in the Template Editor mode and set Used for to "
                    "{name}.").format(name=name), 10, "", DIM),
                 (_("You can also make the video without a card."), 10, "", FAINT)]
        hs = [p.text_h(t, sz, wt, tw, 6) for t, sz, wt, _c in lines]
        y = (y0 + y1) / 2 - (sum(hs) + 14 * len(lines) + 50) / 2
        p.icon(cx, y - 30, "\ue8a5", 26, GOLD_HEX)
        for (t, sz, wt, col), th in zip(lines, hs):
            for i, line in enumerate(p.wrap(t, sz, wt, tw, 6)):          # each line centred
                p.text(cx, y + i * p.line_h(sz, wt), line, sz, wt, fill=col, anchor="n")
            y += th + 14
        bw = 210
        self._small_pill(p, (cx - bw - 6, y + 6, cx - 6, y + 40), self.fit(_("Open the Template Editor"), 9, "semi", bw - 16),
                         lambda: self.winfo_toplevel().switch("editor"), "nt-editor")
        self._small_pill(p, (cx + 6, y + 6, cx + bw + 6, y + 40), self.fit(_("Fill the Library"), 9, "semi", bw - 16),
                         lambda: self.winfo_toplevel().switch("library"), "nt-library")
        self.notices(p, w, h, self.card_error or _("No card template for {name}: Make project goes on without a card.").format(name=name))
        bx, by, bw2, bh = self.big_button(p, w, h, _("Make project"), self.make_project, True, "make")
        self.round_button(p, w - 36 - 37, by + bh / 2, "back", lambda: self.show_page("video"), "back")

    def relink(self):
        """Read every take again (from the cache: instant) so they link to the new card."""
        for k in list(self.recs):
            self.pending += 1
            self.jobs.put((self.gen, k))
        self.draft_key = self.draft_key   # the card stays as typed
