"""Rounds of each game's recurring content (calendar.json), without Tk: used by the This week mode, the
app's start-up notice and the Recorder's tray reminder (new_rounds)."""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

from studio.i18n import _, N_, weekday_short

FILE = Path(__file__).resolve().parent.parent / "calendar.json"
RULES = Path(__file__).resolve().parent.parent / "rules.json"
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


# ------------------------------------------------------------ the calendar (no Tk)
def load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {"games": {}}
    if not isinstance(d.get("games"), dict):
        raise ValueError(_("no \"games\" in it"))
    return d


def save(d: dict):
    tmp = FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, FILE)
    from studio.watch import touch_seen                  # our own write: not a change from outside
    touch_seen(FILE)


def parse_hm(s: str) -> tuple[int, int]:
    h, _x, m = str(s).strip().partition(":")
    h, m = int(h), int(m or 0)
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError
    return h, m


def parse_end(s: str) -> tuple[int, int, int]:
    """'Wed 22:00' -> (2, 22, 0). Raises ValueError."""
    day, _x, hm = str(s).strip().partition(" ")
    try:
        wd = WEEKDAYS.index(day[:3].lower())
        return (wd,) + parse_hm(hm or "0:00")
    except ValueError:
        raise ValueError(_("“{text}” is not a weekday and a time (like Wed 22:00)").format(text=s)) from None


def round_of(c: dict, offset: float, now: dt.datetime) -> dict:
    """The content's current round: {start, end, open, next (closed rotation: when it opens again),
    unknown (rotation without a start date), error}. Datetimes are aware (UTC-based)."""
    tz = dt.timezone(dt.timedelta(hours=float(offset or 0)))
    here = now.astimezone(tz)
    out = {"start": None, "end": None, "open": True, "next": None, "unknown": False, "error": ""}
    try:
        if c.get("every", "week") == "days":
            if not str(c.get("start") or "").strip():
                out["unknown"] = True
                return out
            days = float(c.get("days") or 0)
            if days <= 0:
                raise ValueError(_("“days” must be more than 0"))
            h, m = parse_hm(c.get("at") or "04:00")
            try:
                d0 = dt.date.fromisoformat(str(c["start"]).strip())
            except ValueError:
                raise ValueError(_("start “{text}” is not a date like 2026-12-01").format(text=c["start"])) from None
            s0 = dt.datetime(d0.year, d0.month, d0.day, h, m, tzinfo=tz)
            span = dt.timedelta(days=days)
            k = (here - s0) // span
            rs = s0 + k * span
            out["start"], out["end"] = rs, rs + span
            opened = float(c.get("open") or 0)
            if 0 < opened < days:
                close = rs + dt.timedelta(days=opened)
                out["end"] = close
                if here >= close:
                    out["open"], out["next"] = False, rs + span
            return out
        ends = c.get("ends") or []
        if isinstance(ends, str):
            ends = [ends]
        if not ends:
            raise ValueError(_("no end time (“ends”)"))
        nxt, prev = [], []
        for e in ends:
            wd, h, m = parse_end(e)
            base = dt.datetime(here.year, here.month, here.day, h, m, tzinfo=tz) + dt.timedelta(
                days=wd - here.weekday())
            for w in (-7, 0, 7):
                t = base + dt.timedelta(days=w)
                (nxt if t > here else prev).append(t)
        out["start"], out["end"] = max(prev), min(nxt)
        starts = c.get("starts") or []
        if isinstance(starts, str):
            starts = [starts]
        if starts:                                 # it opens at a set time: closed between an end and the next start
            occ = []
            for s in starts:
                wd, h, m = parse_end(s)
                base = dt.datetime(here.year, here.month, here.day, h, m, tzinfo=tz) + dt.timedelta(
                    days=wd - here.weekday())
                occ += [base + dt.timedelta(days=w) for w in (-14, -7, 0, 7)]
            s = max(t for t in occ if t < out["end"])
            if here >= s:
                out["start"] = s
            else:                                  # closed: the round that just ended, and when the next opens
                e0 = max(prev)
                out["start"], out["end"] = max(t for t in occ if t < e0), e0
                out["open"], out["next"] = False, s
    except (ValueError, TypeError) as e:
        out["error"] = str(e) or _("can't be read")
    return out


