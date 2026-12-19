"""Picking a date and a time without typing them: shared by the settings sheet (canvas, studio/sheet.py) and the
Tk dialogs (DateTimePicker, e.g. Publish on YouTube's "goes public at").

    month_rows(year, month)      the month's weeks, Monday first (0 = a day of another month)
    DateTimePicker(parent, ...)  a Tk row: [Sat 19 Dec 2026 ▾]  ‹ 18 › : ‹ 00 ›; get() -> "YYYY-MM-DD HH:MM" or ""
"""
from __future__ import annotations

import calendar
import datetime as dt
import tkinter as tk

from studio.i18n import _, month_name, weekday_short
from studio.rounds import month_short

WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MINUTE_STEP = 5


def month_rows(year: int, month: int) -> list[list[int]]:
    return calendar.Calendar(firstweekday=0).monthdayscalendar(year, month)


def add_months(year: int, month: int, n: int) -> tuple[int, int]:
    i = year * 12 + (month - 1) + n
    return i // 12, i % 12 + 1


def step_minute(m: int, d: int, step: int = MINUTE_STEP) -> int:
    """The next multiple of step up or down (18:02 -> 18:05 / 18:00), wrapping round the hour."""
    if d > 0:
        return (m // step + 1) * step % 60
    return ((m - 1) // step * step) % 60 if m % step == 0 else m // step * step


def nice_date(d: dt.date) -> str:
    return f"{weekday_short(d.weekday())} {d.day} {month_short(d.month)} {d.year}"


class DateTimePicker(tk.Frame):
    """A date (a month grid opens under it) and a time (‹ › steppers). Empty = no date chosen ("Now");
    touching any part starts from `default` (a datetime). get() / set("YYYY-MM-DD HH:MM" or "")."""

    def __init__(self, parent, bg: str, field: str, line: str, fg: str, accent: str, ink: str, font,
                 default: dt.datetime, empty_label: str = ""):
        super().__init__(parent, bg=bg)
        self.c = dict(bg=bg, field=field, line=line, fg=fg, accent=accent, ink=ink)
        self.font, self.default, self.empty_label = font, default, empty_label
        self.value: dt.datetime | None = None
        self.popup = None

        def btn(text, cmd, w=None):
            b = tk.Button(self, text=text, command=cmd, bg=field, fg=fg, relief="flat", font=font, cursor="hand2",
                          activebackground=line, activeforeground=fg, bd=0, padx=8)
            if w:
                b.configure(width=w)
            return b

        self.date_b = btn("", self.open_month)
        self.date_b.pack(side="left", ipady=3)
        tk.Label(self, text="  " + _("at") + "  ", bg=bg, fg=fg, font=font).pack(side="left")
        btn("‹", lambda: self.step_time(-1, 0)).pack(side="left", ipady=3)
        self.h_l = tk.Label(self, bg=field, fg=fg, font=font, width=3)
        self.h_l.pack(side="left", ipady=4)
        btn("›", lambda: self.step_time(1, 0)).pack(side="left", ipady=3)
        tk.Label(self, text=":", bg=bg, fg=fg, font=font).pack(side="left", padx=3)
        btn("‹", lambda: self.step_time(0, -1)).pack(side="left", ipady=3)
        self.m_l = tk.Label(self, bg=field, fg=fg, font=font, width=3)
        self.m_l.pack(side="left", ipady=4)
        btn("›", lambda: self.step_time(0, 1)).pack(side="left", ipady=3)
        for w in (self.h_l, self.m_l):                     # the wheel on the hour / minute steps it too
            w.bind("<MouseWheel>", lambda e, w=w: self.step_time(*((1 if e.delta > 0 else -1, 0) if w is self.h_l
                                                                    else (0, 1 if e.delta > 0 else -1))))
        self.show()

    # -- value
    def get(self) -> str:
        return self.value.strftime("%Y-%m-%d %H:%M") if self.value else ""

    def set(self, text: str):
        self.value = dt.datetime.strptime(text, "%Y-%m-%d %H:%M") if text else None
        self.show()

    def delete(self, *_):                                  # Entry-like, for the one-click picks
        self.set("")

    def insert(self, _i, text: str):
        self.set(text)

    def _base(self) -> dt.datetime:
        return self.value or self.default

    def show(self):
        v = self.value
        self.date_b.configure(text=(nice_date(v.date()) if v else self.empty_label or _("Now")) + "  ▾")
        self.h_l.configure(text=f"{v.hour:02d}" if v else "--")
        self.m_l.configure(text=f"{v.minute:02d}" if v else "--")

    def step_time(self, dh: int, dm: int):
        v = self._base()
        if self.value is not None:
            if dh:
                v = v.replace(hour=(v.hour + dh) % 24)
            if dm:
                v = v.replace(minute=step_minute(v.minute, dm))
        self.value = v
        self.show()

    # -- the month grid
    def open_month(self):
        if self.popup is not None:
            return self.close_month()
        v = self._base()
        self.ym = (v.year, v.month)
        top = self.popup = tk.Toplevel(self)
        top.overrideredirect(True)
        top.configure(bg=self.c["line"])
        top.bind("<Escape>", lambda e: self.close_month())
        top.bind("<FocusOut>", lambda e: self.after(150, self._focus_check))
        self.grid_f = tk.Frame(top, bg=self.c["bg"])
        self.grid_f.pack(padx=1, pady=1)
        self.draw_month()
        x, y = self.date_b.winfo_rootx(), self.date_b.winfo_rooty() + self.date_b.winfo_height() + 2
        top.geometry(f"+{x}+{y}")
        top.focus_force()

    def _focus_check(self):
        try:
            if self.popup is not None and self.popup.focus_get() is None:
                self.close_month()
        except (tk.TclError, KeyError):
            self.close_month()

    def close_month(self):
        if self.popup is not None:
            self.popup.destroy()
            self.popup = None

    def draw_month(self):
        f, c = self.grid_f, self.c
        for w in f.winfo_children():
            w.destroy()
        y, m = self.ym
        head = tk.Frame(f, bg=c["bg"])
        head.grid(row=0, column=0, columnspan=7, sticky="ew", pady=(6, 2))

        def nav(d):
            self.ym = add_months(*self.ym, d)
            self.draw_month()
        tk.Button(head, text="‹", command=lambda: nav(-1), bg=c["bg"], fg=c["fg"], relief="flat", font=self.font,
                  activebackground=c["line"], cursor="hand2", bd=0, padx=10).pack(side="left")
        tk.Button(head, text="›", command=lambda: nav(1), bg=c["bg"], fg=c["fg"], relief="flat", font=self.font,
                  activebackground=c["line"], cursor="hand2", bd=0, padx=10).pack(side="right")
        tk.Label(head, text=f"{month_name(m)} {y}", bg=c["bg"], fg=c["fg"], font=self.font).pack()
        for i in range(7):
            tk.Label(f, text=weekday_short(i)[:2], bg=c["bg"], fg=c["fg"] if i < 5 else c["accent"], font=self.font,
                     width=4).grid(row=1, column=i)
        today, chosen = dt.date.today(), (self.value.date() if self.value else None)
        for r, week in enumerate(month_rows(y, m)):
            for i, day in enumerate(week):
                if not day:
                    continue
                d = dt.date(y, m, day)
                on = d == chosen
                b = tk.Button(f, text=str(day), width=3, relief="flat", bd=0, font=self.font, cursor="hand2",
                              bg=c["accent"] if on else c["field"], fg=c["ink"] if on else c["fg"],
                              activebackground=c["line"], activeforeground=c["fg"],
                              command=lambda d=d: self.pick_day(d))
                if d == today and not on:
                    b.configure(highlightthickness=1, highlightbackground=c["accent"])
                b.grid(row=r + 2, column=i, padx=2, pady=2, ipady=2)
        tk.Frame(f, bg=c["bg"], height=4).grid(row=9, column=0)

    def pick_day(self, d: dt.date):
        b = self._base()
        self.value = dt.datetime(d.year, d.month, d.day, b.hour, b.minute)
        self.close_month()
        self.show()
