"""Settings › Setup (the first-run steps) and Settings › Recorder (its hotkeys, games, screen and encoder).

A mixin of studio.settings.Settings (it uses its Paint helpers, folder rows and Notices). Setup is shown instead of
the last mode on a first run (studio/firstrun.py decides); every value is pre-filled and saved as soon as it is
changed, in the keys the app already reads; Start (or ✕ to skip) marks setup done.
  1 Games     which games (user_settings.json games, the Recorder's game_process)
  2 Recorder  where clips are saved, its hotkeys (caught by pressing them), what it detected
  3 Channel   channel / intro / outro links, the server tag of titles (user_settings.json)
  4 Folders   music, renders, cards, the chosen games' folders, GIMP (studio/folders.py rows)
  5 Ready     a summary; Start opens Video Maker
"""
from __future__ import annotations

import tkinter as tk

from studio import firstrun
from studio import recorderkeys as rk
from studio.folders import FOLDERS
from studio.i18n import N_, _, ngettext
from studio.look import DIM, FAINT, GOLD, GOLD_HEX, UI, WHITE, ribbon_band
from videomaker.tgpage import PANEL_TINT

STEPS = [N_("Games"), N_("Recorder"), N_("Channel"), N_("Folders"), N_("Ready")]     # shown with _()
FIELD_BG = "#231d4e"
RECORDER_MUTEX = "ReplayRecorder_single_instance"      # Recorder\app.py: one Recorder at a time


def recorder_running() -> bool:
    try:
        from studio.rounds import mutex_exists
        return mutex_exists(RECORDER_MUTEX)
    except Exception:
        return False