def run_time(r: dict) -> dt.datetime | None:
    """When a run was finished: its "finished" time (history.py), else its video's file date if the file is still
    there, else its day at noon."""
    try:
        if r.get("finished"):
            return dt.datetime.fromisoformat(r["finished"]).astimezone()
    except ValueError:
        pass
    v = r.get("video")
    if v:
        try:
            return dt.datetime.fromtimestamp(os.stat(v).st_mtime).astimezone()
        except OSError:
            pass
    try:
        d = dt.date.fromisoformat(str(r.get("date", ""))[:10])
    except ValueError:
        return None
    return dt.datetime(d.year, d.month, d.day, 12, 0).astimezone()


def posted(runs: list[dict], preset: str, rnd: dict, now: dt.datetime) -> dict | None:
    """The latest run of preset finished since the current round started, or None."""
    if not preset or not rnd["start"]:
        return None
    best = None
    for r in runs:
        if r.get("preset") != preset:
            continue
        t = run_time(r)
        if t and t > rnd["start"] and (best is None or t > best[0]):
            best = (t, r)
    return best[1] if best else None


def left(delta: dt.timedelta) -> str:
    mins = max(0, int(delta.total_seconds() // 60))
    d, rest = divmod(mins, 1440)
    h, m = divmod(rest, 60)
    if d:
        return _("{d} d {h} h").format(d=d, h=h)
    if h:
        return _("{h} h {m:02d} min").format(h=h, m=m)
    return _("{m} min").format(m=m)


MONTHS_SHORT = (N_("Jan"), N_("Feb"), N_("Mar"), N_("Apr"), N_("May"), N_("Jun"), N_("Jul"), N_("Aug"), N_("Sep"),
                N_("Oct"), N_("Nov"), N_("Dec"))


def month_short(m: int) -> str:
    return _(MONTHS_SHORT[(m - 1) % 12])


def day_text(t: dt.datetime) -> str:
    """'Sat 19 Dec' in the interface language."""
    return f"{weekday_short(t.weekday())} {t.day} {month_short(t.month)}"


def local(t: dt.datetime) -> str:
    t = t.astimezone()
    return f"{day_text(t)} · {t:%H:%M}"


def presets() -> tuple:
    try:
        return ("",) + tuple(json.loads(RULES.read_text(encoding="utf-8-sig")).get("presets", {}))
    except (OSError, ValueError):
        return ("",)




REMINDERS = Path(__file__).resolve().parent.parent / "reminders.json"   # local: reminded / confirmed rounds
REMIND_AFTER = 30           # default minutes after a round starts (calendar.json "reminders" / a content's "remind_after")
REMIND_EVERY = 60           # default minutes between two reminders of a round not confirmed yet


def settings() -> dict:
    """calendar.json "reminders": {"on": true, "after_minutes": 30, "every_minutes": 60}."""
    r = load().get("reminders", {}) or {}
    return {"on": bool(r.get("on", True)), "after_minutes": float(r.get("after_minutes", REMIND_AFTER)),
            "every_minutes": max(5.0, float(r.get("every_minutes", REMIND_EVERY)))}


# Named mutexes (Windows, no Tk) that say who is running: the Honkai Studio window and the background watcher
# (studio/watcher.py) show the New round panel; the Recorder holds RECORDING_MUTEX while it records.
SHELL_MUTEX = "HonkaiStudio.Window"
WATCHER_MUTEX = "HonkaiStudio.Reminders"
RECORDING_MUTEX = "HonkaiRecorder.Recording"


def mutex_exists(name: str) -> bool:
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenMutexW(0x00100000, False, name)   # SYNCHRONIZE
        if h:
            k.CloseHandle(h)
            return True
    except Exception:
        pass
    return False


def panel_running() -> bool:
    """True when the Honkai Studio window or its background watcher is running: they show the New round panel,
    so the Recorder's Windows notification (its fallback) stays quiet."""
    return mutex_exists(SHELL_MUTEX) or mutex_exists(WATCHER_MUTEX)


def recording() -> bool:
    """True while the Recorder records: no panel then (it would be in the video), it waits for the end."""
    return mutex_exists(RECORDING_MUTEX)


def _key(gid: str, c: dict, r: dict) -> str:
    return f"{gid}|{c.get('id', c.get('label', ''))}|{r['start'].isoformat()}"


def _state() -> dict:
    try:
        return json.loads(REMINDERS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(st: dict, now: dt.datetime):
    # rounds over for more than 2 weeks are forgotten
    keep = {k: v for k, v in st.items() if v.get("until", "") >= (now - dt.timedelta(days=14)).isoformat()}
    tmp = REMINDERS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(keep, indent=1), encoding="utf-8")
    os.replace(tmp, REMINDERS)


def remind_times(c: dict, offset: float, r: dict, after_minutes: float = REMIND_AFTER) -> list[dt.datetime]:
    """When the open round r of content c is reminded. Default: once, remind_after (else after_minutes) minutes
    after it starts. A content's "remind": ["Tue 04:30", "Wed 04:30", ...] (server weekdays + times) reminds on
    each of those inside the round instead (a round playable on several days). Raises ValueError."""
    rem = c.get("remind") or []
    if isinstance(rem, str):
        rem = [e for e in rem.split(",") if e.strip()]
    if not rem:
        after = c.get("remind_after")
        after = after_minutes if after in (None, "") else float(after)
        return [r["start"] + dt.timedelta(minutes=after)]
    tz = dt.timezone(dt.timedelta(hours=float(offset or 0)))
    start = r["start"].astimezone(tz)
    end = r.get("end") or start + dt.timedelta(days=7)
    out = set()
    for e in rem:
        wd, h, m = parse_end(e)
        for i in range((end - start).days + 2):
            d = start.date() + dt.timedelta(days=i)
            t = dt.datetime(d.year, d.month, d.day, h, m, tzinfo=tz)
            if d.weekday() == wd and start <= t < end:
                out.add(t)
    return sorted(out)


def pending(now: dt.datetime | None = None) -> list[dict]:
    """The open rounds whose reminder time has come today (remind_times: start + remind_after, or each of the
    content's "remind" days), and that are not confirmed (a reminder is only said on its own day, local time):
    [{key, game, label, end, due}], due = True when it should be said now (never said, or an hour ago).
    A content with "remind" days has one key per day: Got it stops that day's reminder, the next day reminds again;
    a finished video of the round (history.json) stops them all."""
    now = now or dt.datetime.now().astimezone()
    conf = settings()
    if not conf["on"]:
        return []
    st = _state()
    try:
        from videomaker import history                     # a finished video of the round confirms it
        runs = history.load()["runs"]
    except Exception:
        runs = []
    out = []
    for gid, g in load().get("games", {}).items():
        for c in g.get("contents", []):
            try:
                r = round_of(c, g.get("utc_offset", 0), now)
            except Exception:
                continue
            if not r.get("start") or not r.get("open", True) or r.get("unknown"):
                continue
            try:
                times = remind_times(c, g.get("utc_offset", 0), r, conf["after_minutes"])
            except (ValueError, TypeError):
                continue
            past = [t for t in times if t <= now]
            if not past:
                continue
            at = max(past)
            if now.date() != at.astimezone(now.tzinfo).date():
                continue                                   # only on the reminder's own day (local time)
            k = _key(gid, c, r)
            if c.get("remind"):                            # one reminder per day: its own Got it
                k += "|" + at.astimezone(now.tzinfo).date().isoformat()
            s = st.get(k, {})
            if s.get("ok") or (c.get("preset") and posted(runs, c["preset"], r, now)):
                continue
            last = s.get("said")
            due = not last or (now - dt.datetime.fromisoformat(last)).total_seconds() >= conf["every_minutes"] * 60
            out.append({"key": k, "game": g.get("label", gid), "label": c.get("label", c.get("id", "")),
                        "end": r.get("end"), "due": due})
    return out


def said(keys: list[str], now: dt.datetime | None = None):
    """The reminder of these rounds was shown now (the next one in an hour)."""
    now = now or dt.datetime.now().astimezone()
    st = _state()
    for k in keys:
        st.setdefault(k, {}).update(said=now.isoformat(timespec="seconds"), until=now.isoformat())
    _save_state(st, now)


def confirm(keys: list[str], now: dt.datetime | None = None):
    """The user saw these rounds: no more reminders for them."""
    now = now or dt.datetime.now().astimezone()
    st = _state()
    for k in keys:
        st.setdefault(k, {}).update(ok=True, until=now.isoformat())
    _save_state(st, now)


def describe(items: list[dict]) -> str:
    return ", ".join(i["label"] + (" " + _("(until {when})").format(when=f"{day_text(i['end'])} {i['end']:%H:%M}")
                                   if i.get("end") else "") for i in items)
