"""This week mode: per game, each recurring content (calendar.json at the root), the time left until its round
ends or resets, and whether a video of the current round is already finished (videomaker/history.py).

Left bar: the games. Panel: the patch on (videomaker/gamedata.py: games/<GAME>/gamedata.json patch dates) with the
version / week / round / King it suggests next to the stored ones (Use suggestions: one click, never by itself), then
one row per content. calendar.json is edited in the app (Edit calendar: the JSON
settings sheet, studio/sheet.py) and watched (studio/watch.py), like history.json: no reload button. The
countdown is repainted once a minute.

calendar.json, per game: {"label", "utc_offset", "contents": [{"id", "label", "preset", "every": "week" | "days",
"ends": ["Wed 22:00", ...]  (week) | "start": "2026-12-01", "days": 42, "at": "04:00", "open": 14  (days),
"check": true (a guessed time), "note", "remind": ["Tue 04:30", ...] (optional: remind on each of these days)}]}. Times are server times (utc_offset hours from UTC).
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import tkinter as tk
from pathlib import Path

from PIL import Image

from studio.canvaspage import CanvasPage
from studio.look import (SIDE_W, SIDEBAR, DIM, FAINT, GOLD, GOLD_HEX, WHITE, YELLOW_HEX, Paint, backdrop,
                          ribbon_band)
from studio.i18n import _, ngettext, weekday_short
from studio.switcher import draw_switch, mode_name
from studio.watch import watch, touch_seen
from studio import appearance as ap
from studio import sheet as sh
from videomaker import history
from videomaker import gamedata as gd
from videomaker.launcher import Recordings
from videomaker.tgpage import PANEL_TINT

from studio.rounds import (FILE, RULES, WEEKDAYS, load, save, parse_hm, parse_end, round_of, run_time, posted, left, local, presets, day_text)  # noqa: F401

YELLOW = (255, 225, 74)


def _srv(game: str, t: dt.datetime) -> dt.datetime:
    """A naive server time of a game (gamedata.py) -> an aware time."""
    return t.replace(tzinfo=dt.timezone(dt.timedelta(hours=gd.utc_offset(game))))


# ------------------------------------------------------------ the page
class WeekPage(CanvasPage, tk.Frame):
    notices = Recordings.notices
    fit = Recordings.fit

    def __init__(self, master):
        super().__init__(master, bg="#120e30")
        self.shell = master
        self.k = max(1.0, self.winfo_fpixels("1i") / 96)
        self.hits: list = []
        self.hover_key = None
        self.message = ""
        self._base = None
        self._job = None
        self._tick = None
        self.game = ""
        self.scroll = 0
        self.sheet = None
        self.cal, self.error = self.read()
        self.keys = [("<Escape>", lambda e: self.close_sheet())]
        self.cv = tk.Canvas(self, highlightthickness=0, bd=0, bg="#120e30")
        self.cv.pack(fill="both", expand=True)
        self.cv.bind("<Configure>", lambda e: self.redraw_later())
        self.cv.bind("<Button-1>", self.on_click)
        self.cv.bind("<Motion>", self.on_motion)
        self.cv.bind("<MouseWheel>", self.on_wheel)
        self.init_canvas_page()
        watch(self, FILE, self.reload)
        watch(self, history.FILE, self.redraw_later)
        from videomaker.cardstep import generator
        self.yd = generator().yd                       # descriptions.json "Values": the stored version / week…
        watch(self, Path(self.yd.JSON_FILE), self.redraw_later)
        for g in gd.games():
            watch(self, gd.file(g), self.redraw_later)
        self.tick()

    def save(self):
        pass

    def can_close(self) -> bool:
        return True

    # ------------------------------------------------------------ data
    def read(self):
        try:
            return load(), ""
        except (OSError, ValueError) as e:
            return {"games": {}}, _("⚠ calendar.json can't be read ({error}); fix it and it is read again.").format(error=e)

    def reload(self):
        self.cal, self.error = self.read()
        if not self.error and self.sheet is None:
            self.message = _("calendar.json changed: read again.")
        self.redraw_later()

    def tick(self):
        """Repaint on the minute (the countdowns); not while the sheet is open (its fields are being typed in)."""
        if self.sheet is None and self.winfo_ismapped():
            self.redraw_later()
        now = dt.datetime.now()
        self._tick = self.after(max(1000, (60 - now.second) * 1000 - now.microsecond // 1000 + 200), self.tick)

    def on_show(self):
        self.redraw_later()

    # ------------------------------------------------------------ events
    def hit(self, e):
        x, y = e.x / self.k, e.y / self.k
        for (x0, y0, x1, y1), fn, key in reversed(self.hits):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return fn, key
        return None, None

    def on_click(self, e):
        fn, _key = self.hit(e)
        if fn:
            fn()

    def on_motion(self, e):
        fn, key = self.hit(e)
        cursor = "hand2" if fn and key else ""
        if self.cv.cget("cursor") != cursor:
            self.cv.configure(cursor=cursor)
        self.set_hover(key if fn else None, self.box_of(key))

    def on_wheel(self, e):
        if self.sheet is not None:
            return self.sheet.wheel(e.delta, e.x / self.k, e.y / self.k)
        self.scroll = max(0, self.scroll + (-1 if e.delta > 0 else 1))
        self.redraw_later()

    def pick(self, game: str):
        self.game, self.scroll = game, 0
        self.slide(1)
        self.redraw_later()

    # ------------------------------------------------------------ the sheet
    def open_sheet(self):
        if self.error:
            self.message = self.error
            return self.redraw_later()
        cal = copy.deepcopy(self.cal)
        games = cal.setdefault("games", {})
        groups, tables = [], []

        def weekly(r):
            return r.get("every", "week") != "days"

        def rotation(r):
            return r.get("every") == "days"
        opts = presets()
        rem = cal.setdefault("reminders", {})
        rem.setdefault("on", True)
        rem.setdefault("after_minutes", 30)
        rem.setdefault("every_minutes", 60)
        from studio import watcher
        rem["_startup"] = watcher.with_windows()          # not saved in calendar.json: the user's Run key
        groups.append(sh.Form(_("Reminders of a new round"), rem, [
            sh.Field("on", _("Remind me"), "bool", 46,
                     hint=_("a Windows notification (Recorder tray) and a question in Honkai Studio")),
            sh.Field("_startup", _("Start with Windows"), "bool", 46,
                     hint=_("remind me even when Honkai Studio is closed (a small background watcher, this PC only)")),
            sh.Field("after_minutes", _("Minutes after it starts"), "num", 60,
                     hint=_("30 = Superstring resetting at 18:00 reminds at 18:30 (or when the PC wakes up after)")),
            sh.Field("every_minutes", _("Again every (minutes)"), "num", 60,
                     hint=_("until you answer Got it"))]))
        patch_forms: dict = {}
        for key, g in games.items():
            rows = []
            for c in g.get("contents", []):
                r = copy.deepcopy(c)
                ends = r.get("ends") or []
                r["_ends"] = ", ".join([ends] if isinstance(ends, str) else ends)
                starts = r.get("starts") or []
                r["_starts"] = ", ".join([starts] if isinstance(starts, str) else starts)
                remind = r.get("remind") or []
                r["_remind"] = ", ".join([remind] if isinstance(remind, str) else remind)
                r.setdefault("every", "week")
                r.setdefault("preset", "")
                if r["preset"] not in opts:
                    opts = opts + (r["preset"],)
                rows.append(r)
            tables.append((g, rows))
            groups.append(sh.Form(_("{game}: the game").format(game=key), g, [
                sh.Field("label", _("Name"), "text", 240),
                sh.Field("utc_offset", _("Server time zone"), "num", 60,
                         hint=_("hours from UTC (Europe = 1, America = -5, Asia = 8): every time below is server "
                                "time"))]))
            pt = patch_forms.setdefault(key, self.patch_form(key))
            groups.append(sh.Form(_("{game}: the patch").format(game=key), pt, [
                sh.Field("name", _("Version on now"), "text", 80),
                sh.Field("start", _("It came out on"), "date", 150),
                sh.Field("days", _("A patch lasts (days)"), "num", 60,
                         hint=_("the next one is guessed after that (4.7 -> 4.8); saved as yours, over gamedata.json")),
                sh.Field("check", _("Check"), "bool", 46, hint=_("dates nobody confirmed yet"))]))
            groups.append(sh.Rows(_("{game}: contents").format(game=key), rows, [
                sh.Field("label", _("Content"), "text", 150), sh.Field("preset", _("Preset"), "choice", 120, opts),
                sh.Field("every", _("Every"), "choice", 76, ("week", "days")),
                sh.Field("_starts", _("Opens"), "weektimes", 150, when=weekly),
                sh.Field("_ends", _("Closes"), "weektimes", 150, when=weekly),
                sh.Field("start", _("A round started on"), "date", 150, when=rotation),
                sh.Field("days", _("Lasts (days)"), "num", 74, when=rotation),
                sh.Field("at", _("At"), "clock", 116, when=rotation),
                sh.Field("_remind", _("Remind on"), "weektimes", 130, ("empty",)),
                sh.Field("check", _("Check"), "bool", 46), sh.Field("note", _("Note"), "text", 100)],
                new={"label": _("New content"), "preset": "", "every": "week", "_ends": "Sun 22:00", "check": True},
                note=_("Every week: the weekdays + times it opens (empty = right when it closed) and closes.  "
                       "Every N days (a rotation): the date one round started, its length (6 weeks = 42) and the "
                       "time.  Remind on: days to remind on (empty = once, when it opens).  Check on = a guessed "
                       "time.")))

        def save_cal():
            try:
                rem["after_minutes"] = max(0.0, float(rem.get("after_minutes") or 0))
                rem["every_minutes"] = max(5.0, float(rem.get("every_minutes") or 60))
            except (TypeError, ValueError):
                raise ValueError(_("Reminders: minutes must be numbers")) from None
            rem["on"] = bool(rem.get("on"))
            startup = bool(rem.get("_startup"))
            for key, (g, rows) in zip(list(games), tables):
                out = []
                for r in rows:
                    c = {k: v for k, v in r.items() if not k.startswith("_")}
                    name = c.get("label") or _("a content")
                    c.setdefault("id", (c.get("preset") or name).upper().replace(" ", "_"))
                    if c.get("every") == "days":
                        c.pop("ends", None)
                        c.pop("starts", None)
                        c.setdefault("start", "")
                        if not c.get("days"):
                            raise ValueError(_("{game} · {name}: how many days is a round?").format(game=key, name=name))
                        if c.get("start"):
                            try:
                                dt.date.fromisoformat(str(c["start"]).strip())
                            except ValueError:
                                raise ValueError(_("{game} · {name}: round start “{text}” is not a date like 2026-12-01").format(
                                    game=key, name=name, text=c["start"])) from None
                        if c.get("at"):
                            try:
                                parse_hm(c["at"])
                            except ValueError:
                                raise ValueError(_("{game} · {name}: “{text}” is not a time like 04:00").format(
                                    game=key, name=name, text=c["at"])) from None
                    else:
                        ends = [e.strip() for e in str(r.get("_ends") or "").split(",") if e.strip()]
                        if not ends:
                            raise ValueError(_("{game} · {name}: when does a round end? (e.g. Sun 22:00)").format(
                                game=key, name=name))
                        for e in ends:
                            try:
                                parse_end(e)
                            except ValueError as err:
                                raise ValueError(_("{game} · {name}: {error}").format(game=key, name=name, error=err)) from None
                        c["ends"] = ends
                        starts = [e.strip() for e in str(r.get("_starts") or "").split(",") if e.strip()]
                        for e in starts:
                            try:
                                parse_end(e)
                            except ValueError as err:
                                raise ValueError(_("{game} · {name}: {error}").format(game=key, name=name, error=err)) from None
                        if starts:
                            c["starts"] = starts
                        else:
                            c.pop("starts", None)
                        for k in ("start", "days", "at", "open"):
                            c.pop(k, None)
                    remind = [e.strip() for e in str(r.get("_remind") or "").split(",") if e.strip()]
                    for e in remind:
                        try:
                            parse_end(e)
                        except ValueError as err:
                            raise ValueError(_("{game} · {name}: remind on: {error}").format(
                                game=key, name=name, error=err)) from None
                    if remind:
                        c["remind"] = remind
                    else:
                        c.pop("remind", None)
                    c["check"] = bool(c.get("check"))
                    if not c.get("preset"):
                        c.pop("preset", None)
                    out.append(c)
                g["contents"] = out
            started = ""
            if startup != watcher.with_windows() or (startup and not watcher.points_here()):
                try:                                      # (on, but another folder's: moved here)
                    started = watcher.set_with_windows(startup)
                except Exception as e:
                    raise ValueError(_("Start with Windows: {error}").format(error=f"{type(e).__name__}: {e}")) from None
            for key, pt in patch_forms.items():
                self.save_patch(key, pt)
            self.startup_note = ("  " + (_("Starts with Windows from this folder. The reminders running now come from "
                                           "another folder: they stop when you sign out of Windows.")
                                         if started == "other" else
                                         _("Starts with Windows: the reminder watcher is running.")) if startup else "")
            rem.pop("_startup", None)                     # the user's Run key, not calendar.json
            try:
                save(cal)
            finally:
                rem["_startup"] = startup
            cal["reminders"].pop("_startup", None)
            self.cal, self.error = cal, ""

        self.sheet = sh.Sheet(_("Edit calendar"), _("When each content's round ends or resets, per game. Saved in "
                                                      "calendar.json (the page follows it)."), groups, save_cal)
        self.redraw_later()

    # ------------------------------------------------------------ the patch (gamedata.json)
    def patch_form(self, game: str) -> dict:
        """The sheet's patch fields of a game: the patch on now as the data says (maybe guessed)."""
        d = gd.load(game)
        pt = gd.patch(game, data=d)
        return {"name": pt["name"] if pt else "", "start": pt["start"].date().isoformat() if pt else "",
                "days": d.get("days", 42), "check": bool(d.get("check")), "_was": pt, "_days": d.get("days", 42),
                "_check": bool(d.get("check"))}

    def save_patch(self, game: str, pt: dict):
        """What was changed in the sheet goes to your layer (user_settings.json "game_data"), never gamedata.json."""
        name, start = str(pt.get("name") or "").strip(), str(pt.get("start") or "").strip()[:10]
        was = pt.get("_was")
        if name and start:
            try:
                dt.date.fromisoformat(start)
            except ValueError:
                raise ValueError(_("{game} · patch: “{text}” is not a date like 2026-11-11").format(
                    game=game, text=start)) from None
            if not was or name != was["name"] or start != was["start"].date().isoformat():
                mine = [v for v in gd.user(game).get("versions") or [] if v.get("name") != name]
                gd.set_user(game, ("versions",), mine + [{"name": name, "start": start}])
        try:
            days = int(float(pt.get("days") or 0))
        except (TypeError, ValueError):
            raise ValueError(_("{game} · patch: how many days does a patch last?").format(game=game)) from None
        if days < 1:
            raise ValueError(_("{game} · patch: how many days does a patch last?").format(game=game))
        if days != pt.get("_days"):
            gd.set_user(game, ("days",), days)
        if bool(pt.get("check")) != pt.get("_check"):
            gd.set_user(game, ("check",), bool(pt.get("check")))

    def stored(self, game: str) -> dict:
        try:
            return dict(self.yd.load().get("Values", {}).get(game, {}))
        except Exception:
            return {}

    def offers(self, game: str, sug: dict) -> dict:
        """{key: (stored, suggested, "new" | "suggested")} for the stored values the data would change."""
        have = self.stored(game)
        out = {}
        for k in self.yd.VALUE_KEYS:
            say = gd.offer(have.get(k, ""), sug.get(k))
            if say:
                out[k] = (have.get(k, ""), sug[k], say)
        return out

    def use_suggestions(self, game: str):
        """One click: the suggested values become the stored ones (descriptions.json "Values")."""
        got = self.offers(game, gd.suggest(game))
        try:
            for k, (_old, v, _say) in got.items():
                self.yd.set_value(game, k, v)
            self.message = _("{game}: {values} saved (Template Generator values: descriptions, titles, cards).").format(
                game=game, values=", ".join(f"{k} {v}" for k, (_old, v, _say) in got.items()))
        except Exception as e:
            self.message = _("⚠ descriptions.json could not be saved: {error}").format(error=e)
        self.redraw_later()

    def layout_patch(self, p, X, Y, X1) -> float:
        """THIS PATCH: the patch on, its suggested values next to the stored ones. Returns the height used."""
        try:
            d = gd.load(self.game)
            pt = gd.patch(self.game, data=d)
            sug = gd.suggest(self.game)
        except Exception:
            return 0
        if not pt and not sug:
            return 0
        p.text(X, Y, _("THIS PATCH"), 10, "semi", fill=GOLD_HEX)
        offers = self.offers(self.game, sug)
        # right: Use suggestions (or up to date)
        bw = 0
        if offers:
            label = _("Use suggestions")
            bw = p.tw(label, 9, "semi") + 30
            b = (X1 - bw, Y + 18, X1, Y + 46)
            p.pill(b, YELLOW + (255,) if self.hover_key == "usesug" else YELLOW + (225,))
            p.text((b[0] + b[2]) / 2, (b[1] + b[3]) / 2, label, 9, "semi", fill="#1c1a12", anchor="center")
            self.hits.append((b, lambda g=self.game: self.use_suggestions(g), "usesug"))
        lw = (X1 - X) - bw - 20
        head = [_("Version {name}").format(name=pt["name"])] if pt else []
        head += [f"{k} {sug[k]}" for k in (d.get("counters") or {}) if sug.get(k)]
        hl = self.fit("  ·  ".join(head) or _("No patch dates"), 13, "semi", lw - 130)
        p.text(X, Y + 20, hl, 13, "semi")
        if pt and pt.get("check"):
            self.tag(p, X + p.tw(hl, 13, "semi") + 10, Y + 23, _("guessed") if pt["guessed"] else _("check the dates"))
        line = ""
        if pt:
            st, en = local(_srv(self.game, pt["start"])), local(_srv(self.game, pt["end"]))
            line = _("since {start}  ·  {next} expected {end}").format(
                start=st.split(" · ")[0], next=pt["next"], end=en.split(" · ")[0])
        named = [f"{k.capitalize()} {sug[k]}" for k in (d.get("values") or {}) if sug.get(k)]
        if named:
            line += ("  ·  " if line else "") + "  ·  ".join(named)
        p.text(X, Y + 46, self.fit(line, 9, "", lw), 9, fill=DIM)
        if offers:
            yours = "  ·  ".join(f"{k} {a or '—'} → {b}" for k, (a, b, _say) in offers.items())
            p.text(X1, Y + 52, self.fit(_("yours: {values}").format(values=yours), 8, "", (X1 - X) * 0.45), 8, fill=GOLD_HEX, anchor="ne")
        else:
            p.text(X1, Y + 22, self.fit(_("✓  your values match"), 9, "", (X1 - X) * 0.4), 9, fill=FAINT, anchor="ne")
        p.rect((X, Y + 70, X1, Y + 71), (255, 255, 255, 22))
        return 84

    def close_sheet(self, saved=False):
        if self.sheet is None:
            return
        if not saved and self.sheet.popup:               # Escape closes an open picker first
            return self.sheet.close_popup()
        self.sheet = None
        if saved:
            self.message = _("Calendar saved.") + getattr(self, "startup_note", "")
        self.redraw_later()

    # ------------------------------------------------------------ drawing
    def redraw_later(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(12, self.redraw)

    def base(self, W, H) -> Image.Image:
        key = (W, H, ap.wallpaper_key())
        if not self._base or self._base[0] != key:
            p = ap.wallpaper_path()
            try:
                pic = Image.open(p).convert("RGB") if p else None
            except OSError:
                pic = None
            img = backdrop((W, H), pic, wallpaper=True)
            sw = round(SIDE_W * self.k)
            img.alpha_composite(Image.new("RGBA", (sw, H), SIDEBAR), (0, 0))
            img.alpha_composite(Image.new("RGBA", (1, H), (255, 255, 255, 30)), (sw, 0))
            self._base = (key, img)
        return self._base[1].copy()

    def redraw(self):
        self._job = None
        if self.defer_paint():
            return
        W, H = max(self.cv.winfo_width(), 400), max(self.cv.winfo_height(), 300)
        self.begin_paint()
        base = self.base(W, H)
        p = Paint(base.copy(), self.k, self._base[0] if self._base else None)
        self.layout(p, W / self.k, H / self.k)
        if self.sheet is not None:
            self.sheet.draw(self, p, W / self.k, H / self.k)
        self.present(p, base)

    def tag(self, p, x, y, label) -> float:
        """A small gold-rimmed tag (e.g. "check the time"); returns its width."""
        tw = p.tw(label, 8, "semi") + 16
        p.glass((x, y, x + tw, y + 20), 10, tint=(246, 215, 122, 40))
        p.outline((x, y, x + tw, y + 20), 10, GOLD + (150,), 1)
        p.text(x + tw / 2, y + 10, label, 8, "semi", fill=GOLD_HEX, anchor="center")
        return tw

    def layout(self, p: Paint, w: float, h: float):
        draw_switch(self, p, "week")
        games = self.cal.get("games", {})
        if self.game not in games:
            self.game = next(iter(games), "")
        for i, key in enumerate(games):
            cy = 132 + i * 80
            active = key == self.game
            self.hits.append(((0, cy - 34, SIDE_W, cy + 46), lambda k=key: self.pick(k), f"page:{key}"))
            if active:
                p.outline((SIDE_W / 2 - 25, cy - 25, SIDE_W / 2 + 25, cy + 25), 25, GOLD + (255,), 2)
                p.rect((0, cy - 16, 3, cy + 16), GOLD + (255,))
            p.text(SIDE_W / 2, cy, self.fit(key, 12, "semi", 44), 12, "semi", fill=WHITE if active else FAINT,
                   anchor="center")
            p.text(SIDE_W / 2, cy + 31, self.fit(games[key].get("label") or key, 8, "", SIDE_W - 8), 8,
                   fill=DIM if active else FAINT, anchor="n")

        x0 = 128
        title = self.fit(mode_name("week"), 30, "semi", w - x0 - 40)
        p.text(x0 + 2, 34, title, 30, "semi", fill="#2a1f66")
        p.text(x0, 32, title, 30, "semi")
        g = games.get(self.game, {})
        contents = [c for c in g.get("contents", []) if isinstance(c, dict)]
        now = dt.datetime.now(dt.timezone.utc)
        runs = history.load()["runs"]
        rows = []
        for c in contents:
            rnd = round_of(c, g.get("utc_offset", 0), now)
            rows.append((c, rnd, posted(runs, c.get("preset", ""), rnd, now)))
        n_done = sum(1 for _c, rnd, run in rows if run)

        band_w, band_h, by = 600, 36, 104
        p.paste(ribbon_band(p.K(band_w), p.K(band_h), p.K(90)), x0 - 10, by)
        parts = [g.get("label") or self.game or _("No games in calendar.json"),
                 ngettext("{n} content", "{n} contents", len(contents)).format(n=len(contents)),
                 _("{n} done this round").format(n=n_done)]
        p.text(x0 - 10 + band_w / 2, by + band_h / 2, self.fit("    ✦    ".join(parts), 11, "semi", band_w - 60), 11,
               "semi", anchor="center")

        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, Y, X1 = px0 + 28, py0 + 22, px1 - 28
        off = float(g.get("utc_offset", 0) or 0)
        srv = now.astimezone(dt.timezone(dt.timedelta(hours=off)))
        Y += self.layout_patch(p, X, Y, X1)
        p.text(X, Y, _("EACH CONTENT"), 10, "semi", fill=GOLD_HEX)
        zone = f"UTC{'+' if off >= 0 else '−'}{abs(off):g}" if off else "UTC"
        p.text(X1, Y, self.fit(_("server time {time} ({zone})  ·  dates below in your time").format(
            time=f"{weekday_short(srv.weekday())} {srv:%H:%M}", zone=zone), 9, "",
                               (X1 - X) - 160), 9, fill=FAINT, anchor="ne")
        if not contents:
            p.text(X, Y + 34, _("Nothing here yet: add the game's contents with Edit calendar."), 10, fill=DIM,
                   width=X1 - X, lines=2)
        W_ = X1 - X
        ca = W_ * 0.38
        cb = W_ * 0.27
        xa, xb, xc = X, X + ca + 16, X + ca + cb + 32
        cc = X1 - xc
        rh = 88
        y = Y + 36
        room = max(1, int((py1 - 12 - y) // rh))
        self.scroll = min(self.scroll, max(0, len(rows) - room))
        for i, (c, rnd, run) in enumerate(rows[self.scroll:self.scroll + room]):
            if i:
                p.rect((X, y - 10, X1, y - 9), (255, 255, 255, 22))
            # column A: name, check tag, note
            name = c.get("label") or c.get("id") or "?"
            chk = _("check the time")
            tagw = p.tw(chk, 8, "semi") + 16 if c.get("check") else 0
            label = self.fit(name, 13, "semi", ca - (tagw + 10 if tagw else 0))
            p.text(xa, y, label, 13, "semi")
            if tagw:
                self.tag(p, xa + p.tw(label, 13, "semi") + 10, y + 3, chk)
            sub = _("preset {name}").format(name=c["preset"]) if c.get("preset") else \
                _("no preset: nothing counts as posted")
            p.text(xa, y + 28, self.fit(sub, 9, "", ca), 9, fill=FAINT)
            if c.get("note"):
                p.text(xa, y + 46, c["note"], 9, fill=DIM, width=ca, lines=2)
            # column B: the countdown
            if rnd["unknown"]:
                p.text(xb, y, self.fit(_("Round dates unknown"), 12, "semi", cb), 12, "semi", fill=DIM)
                link = _("Set the date of the current round ›")
                lt = self.fit(link, 9, "semi", cb)
                p.text(xb, y + 28, lt, 9, "semi", fill=YELLOW_HEX)
                self.hits.append(((xb - 4, y + 24, xb + p.tw(lt, 9, "semi") + 4, y + 46), self.open_sheet,
                                  f"date:{c.get('id', name)}"))
            elif rnd["error"]:
                p.text(xb, y, self.fit(_("⚠ Can't read the time"), 12, "semi", cb), 12, "semi", fill="#ff9f9f")
                p.text(xb, y + 28, rnd["error"], 9, fill=DIM, width=cb, lines=2)
            elif rnd["open"]:
                p.text(xb, y + 1, self.fit(_("ends in"), 9, "", cb), 9, fill=FAINT)
                p.text(xb, y + 16, self.fit(left(rnd["end"] - now), 17, "semi", cb), 17, "semi")
                p.text(xb, y + 50, self.fit(local(rnd["end"]), 9, "", cb), 9, fill=DIM)
            else:
                p.text(xb, y + 1, self.fit(_("ended  ·  next opens in"), 9, "", cb), 9, fill=FAINT)
                p.text(xb, y + 16, self.fit(left(rnd["next"] - now), 17, "semi", cb), 17, "semi", fill=DIM)
                p.text(xb, y + 50, self.fit(local(rnd["next"]), 9, "", cb), 9, fill=DIM)
            # column C: posted this round? (closed between rounds: the round that just ended, dimmed)
            closed = not rnd["open"] and not rnd["unknown"] and not rnd["error"]
            if run:
                head = _("✓  Done last round") if closed else _("✓  Done this round")
                p.text(xc, y + 1, self.fit(head, 12, "semi", cc), 12, "semi", fill=DIM if closed else GOLD_HEX)
                title = run.get("title") or _("(no title)")
                p.text(xc, y + 26, title, 9, fill=DIM if closed else WHITE, width=cc, lines=2)
                extra = run.get("date", "") + ("  ·  " + _("on YouTube") if run.get("youtube") else "  ·  " + _("not uploaded"))
                p.text(xc, y + 30 + p.text_h(title, 9, "", cc, lines=2), self.fit(extra, 8, "", cc), 8, fill=FAINT)
            elif rnd["start"]:
                p.text(xc, y + 1, self.fit(_("Last round: not done") if closed else _("Not yet"), 12, "semi", cc), 12,
                       "semi", fill=DIM)
                since = rnd["start"].astimezone()
                p.text(xc, y + 26, _("No {what} finished since {when} (Done step).").format(
                    what=c.get("preset") or _("video"), when=f"{day_text(since)}, {since:%H:%M}"),
                       9, fill=FAINT, width=cc, lines=2)
            else:
                p.text(xc, y + 1, "–", 12, "semi", fill=FAINT)
                p.text(xc, y + 26, _("Known once the round's date is set."), 9, fill=FAINT, width=cc, lines=2)
            y += rh
        if len(rows) > room:
            p.text(X1, py1 - 12, _("{a}–{b} of {n} (mouse wheel)").format(
                a=self.scroll + 1, b=min(len(rows), self.scroll + room), n=len(rows)), 8, fill=FAINT, anchor="se")

        # Edit calendar: a round pill, bottom right
        label = _("Edit calendar")
        bw = max(190, p.tw(label, 12, "semi") + 70)
        bx1, by1 = w - 36, h - 24
        box = (bx1 - bw, by1 - 58, bx1, by1)
        p.pill(box, YELLOW + (255,))
        p.icon(box[0] + 30, (box[1] + box[3]) / 2, "", 13, "#1c1a12")
        p.text(box[0] + 52, (box[1] + box[3]) / 2, self.fit(label, 12, "semi", bw - 70), 12, "semi",
               fill="#1c1a12", anchor="w")
        self.hits.append((box, self.open_sheet, "edit"))
        nb = (120, h - 122, min(box[0] - 20, max(420, w - 470)), h - 24)
        unconfirmed = sum(1 for c in contents if c.get("check"))
        self.notices(p, w, h, self.error or self.message or
                     _("Rounds from calendar.json, dates in your local time. ✓ = a video of the content's preset "
                       "finished on the Done step inside the current round."), box=nb,
                     extra=[ngettext("{n} time is a guess (“check the time”): untick Check in Edit calendar once "
                                     "it's right.", "{n} times are a guess (“check the time”): untick Check in Edit "
                                     "calendar once it's right.", unconfirmed).format(n=unconfirmed)
                            if unconfirmed else ""])
