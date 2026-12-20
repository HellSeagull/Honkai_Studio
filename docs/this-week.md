# This week: calendar and reminders

The calendar format and the new-round reminders. The short version is in the [user guide](guide.md#-this-week).

## This week
**This week** in the mode switcher. Per game (left bar), each recurring content with the time left until its round ends or
resets, the end date in your local time, and whether a video of it is done for the current round (✓ + its title, read from
`history.json`: a finished video of the content's preset dated after the round started) or not yet. Between two rounds (a content with **Opens** times) it says *Done last round* / *Last round: not done*, dimmed. The rounds come from
`calendar.json` at the root: per game a server time zone (`utc_offset`) and contents that end on weekdays + times
(`"every": "week"`, `"ends": ["Wed 22:00", "Sun 22:00"]`; add `"starts": ["Mon 15:00"]` when it opens at a set time
and is closed in between: the page then shows *next opens in*) or turn every N days from a known round start
(`"every": "days"`, `"start"`, `"days"` (6 weeks = 42), `"at"`). In **Edit calendar** a row shows only the columns of its kind:
**Opens** / **Closes** for *week*, **A round started on** / **Lasts (days)** / **At** for *days*, and **Remind on** for both. The shipped times are guesses, tagged **check the time** until you untick
**Check**. Edit everything with **Edit calendar** (a round with no start date has a link to it): nothing to type for the days and times (a weekday + time picker for when a round ends, a month grid for a round start, ‹ › for the hour); the page follows the file and
counts down once a minute.

**THIS PATCH** (top of each game's panel): the patch on and since when, the next one's expected date, the King / Knights
of the rotation, and the values the app suggests for it (version, week, round). When the stored ones (Template Generator
values) are older, **Use suggestions** takes them in one click; nothing changes by itself. The dates come from
`Template_Generator\games\<GAME>\gamedata.json` (shared, updated with the repo); fix them in **Edit calendar → <GAME>: the
patch** (saved as yours in `user_settings.json`). See [game data](description-and-rules.md#game-data-that-keeps-up-with-patches).

**New-round reminders**: when a round has been open for 30 minutes (Superstring resetting at 18:00 → 18:30), or as soon as the
PC wakes up after that, Honkai Studio opens its **New round** panel over the app, or centred on the screen from the background
watcher (see Start with Windows), and the Recorder's tray menu lists the round. The Recorder shows a plain Windows notification
only when neither the app nor the watcher is running (the panel: each round and until when it's open; **Got it** or Enter, **Remind me in 60 min** or Esc). Without an answer it comes back every hour, but only on the day the round comes out: from midnight on it stops. **Got it** in either place (the tray menu's
**✓ Got it: new round of …**, or Got it in Honkai Studio) stops it for that round; a video of the round finished on the Done step
counts as got it. Never while the Recorder is recording (it would be in the video): it waits for the end
(the Recorder holds a `HonkaiRecorder.Recording` mutex while it records). Set it in **Edit
calendar → Reminders of a new round** (on/off, minutes after the start, minutes between reminders); a content's `"remind_after"`
in `calendar.json` overrides the minutes for it. A round playable on several days can be reminded on each of them: **Remind on** in its Edit calendar row (weekday + time picker; empty = once, when it opens), `"remind": ["Tue 04:30", "Wed 04:30", "Thu 04:30"]` in `calendar.json` (server times; Memorial Arena ships with these three days). Each day then reminds once (again every hour that day until **Got it**, which only stops that day's reminder); a finished video of the round stops them all. What was reminded / confirmed is kept in `reminders.json` (yours, not shared).

**Start with Windows** (same Reminders form): reminds you even when Honkai Studio and the Recorder are closed. It adds a small
background watcher (`pythonw main.py --reminders`, no window, nearly no CPU) to your Windows sign-in (the user's Run key, so no
admin rights; Task Manager → Startup apps lists it as *Honkai Studio reminders*) and starts it right away. It shows the same
**New round** panel, centred on the screen, and stays quiet while the Honkai Studio window is open. Turn the switch off to remove it
(an already running watcher stops at the next sign-in, or end `pythonw.exe` in Task Manager). Saving the calendar with Start with Windows on
also moves the startup entry to this folder if it pointed at another one (an older copy of Honkai Studio).
