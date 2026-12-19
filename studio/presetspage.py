"""Settings › Presets: each preset's YouTube title, Short title, second line, tags and timecode lines, edited in the app,
with a live preview; and the server tag ({server_tag}) of the titles.

A mixin of studio.settings.Settings (its Paint helpers, entry fields from studio.setuppage, Notices).
rules.json keeps the shipped defaults; what is typed here is saved in user_settings.json (local, never committed):
  "preset_texts": {"<PRESET>": {"description": {"title": "…", "tags": "…"}, "short": {"title": "…"}}}
  "server": "EU"
and laid over rules.json wherever a preset is read (videomaker.rules.PresetBook), so a git pull never conflicts
with the user's own texts. A text typed back to the default (or emptied) is not kept: rules.json's is used again.
Both files are watched (studio.watch): an edit in an editor shows here within a second.
"""
from __future__ import annotations

from pathlib import Path

from studio.i18n import N_, _, ngettext
from studio.look import DIM, FAINT, GOLD, GOLD_HEX, WHITE
from videomaker.tgpage import PANEL_TINT

# what each block's texts are called here, in the order they are shown (English, N_: shown with _())
LABELS = {("description", "title"): N_("Video title"), ("short", "title"): N_("Short title"),
          ("description", "subtitle"): N_("Second line"), ("description", "tags"): N_("Tags")}
CHAPTERS = (("intro", N_("Intro")), ("content", N_("Content")), ("characters", N_("Characters")),
            ("outro", N_("Outro")))
TITLE_MAX, TAGS_MAX = 100, 500          # YouTube's limits


def _settings() -> dict:
    from videomaker.rules import user_settings
    return user_settings()


def _save_settings():
    from videomaker.musicpicker import UserConfig
    UserConfig().save()