class SetupPage:
    def init_setup(self):
        self.setup_step = 0
        self.capturing = ""                    # the hotkey being caught ("" = none)
        self.entries: dict = {}
        self.cv.bind("<KeyPress>", self.on_key)

    # ------------------------------------------------------------ shared drawing
    def header(self, p, parts: list[str]):
        x0 = 128
        title = self.fit(_("Settings"), 30, "semi", 600)
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        band_w, band_h, by = 600, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, self.fit("    ✦    ".join(parts), 11, "semi", band_w - 40),
               11, "semi", anchor="center")

    def label(self, p, x, y, text, width):
        p.text(x, y, self.fit(text, 10, "semi", width), 10, "semi", fill=GOLD_HEX)

    def entry(self, key, box, value, apply, live=False):
        """A text field placed on the page (kept between repaints); apply(text) on Return / leaving it.
        live: the page is drawn again as it is typed in (a preview reading the field follows it)."""
        got = self.entries.get(key)
        if got is None:
            fr = tk.Frame(self.cv, bg=FIELD_BG, highlightthickness=1, highlightbackground="#4b4385",
                          highlightcolor=GOLD_HEX)
            e = tk.Entry(fr, bg=FIELD_BG, fg=WHITE, insertbackground=WHITE, relief="flat", bd=0, font=(UI, 10),
                         highlightthickness=0, selectbackground="#5a4ea0", selectforeground=WHITE)
            e.pack(fill="both", expand=True, padx=round(8 * self.k))
            e.frame, e._shown = fr, None
            e.bind("<Return>", lambda ev, k=key: (self.commit_one(k), self.cv.focus_set()))
            e.bind("<FocusOut>", lambda ev, k=key: self.commit_one(k))
            e.bind("<Escape>", lambda ev: self.cv.focus_set())
            if live:
                e.bind("<KeyRelease>", lambda ev: self.redraw_later(), add="+")
            got = self.entries[key] = [e, apply]
        e = got[0]
        got[1] = apply
        try:
            focused = self.focus_get() is e
        except (tk.TclError, KeyError):
            focused = False
        if not focused and e._shown != value:
            e.delete(0, "end")
            e.insert(0, value)
            e._shown = value
        self.widgets.append((e.frame, box))

    def commit_one(self, key):
        got = self.entries.get(key)
        if not got:
            return
        e, apply = got
        text = e.get()
        if text == e._shown:
            return
        e._shown = text
        msg = apply(text)
        if msg:
            self.message = msg
        self.redraw_later()

    def commit_entries(self):
        for key in list(self.entries):
            self.commit_one(key)

    # ------------------------------------------------------------ hotkeys
    def start_capture(self, action: str):
        self.capturing = "" if self.capturing == action else action
        self.message = (_("Press the new keys (for example Alt+F7 or Ctrl+Num 1). Esc: keep the old ones.")
                        if self.capturing else "")
        self.cv.focus_set()
        self.redraw_later()

    def on_key(self, e):
        if not self.capturing:
            return None
        if e.keysym == "Escape":
            self.capturing, self.message = "", _("Hotkey not changed.")
            self.redraw_later()
            return "break"
        combo, why = rk.combo_of(e.keycode, rk.held_mods())
        if not combo:
            if why:
                self.message = why
                self.redraw_later()
            return "break"
        action, self.capturing = self.capturing, ""
        self.message = rk.set_hotkey(action, combo)          # (a warning shows next to the keys)
        self.redraw_later()
        return "break"

    def hotkey_rows(self, p, X, X1, y) -> float:
        """One row per Recorder hotkey: what it does, the keys (click Change, press them), warnings."""
        keys = rk.hotkeys()
        LW = min(300, (X1 - X) * 0.3)
        KW, BW = 190, 96
        for action, name in rk.ACTIONS:
            combo = keys.get(action, "")
            p.text(X, y + 17, self.fit(_(name), 10, "semi", LW - 12), 10, "semi", anchor="w")
            box = (X + LW, y, X + LW + KW, y + 34)
            on = self.capturing == action
            p.glass(box, 10, tint=(60, 50, 10, 150) if on else (10, 8, 30, 110))
            if on:
                p.outline(box, 10, GOLD + (255,), 2)
            shown = _("Press the keys…") if on else rk.label(combo)
            p.text((box[0] + box[2]) / 2, y + 17, self.fit(shown, 11, "semi", KW - 20), 11, "semi",
                   fill=GOLD_HEX if on else WHITE, anchor="center")
            b = (box[2] + 10, y + 1, box[2] + 10 + BW, y + 33)
            self.pill_button(p, b, _("Cancel") if on else _("Change…"), lambda a=action: self.start_capture(a),
                             f"hk:{action}", size=9)
            bad = rk.problems(action, combo, keys)
            tx = b[2] + 14
            if bad and X1 - tx > 80:
                p.text(tx, y + 17, "\n".join(p.wrap("⚠ " + " ".join(bad), 8, "", X1 - tx, 2)), 8, fill=GOLD_HEX,
                       anchor="w")
            y += 44
        return y

    def detected_rows(self, p, X, X1, y) -> float:
        for line in rk.detected_lines():
            lines = p.wrap(line, 9, "", X1 - X, 2)
            p.text(X, y, "\n".join(lines), 9, fill=DIM)
            y += len(lines) * p.line_h(9) + 4
        return y

    def game_cards(self, p, X, X1, y, h=96) -> float:
        games = firstrun.all_games()
        chosen = firstrun.chosen_games()
        gap = 16
        cw = min(340, (X1 - X - gap * (len(games) - 1)) / max(1, len(games)))
        for i, (g, title, exe) in enumerate(games):
            b = (X + i * (cw + gap), y, X + i * (cw + gap) + cw, y + h)
            on = g in chosen
            p.glass(b, 14, tint=(40, 34, 90, 150) if on else (10, 8, 30, 90))
            if on:
                p.outline(b, 14, GOLD + (255,), 2)
            cx, cy = b[0] + 30, b[1] + h / 2
            p.circle(cx, cy, 26, GOLD + (255,) if on else (255, 255, 255, 40))
            if on:
                p.icon(cx, cy, "check", 10, "#1c1838")
            tw = cw - 66
            p.text(b[0] + 54, b[1] + 16, self.fit(title, 12, "semi", tw), 12, "semi")
            what = _("The Recorder follows {exe}; its cards, pictures and calendar.").format(exe=exe) if exe else \
                _("Cards and pictures.")
            p.text(b[0] + 54, b[1] + 42, what, 8, fill=DIM if on else FAINT, width=tw, lines=2)
            self.hits.append((b, lambda g=g: self.toggle_game(g), f"game:{g}"))
        return y + h

    def toggle_game(self, g: str):
        games = firstrun.chosen_games()
        games = [x for x in games if x != g] if g in games else games + [g]
        if not games:
            self.message = _("Keep at least one game.")
        else:
            order = [x for x, _, _ in firstrun.all_games()]
            self.message = firstrun.set_games(sorted(games, key=order.index))
        self.redraw_later()

    # ------------------------------------------------------------ Settings › Recorder
    def layout_recorder(self, p, w, h):
        keys = rk.hotkeys()
        bad = sum(bool(rk.problems(a, keys.get(a, ""), keys)) for a, _name in rk.ACTIONS)
        running = recorder_running()
        self.header(p, [_("Recorder"), _("running") if running else _("not running"),
                        ngettext("{n} hotkey warning", "{n} hotkey warnings", bad).format(n=bad) if bad
                        else _("hotkeys fine")])
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, X1, y = px0 + 28, px1 - 28, py0 + 22
        self.label(p, X, y, _("HOTKEYS (WORK IN ANY GAME)"), X1 - X - 220)
        if not running:
            start = _("Start the Recorder")
            bw = min(260, max(190, p.tw(start, 9, "semi") + 40))
            b = (X1 - bw, y - 8, X1, y + 26)
            self.pill_button(p, b, start, lambda: self.shell.run_tool("recorder"), "rec:start", size=9)
        y = self.hotkey_rows(p, X, X1, y + 34) + 2
        p.text(X, y, _("Click Change…, then press the keys. The NVIDIA overlay uses Alt+F9 / Alt+F10 / Alt+Shift+F10 "
                       "too: turn its shortcuts off there, or choose others here."), 8, fill=FAINT, width=X1 - X, lines=2)
        y += 2 * p.line_h(8) + 18
        self.label(p, X, y, _("SCREEN AND GRAPHICS CARD (DETECTED)"), X1 - X)
        y = self.detected_rows(p, X, X1, y + 28) + 18
        if y + 30 + 84 < py1 - 12:
            self.label(p, X, y, _("GAMES IT FOLLOWS"), X1 - X)
            self.game_cards(p, X, X1, y + 30, 84)
        self.notices(p, w, h, self.message or _("The Recorder's hotkeys, saved in Recorder\\config.json. Other "
                                                "Recorder settings: its tray menu › Settings."))

    # ------------------------------------------------------------ Settings › Setup
    def go_step(self, i: int):
        self.commit_entries()
        self.capturing = ""
        i = max(0, min(len(STEPS) - 1, i))
        if i != self.setup_step:
            self.slide(1 if i > self.setup_step else -1)
        self.setup_step = i
        self.message = ""
        self.redraw_later()

    def setup_start(self):
        self.commit_entries()
        self.message = firstrun.finish()
        self.setup_step = 0
        self.shell.switch("video")

    def setup_skip(self):
        self.commit_entries()
        firstrun.mark_done()
        self.setup_step = 0
        self.message = _("Setup skipped: Settings › Setup opens it again any time.")
        self.shell.switch("video")

    def layout_setup(self, p, w, h):
        step = self.setup_step
        self.header(p, [_("Setup"), _("step {n} of {total}").format(n=step + 1, total=len(STEPS)), _(STEPS[step])])
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, X1, Y = px0 + 28, px1 - 28, py0 + 20
        # the steps, clickable
        x = X
        for i, name in enumerate(STEPS):
            t = f"{i + 1}  {_(name)}"
            bw = p.tw(t, 9, "semi") + 28
            b = (x, Y, x + bw, Y + 28)
            if i == step:
                p.pill(b, (255, 255, 255, 235))
            elif self.hover_key != f"step:{i}":
                p.pill(b, (255, 255, 255, 22))
            p.text(x + bw / 2, Y + 14, t, 9, "semi", fill="#1c1838" if i == step else GOLD_HEX if i < step else DIM,
                   anchor="center")
            if i != step:
                self.hits.append((b, lambda i=i: self.go_step(i), f"step:{i}"))
            x += bw + 8
        y = Y + 52
        [self.setup_games, self.setup_recorder, self.setup_channel, self.setup_folders, self.setup_ready][step](
            p, X, X1, y, py1 - 16)
        # Back / Next (yellow) / skip
        last = step == len(STEPS) - 1
        bx, by, bw, bh = self.big_button(p, w, h, _("Start") if last else
                                         _("Next: {step}").format(step=_(STEPS[step + 1])),
                                         self.setup_start if last else lambda: self.go_step(step + 1),
                                         key="setup:next")
        if step:
            self.round_button(p, bx - 18 - 37, by + bh / 2, "\ue76b", lambda: self.go_step(step - 1), "setup:back")
        self.round_button(p, w - 36 - 37, by + bh / 2, "\ue711", self.setup_skip, "setup:skip")
        self.notices(p, w, h, self.message or _("Everything is filled in already: change what isn't right. Each "
                                                "change is saved at once. ✕ skips; Settings › Setup comes back here."),
                     box=(120, h - 122, max(420, bx - 18 - 74 - 18), h - 24))

    def setup_games(self, p, X, X1, y, bottom):
        intro = _("Five short steps and you are ready: the games you play, where the Recorder saves your clips and "
                  "its hotkeys, your channel's links, and the folders. All of it is pre-filled; nothing has to be "
                  "typed into a settings file.")
        # a short window (150 % on a 1080p screen): smaller fonts, and the gaps, the pill and the cards shrink by f
        gaps = 6 + 14 + 54 + 30 + 96 + 14
        ts, isz, f = 18, 10, 1.0
        if p.line_h(18) + p.text_h(intro, 10, "", X1 - X, 3) + p.line_h(8) + gaps > bottom - y:
            ts, isz = 16, 9
            f = max(0.75, min(1.0, (bottom - y - p.line_h(16) - p.text_h(intro, 9, "", X1 - X, 3) - p.line_h(8))
                              / gaps))
        p.text(X, y, self.fit(_("Welcome to Honkai Studio"), ts, "semi", X1 - X), ts, "semi")
        y += p.line_h(ts, "semi") + 6 * f
        lines = p.wrap(intro, isz, "", X1 - X, 3)
        p.text(X, y, "\n".join(lines), isz, fill=DIM)
        y += len(lines) * p.line_h(isz) + 14 * f
        # a new version unzipped next to the old one: its things come over with Settings › Update › Import
        label = _("Updating? Import from a previous version…")
        bw = min(X1 - X, max(260, p.tw(label, 9, "semi") + 50))
        ph = 32 * f
        self.pill_button(p, (X, y, X + bw, y + ph), label, lambda: self.show_page("update"), "setup:import", size=9)
        if X1 - X - bw > 120:
            p.text(X + bw + 14, y + ph / 2, _("Your settings, cards and pictures from the old folder, nothing to "
                                              "retype."), 8, fill=FAINT, width=X1 - X - bw - 14, lines=2, anchor="w")
        y += (32 + 22) * f
        self.label(p, X, y, _("WHICH GAMES DO YOU PLAY?"), X1 - X)
        y = self.game_cards(p, X, X1, y + 30 * f, 96 * f)
        p.text(X, y + 14 * f, _("Click a game to leave it out (or back in)."), 8, fill=FAINT, width=X1 - X, lines=1)
        y += 14 * f + p.line_h(8) + 22
        if y + 30 + 70 < bottom:                 # the interface language (Settings › Language has it too)
            self.label(p, X, y, _("LANGUAGE OF THE APP"), X1 - X)
            self.language_cards(p, X, X1, y + 30, 70)

    def setup_recorder(self, p, X, X1, y, bottom):
        self.label(p, X, y, _("WHERE THE RECORDER SAVES YOUR CLIPS"), X1 - X)
        f = next(f for f in FOLDERS if f.key == "recs")
        self.folder_row(p, f, X, X1, y + 28, min(300, (X1 - X) * 0.3), 0)
        y += 28 + 52
        self.label(p, X, y, _("HOTKEYS (CLICK CHANGE…, THEN PRESS THE KEYS)"), X1 - X)
        y = self.hotkey_rows(p, X, X1, y + 28) + 8
        if y + 50 < bottom:
            self.label(p, X, y, _("SCREEN AND GRAPHICS CARD (DETECTED)"), X1 - X)
            self.detected_rows(p, X, X1, y + 28)

    def setup_channel(self, p, X, X1, y, bottom):
        p.text(X, y, _("Your YouTube links go into every description the app writes. Leave empty what you don't use."),
               10, fill=DIM, width=X1 - X, lines=2)
        y += 2 * p.line_h(10) + 16
        LW = min(300, (X1 - X) * 0.3)
        # rows 84 apart, closer in a short window (the last one needs 56: its example under the field)
        n = len(firstrun.LINKS)
        rp = max(60, min(84, (bottom - y - 56) / max(1, n - 1)))
        for key, name, what, hint in firstrun.LINKS:
            p.text(X, y + 2, self.fit(_(name), 11, "semi", LW - 16), 11, "semi")
            p.text(X, y + 26, _(what), 8, fill=DIM, width=LW - 16, lines=2)
            box = (X + LW, y, X1, y + 36)
            self.entry(f"link:{key}", box, firstrun.link(key), lambda t, k=key: firstrun.set_link(k, t))
            p.text(X + LW + 4, y + 42, self.fit(_("e.g. {example}").format(example=hint), 8, "", X1 - X - LW - 8), 8,
                   fill=FAINT)
            y += rp
        if y + 70 < bottom:                      # the server tag of titles (Settings › Presets has it too)
            p.text(X, y + 2, self.fit(_("Server tag"), 11, "semi", LW - 16), 11, "semi")
            p.text(X, y + 26, _("Starts titles whose template has {server_tag}, e.g. [EU]. Settings › Presets edits "
                                "the titles."), 8, fill=DIM, width=LW - 16, lines=3)
            self.server_chips(p, X + LW, X1, y + 3)

    def setup_folders(self, p, X, X1, y, bottom):
        games = firstrun.chosen_games()
        keys = ["music", "render", "cards"]
        rows = [f for k in keys for f in FOLDERS if f.key == k]
        from animestudio import gamelib
        for g in games:
            for kind in ("game", "cache"):
                key = gamelib.settings_key(g, kind)
                rows += [f for f in FOLDERS if f.key == key]
        rows += [f for f in FOLDERS if f.key == "gimp"]
        self.label(p, X, y, _("FOLDERS (THE REST ARE IN SETTINGS › FOLDERS)"), X1 - X)
        y += 30
        # lower rows with smaller boxes in a short window (150 % on a 1080p screen), as in Settings › Folders
        if (bottom - y) / max(1, len(rows)) < 40:
            y -= 4
        rh = max(23, min(70, (bottom - y) / max(1, len(rows))))
        what = 1 if rh >= 52 else 0
        bh = min(38, rh - 2)
        LW = min(330, (X1 - X) * 0.32)
        for i, f in enumerate(rows):
            if i:
                p.rect((X, y - (8 if rh >= 40 else 1.5), X1, y - (7 if rh >= 40 else 0.5)), (255, 255, 255, 22))
            self.folder_row(p, f, X, X1, y, LW, what, bh)
            y += rh

    def setup_ready(self, p, X, X1, y, bottom):
        p.text(X, y, self.fit(_("You're ready"), 18, "semi", X1 - X), 18, "semi")
        y += p.line_h(18, "semi") + 10
        titles = {g: t for g, t, _exe in firstrun.all_games()}
        keys = rk.hotkeys()
        rec = next(f for f in FOLDERS if f.key == "recs").get(self.shell)
        music = next(f for f in FOLDERS if f.key == "music").get(self.shell) or _("none yet")
        render = next(f for f in FOLDERS if f.key == "render").get(self.shell)
        links = [_(n) for k, n, *_rest in firstrun.LINKS if firstrun.link(k)]
        rows = [(_("Games"), ", ".join(titles.get(g, g) for g in firstrun.chosen_games())),
                (_("Clips"), rec),
                (_("Hotkeys"), "  ·  ".join(f"{rk.label(keys.get(a, ''))} {_(rk.SHORT[a])}" for a, _n in rk.ACTIONS)),
                (_("Links"), ", ".join(links) if links else _("none (add them any time here)")),
                (_("Music"), music),
                (_("Videos"), render)]
        LW = min(160, max(110, max(p.tw(name, 10, "semi") for name, _v in rows) + 16))
        for name, value in rows:
            p.icon(X + 10, y + 11, "check", 10, GOLD_HEX)
            p.text(X + 30, y + 2, self.fit(name, 10, "semi", LW - 8), 10, "semi")
            p.text(X + 30 + LW, y + 2, self.fit(value, 10, "", X1 - X - 30 - LW), 10, fill=DIM)
            y += 34
        y += 10
        nxt = _("Next: start the Recorder (mode switcher › Recorder), play, and press {keys} to keep the last "
                "moments. Then Video Maker turns your clips into a video. Start opens it.").format(
            keys=rk.label(keys.get('save_replay', '')))
        if y + 40 < bottom:
            p.text(X, y, nxt, 10, fill=WHITE, width=X1 - X, lines=3)