class PresetsPage:
    # ------------------------------------------------------------ data
    def presets_book(self):
        """rules.json, read again when it changes (watched)."""
        if getattr(self, "_pbook", None) is None:
            from studio.watch import watch
            from videomaker.engine import PresetBook, default_rules_path
            from videomaker.musicpicker import CONFIG_PATH
            self._pbook = PresetBook(default_rules_path())

            def reread():
                try:
                    self._pbook = PresetBook(default_rules_path())
                    self.pp_error = ""
                except Exception as e:
                    self.pp_error = _("⚠ rules.json can't be read ({error}); the last good presets stay in use.").format(
                        error=e)
                if self.page == "presets":
                    self.redraw_later()

            def settings_changed():
                from videomaker.musicpicker import UserConfig
                UserConfig().reload()
                if self.page in ("presets", "setup"):
                    self.redraw_later()
            watch(self, default_rules_path(), reread)
            watch(self, CONFIG_PATH, settings_changed)
            self.pp_error = ""
        return self._pbook

    def pp_preset(self) -> str:
        names = self.presets_book().names
        cur = getattr(self, "pp_sel", "")
        return cur if cur in names else names[0]

    def pp_fields(self, preset: str) -> list[tuple]:
        """[(block, key, mode, label)] the preset can edit: mode = a card mode of a per-mode title ("*" = the others),
        None for a plain text."""
        pr = self.presets_book().presets[preset]
        out = []
        for blk, key in LABELS:
            base = (pr.get(blk) or {}) if isinstance(pr.get(blk), dict) else {}
            if blk == "short" and not pr.get("short"):
                continue
            v = base.get(key, "")
            if isinstance(v, dict):
                for mode in v:
                    out.append((blk, key, mode, f"{_(LABELS[blk, key])} · {_('other modes') if mode == '*' else mode}"))
            else:
                out.append((blk, key, None, _(LABELS[blk, key])))
        return out

    @staticmethod
    def _pick(v, mode):
        if mode is None:
            return v if isinstance(v, str) else ""
        return v.get(mode, "") if isinstance(v, dict) else ""

    def pp_default(self, preset, blk, key, mode) -> str:
        return self._pick((self.presets_book().presets[preset].get(blk) or {}).get(key, ""), mode)

    def pp_own(self, preset, blk, key, mode) -> str:
        """The user's text for it ("" = none: the default is used)."""
        from videomaker.rules import text_overrides
        return self._pick(text_overrides(preset).get(blk, {}).get(key, ""), mode)

    def pp_set(self, preset, blk, key, mode, text) -> str:
        """Keep the user's text (or forget it when it is the default again / empty). Returns the notice."""
        text = " ".join(str(text).split()) if key != "tags" else ", ".join(
            t.strip() for t in str(text).split(",") if t.strip())
        data = _settings()
        allp = data.setdefault("preset_texts", {})
        b = allp.setdefault(preset, {}).setdefault(blk, {})
        default = self.pp_default(preset, blk, key, mode)
        keep = text and text != default
        if mode is None:
            if keep:
                b[key] = text
            else:
                b.pop(key, None)
        else:
            modes = b.get(key) if isinstance(b.get(key), dict) else {}
            if keep:
                modes[mode] = text
            else:
                modes.pop(mode, None)
            if modes:
                b[key] = modes
            else:
                b.pop(key, None)
        for k in [k for k, v in allp[preset].items() if not v]:   # nothing left: no empty blocks kept
            del allp[preset][k]
        if not allp[preset]:
            del allp[preset]
        if not allp:
            data.pop("preset_texts", None)
        _save_settings()
        what = _(LABELS.get((blk, key)) or dict(CHAPTERS).get(key, key))
        return (_("{text}: yours, saved.") if keep else _("{text}: back to the default.")).format(text=what)

    def pp_edited(self, preset) -> int:
        from videomaker.rules import text_overrides
        o = text_overrides(preset)
        return sum(len(v) if not isinstance(v, dict) else 1 for blk in o.values() for v in blk.values())

    def pp_text(self, preset, blk, key, mode) -> str:
        """What the field holds now: the text being typed (live), else the user's, else the default."""
        got = self.entries.get(f"pp:{preset}:{blk}:{key}:{mode}")
        if got is not None:
            t = got[0].get().strip()
            if t:
                return t
        return self.pp_own(preset, blk, key, mode) or self.pp_default(preset, blk, key, mode)

    # ------------------------------------------------------------ server tag (also on Setup › Channel)
    def set_server(self, code: str):
        from videomaker.rules import server_tag
        data = _settings()
        if (data.get("server") or "") == code:
            return
        if code:
            data["server"] = code
        else:
            data.pop("server", None)
        _save_settings()
        tag = server_tag(code)
        self.message = (_("Server tag {tag}: it starts titles whose template has {{server_tag}}.").format(tag=tag)
                        if tag else _("No server tag: titles start without one."))
        self.redraw_later()

    def server_chips(self, p, X, X1, y) -> float:
        """One pill per server (SERVERS of videomaker.rules), the chosen one white. Returns the bottom."""
        from videomaker.rules import SERVERS
        cur = _settings().get("server") or ""
        x = X
        for code, _name in SERVERS:
            label = code or _("No tag")
            bw = p.tw(label, 9, "semi") + 30
            if x + bw > X1:
                break
            b = (x, y, x + bw, y + 30)
            on = code == cur
            hot = self.hover_key == f"srv:{code}"
            p.pill(b, (255, 255, 255, 235) if on else (255, 255, 255, 60 if hot else 24))
            p.text(x + bw / 2, y + 15, label, 9, "semi", fill="#1c1838" if on else WHITE, anchor="center")
            if not on:
                self.hits.append((b, lambda c=code: self.set_server(c), f"srv:{code}"))
            x += bw + 8
        return y + 30

    # ------------------------------------------------------------ preview
    def pp_sample(self, preset) -> tuple[list[str], str]:
        """(sample card paths, "own" (a card of yours) or "sample"): the preset's "sample_cards" of rules.json (a card of that name in the
        card folder is used when there is one: its .card.json / .txt give ranks, teams…)."""
        cfg = self.presets_book().presets[preset].get("description") or {}
        names = cfg.get("sample_cards") or [preset.title()]
        names = [names] if isinstance(names, str) else list(names)
        folder = Path(_settings().get("card_folder") or ".")
        out = []
        for n in names:
            real = next((folder / f"{n}{ext}" for ext in (".png", ".jpg") if (folder / f"{n}{ext}").is_file()), None)
            out.append(str(real or Path("sample") / f"{n}.png"))
        return out, "own" if any(not o.startswith("sample") for o in out) else "sample"

    def pp_preview(self, preset) -> dict:
        """The texts as the videos would get them, with the fields' current texts (typed or saved)."""
        from videomaker import description as D
        from videomaker import shorts
        from videomaker.rules import layered
        book = self.presets_book()
        cfg, values = book.description(preset, own=False)
        draft = {"description": {}, "short": {}}
        for blk, key, mode, _label in self.pp_fields(preset) + [("description", k, None, "") for k, _n in CHAPTERS]:
            t = self.pp_text(preset, blk, key, mode)
            if mode is None:
                draft[blk][key] = t
            else:
                draft[blk].setdefault(key, {})[mode] = t
        cfg = layered(cfg, {k: v for k, v in draft["description"].items() if v})
        scfg = layered(book.short(preset, own=False), draft["short"]) if book.short(preset, own=False) else {}
        cards, _kind = self.pp_sample(preset)
        out = {"titles": [], "shorts": [], "subtitle": "", "tags": [], "values": {}, "parts": []}
        for card in cards:
            parts = D.card_parts(card)
            blocks = D.card_blocks(card)
            chap = next((b for b in blocks if D.is_chapters(b)), "")
            team = blocks[1] if cfg.get("team_size") and len(blocks) >= 2 and not D.is_chapters(blocks[1]) \
                and "http" not in blocks[1] and not blocks[1].startswith("#") else ""
            out["titles"].append(D.title_line(cfg, values, card, team, chap))
            vals = D.all_values(cfg, values, card, parts, team, chap)
            if scfg:
                fv = D.fight_values(cfg, card, parts)
                sv = {**vals, "boss": fv.get("boss1") or "Boss", "short": fv.get("boss1") or "Boss",
                      "rank": fv.get("rank1", ""), "score": fv.get("score1") or "12345", "cycles": "0", "n": 1,
                      "pair": " ".join(parts[:2])}
                out["shorts"].append(shorts.fight_title(scfg, parts, sv))
            if not out["parts"]:
                out["parts"], out["values"] = parts, vals
                if cfg.get("subtitle"):
                    out["subtitle"] = D.tidy_title(D.fill(cfg["subtitle"], parts, values))
                tags = D.fill(cfg.get("tags", ""), parts, vals)
                out["tags"] = [t for t in D.split_tags(tags) if not D.TOKEN.search(t)]
        return out

    # ------------------------------------------------------------ the page
    def layout_presets(self, p, w, h):
        book = self.presets_book()
        preset = self.pp_preset()
        from videomaker.pages.common import PRESET_NAMES
        from videomaker.rules import server_tag
        edited = sum(self.pp_edited(n) for n in book.names)
        n = len(book.names)
        self.header(p, [_("Presets"), ngettext("{n} preset", "{n} presets", n).format(n=n),
                        ngettext("{n} text yours", "{n} texts yours", edited).format(n=edited) if edited
                        else _("all default"), _("server tag {tag}").format(tag=server_tag() or _("none"))])
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, X1, y = px0 + 28, px1 - 28, py0 + 22
        # left: the server tag, the presets, the fields; right: the preview and the placeholders
        RW = max(320, min(560, (X1 - X) * 0.4))
        XL = X1 - RW - 28
        self.label(p, X, y, _("SERVER TAG IN TITLES  ({server_tag})"), XL - X)
        y = self.server_chips(p, X, XL, y + 26) + 22
        self.label(p, X, y, _("PRESET"), XL - X)
        y += 26
        x = X
        for n in book.names:
            label = PRESET_NAMES.get(n, n.title()) + ("  ✎" if self.pp_edited(n) else "")
            bw = p.tw(label, 10, "semi") + 32
            if x + bw > XL:
                break
            b = (x, y, x + bw, y + 32)
            on = n == preset
            p.pill(b, (255, 255, 255, 235) if on else (255, 255, 255, 60 if self.hover_key == f"pp:{n}" else 24))
            p.text(x + bw / 2, y + 16, label, 10, "semi", fill="#1c1838" if on else WHITE, anchor="center")
            if not on:
                self.hits.append((b, lambda n=n: self.pp_choose(n), f"pp:{n}"))
            x += bw + 8
        y += 50
        LW = min(240, (XL - X) * 0.3)
        DW = 92
        for blk, key, mode, label in self.pp_fields(preset):
            if y + 36 > py1 - 12:
                break
            self.pp_row(p, preset, blk, key, mode, label, X, XL, y, LW, DW)
            y += 46
        chapters = [(k, _(n)) for k, n in CHAPTERS if (book.presets[preset].get("description") or {}).get(k)]
        if chapters and y + 56 < py1 - 12:
            p.text(X, y + 22, self.fit(_("Timecode lines"), 11, "semi", LW - 16), 11, "semi")
            cw = (XL - (DW + 10) - X - LW - 8 * (len(chapters) - 1)) / len(chapters)
            for i, (k, n) in enumerate(chapters):
                cx = X + LW + i * (cw + 8)
                own = self.pp_own(preset, "description", k, None)
                p.text(cx + 2, y, self.fit(n + ("  ✎ " + _("yours") if own else ""), 8, "semi", cw - 4), 8, "semi",
                       fill=GOLD_HEX if own else FAINT)
                self.entry(f"pp:{preset}:description:{k}:None", (cx, y + 16, cx + cw, y + 48),
                           own or self.pp_default(preset, "description", k, None),
                           lambda t, k=k: self.pp_set(preset, "description", k, None, t), live=True)
            y += 58
        if y + 20 < py1 - 12:
            p.text(X, y + 2, _("Empty, or typed back to the default = rules.json's text again. Return or a click "
                               "elsewhere saves; the preview follows as you type."), 8, fill=FAINT, width=XL - X, lines=2)
        self.pp_side(p, preset, XL + 28, X1, py0 + 22, py1 - 16)
        self.notices(p, w, h, self.message or getattr(self, "pp_error", "") or
                     _("Your titles, tags and description lines per preset, saved in user_settings.json (yours, not "
                       "shared): rules.json keeps the defaults."))

    def pp_choose(self, n):
        self.commit_entries()
        self.pp_sel = n
        self.message = ""
        self.redraw_later()

    def pp_row(self, p, preset, blk, key, mode, label, X, XL, y, LW, DW):
        own = self.pp_own(preset, blk, key, mode)
        p.text(X, y + 3, self.fit(label, 11, "semi", LW - 16), 11, "semi")
        p.text(X, y + 23, self.fit("✎ " + _("yours") if own else _("default"), 8, "semi" if own else "", LW - 16), 8,
               "semi" if own else "", fill=GOLD_HEX if own else FAINT)
        box = (X + LW, y, XL - (DW + 10), y + 36)
        self.entry(f"pp:{preset}:{blk}:{key}:{mode}", box, own or self.pp_default(preset, blk, key, mode),
                   lambda t: self.pp_set(preset, blk, key, mode, t), live=True)
        if own:
            self.pill_button(p, (XL - DW, y + 2, XL, y + 34), _("Default"),
                             lambda: self.pp_reset(preset, blk, key, mode), f"ppd:{blk}:{key}:{mode}", size=9)

    def pp_reset(self, preset, blk, key, mode):
        got = self.entries.get(f"pp:{preset}:{blk}:{key}:{mode}")
        self.message = self.pp_set(preset, blk, key, mode, "")
        if got is not None:                      # the field shows the default at once (its focus-out saves nothing)
            e, default = got[0], self.pp_default(preset, blk, key, mode)
            e.delete(0, "end")
            e.insert(0, default)
            e._shown = default
        self.redraw_later()

    def pp_side(self, p, preset, X, X1, y, bottom):
        try:
            pv = self.pp_preview(preset)
        except Exception as e:
            p.text(X, y, _("⚠ No preview: {error}").format(error=e), 9, fill=GOLD_HEX, width=X1 - X, lines=3)
            return
        W = X1 - X
        _cards, what = self.pp_sample(preset)
        self.label(p, X, y, _("PREVIEW"), W)
        with_ = _("With your card and this week's values") if what == "own" else \
            _("With a sample card name and this week's values")
        p.text(X, y + 22, self.fit(with_, 8, "", W), 8, fill=FAINT)
        y += 44

        def block(head, lines, size=10, room=3, fill=WHITE, count=None):
            nonlocal y
            if y + 20 > bottom:
                return
            p.text(X, y, self.fit(head, 8, "semi", W - 80), 8, "semi", fill=DIM)
            if count:
                p.text(X1, y, count[0], 8, "semi", fill=GOLD_HEX if count[1] else FAINT, anchor="ne")
            y += 18
            for line in lines:
                n = max(1, min(room, int((bottom - y) // p.line_h(size, "semi"))))
                if y + p.line_h(size, "semi") > bottom:
                    return
                got = p.wrap(line or "—", size, "semi", W, n)
                p.text(X, y, "\n".join(got), size, "semi", fill=fill)
                y += len(got) * p.line_h(size, "semi") + 4
            y += 10
        longest = max((len(t) for t in pv["titles"]), default=0)
        block(_("Video title (one per card mode)") if len(pv["titles"]) > 1 else _("Video title"), pv["titles"],
              count=(f"{longest}/{TITLE_MAX}", longest > TITLE_MAX))
        if pv["shorts"]:
            block(_("Short title"), pv["shorts"], 9)
        if pv["subtitle"]:
            block(_("Second line"), [pv["subtitle"]], 9)
        from videomaker.description import yt_len
        n = yt_len(pv["tags"])
        block(_("Tags (the video's characters and bosses are added when it is made)"), [", ".join(pv["tags"])], 8,
              room=4, fill=DIM, count=(f"{n}/{TAGS_MAX}", n > TAGS_MAX))
        if y + 40 > bottom:
            return
        self.label(p, X, y, _("PLACEHOLDERS"), W)
        y += 24
        parts = "  ".join(f"{{{i}}} {v}" for i, v in enumerate(pv["parts"], 1))
        vals = "  ".join(f"{{{k}}} {v}" for k, v in sorted(pv["values"].items()) if str(v).strip())
        empty = " ".join(f"{{{k}}}" for k, v in sorted(pv["values"].items()) if not str(v).strip())
        for text, size, fill in ((_("Card name parts:") + f" {parts}", 8, WHITE),
                                 (_("{examples}: the same part in other letters").format(examples="{2:cap} {2:upper} {2:lower} {2:title}"), 8,
                                  DIM),
                                 (_("Values:") + f" {vals}", 8, WHITE),
                                 (_("Empty here:") + f" {empty}" if empty else "", 8, FAINT),
                                 (_("Short titles also:") + " {boss} {score} {rank} {short} {cycles} {n} {pair}"
                                  if pv["shorts"] else "", 8, DIM),
                                 (_("A part whose placeholder is empty is left out (no double space, no empty | "
                                    "part)."), 8, FAINT)):
            if not text:
                continue
            room = int((bottom - y) // p.line_h(size))
            if room < 1:
                return
            got = p.wrap(text, size, "", W, min(room, 4))
            p.text(X, y, "\n".join(got), size, fill=fill)
            y += len(got) * p.line_h(size) + 6
