"""Settings › Update: the version, how to update, and Import from a previous version (studio/migrate.py).

A mixin of studio.settings.Settings (its Paint helpers, pill buttons, Notices, busy / calls queue). Updating is by
hand: a new version is unzipped into a new folder, then Import copies and merges your things from the old folder
(which is only read). Picking the folder measures the import first (migrate.plan: size, free space; too little room
refuses it), then the page asks to start it. The open modes save first; from then on no mode saves (shell.saves_off):
closing the window waits for the import (Cancel stops it between two files), and Restart starts Honkai Studio again
without letting the modes write what they still hold over the imported files.

The page never leaves text out: when it doesn't fit, the text gets smaller, then the page splits in two columns.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from tkinter import filedialog

from studio import migrate
from studio.i18n import _, ngettext
from studio.look import DIM, FAINT, WHITE
from studio.version import RELEASES_URL, VERSION
from videomaker.tgpage import PANEL_TINT

ROOT = Path(__file__).resolve().parent.parent


class UpdatePage:
    import_report: list[str] | None = None    # the last import's lines (then Restart is offered, after a failure too)
    import_failed = False                     # stopped (error, cancelled, drive full): restart still needed
    import_next: list[str] = []               # after a finished import: what is left to do by hand
    import_plan = None                        # migrate.Plan waiting for "Start the import"
    importing = False
    _import_stop = None                       # threading.Event: Cancel

    # ------------------------------------------------------------ actions
    def open_releases(self):
        try:
            webbrowser.open(RELEASES_URL)
            self.message = _("The releases page opens in your browser: {url}").format(url=RELEASES_URL)
        except Exception as e:
            self.message = _("⚠ Can't open the browser: {error}").format(error=e)
        self.redraw_later()

    def pick_old_folder(self):
        d = filedialog.askdirectory(parent=self, title=_("The previous Honkai Studio folder (it holds Honkai Studio.bat)"),
                                    initialdir=str(ROOT.parent))
        if d:
            self.import_from(Path(d))

    def import_from(self, old: Path):
        """Measure the import (in the background), then ask to start it (or refuse it: not enough room)."""
        if self.importing:
            return
        err = migrate.check(old)
        if err:
            self.message = err
            return self.redraw_later()
        self.import_plan = None
        self.busy = _("Looking at what to copy from {folder}…").format(folder=old.name)
        self.message = ""
        self.redraw()

        def work():
            try:
                pl, err = migrate.plan(old, ROOT), ""
            except Exception as e:
                pl, err = None, _("⚠ The import stopped: {error}").format(error=e)
            self.calls.put(lambda: self.planned(pl, err))
        threading.Thread(target=work, daemon=True).start()

    def planned(self, pl, err: str):
        self.busy = ""
        refusal = err or (pl.refusal() if pl is not None else "")
        if refusal:
            self.import_plan, self.message = None, refusal
        else:
            self.import_plan = pl
            self.message = _("Ready: {files} ({size}) from {folder}. Start the import when you are ready.").format(
                files=ngettext("{n} file", "{n} files", len(pl.files)).format(n=len(pl.files)),
                size=migrate.size_text(pl.total), folder=pl.old)
        self.redraw_later()

    def forget_plan(self):
        self.import_plan = None
        self.message = ""
        self.redraw_later()

    def start_import(self):
        pl = self.import_plan
        if pl is None or self.importing:
            return
        self.commit_entries()
        # what the open modes hold goes to their files first: the import starts from them, and from now on no mode
        # writes over the imported files (shell.saves_off: closing doesn't save; imported() turns their save off)
        fresh = getattr(self.shell, "_fresh", set())
        for name, v in list(self.shell.views.items()):
            save = getattr(v, "save", None)
            if save and name not in fresh and v is not self:
                try:
                    save()
                except Exception:
                    pass
        self.shell.saves_off = True
        self.import_plan = None
        self.importing = True
        self.import_report, self.import_next = None, []
        self._import_stop = stop = threading.Event()
        old = pl.old
        self.busy = _("Importing from {folder}…").format(folder=old.name)
        self.message = ""
        self.redraw()

        def progress(m):
            self.calls.put(lambda: setattr(self, "busy", m) if not stop.is_set() else None)

        def work():
            try:
                rep = migrate.run(old, ROOT, progress, stop.is_set, pl)
                lines, err, stopped = rep.lines(), "", rep.stopped
            except Exception as e:
                lines, err, stopped = [], _("⚠ The import stopped: {error}. The files copied before it stay here. "
                                            "Restart Honkai Studio before you go on: saving is off until then.").format(
                    error=e), True
            self.calls.put(lambda: self.imported(old, lines, err, stopped))
        threading.Thread(target=work, daemon=True).start()

    def cancel_import(self):
        if self.importing and self._import_stop is not None and not self._import_stop.is_set():
            self._import_stop.set()
            self.busy = _("Cancelling after the file being copied…")
            self.redraw_later()

    def imported(self, old: Path, lines: list[str], err: str, stopped: bool = False):
        self.busy = ""
        self.importing = False
        self.import_report = lines + ([err] if err else [])
        self.import_failed = bool(err) or stopped
        try:
            from videomaker.musicpicker import UserConfig
            UserConfig().reload()                 # every mode's settings dict now holds the imported values
        except Exception:
            pass
        for v in self.shell.views.values():       # modes built before the import: their save() would write old state
            if v is not self and getattr(v, "save", None):
                v.save = lambda: None
        self.import_next = [] if self.import_failed else self.follow_ups(old)
        if err:
            self.message = err
        elif stopped:
            self.message = _("The import stopped before the end: the files copied stay here. Restart Honkai Studio "
                             "before you go on (saving is off until then), or import again.")
        else:
            self.message = _("Imported from {folder}; nothing in it was changed. Restart Honkai Studio now so every "
                             "mode reads your things.").format(folder=old)
        self.redraw_later()

    def follow_ups(self, old: Path) -> list[str]:
        """What is left to do by hand after an import (the reminders are moved here by themselves)."""
        out = []
        try:
            from studio import watcher
            note = watcher.take_over()
            if note:
                out.append(note)
        except Exception as e:
            out.append(_("⚠ Round reminders couldn't be moved to this folder ({error}): turn Start with Windows off "
                         "and on again in This week › Edit calendar.").format(error=e))
        out.append(_("Quit the old folder's Recorder (right-click its tray icon › Quit), then run Recorder\\setup.bat "
                     "once in this folder: its shortcuts still open the old copy."))
        out.append(_("Made a Start-menu shortcut with tools\\make_shortcut.ps1? Run it again from this folder: the old "
                     "one opens the old folder."))
        out.append(_("The Library's pictures from the game (animestudio\\work) are not copied: the first Update from "
                     "game in the Library rebuilds them."))
        return out

    def can_close(self) -> bool:
        """The window waits while an import runs (shell.close asks every mode)."""
        if not self.importing:
            return True
        try:
            if self.shell.active != "settings":
                self.shell.switch("settings")
            self.show_page("update")
        except Exception:
            pass
        self.message = _("⚠ An import is running: wait for it to finish, or Cancel it, before closing Honkai Studio.")
        self.redraw_later()
        return False

    def restart_app(self):
        """Honkai Studio starts again from this folder; this window closes without saving (see imported())."""
        if self.importing:
            return
        for v in self.shell.views.values():
            ok = getattr(v, "can_close", None)
            if ok and not ok():
                return
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe")
        try:
            subprocess.Popen([str(pyw if pyw.exists() else exe), str(ROOT / "main.py")], cwd=str(ROOT), close_fds=True,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        except OSError as e:
            self.message = _("⚠ Couldn't start Honkai Studio again ({error}): close it and start Honkai Studio.bat."
                             ).format(error=e)
            return self.redraw_later()
        os._exit(0)

    # ------------------------------------------------------------ drawing
    def paragraphs(self, p, X, X1, y, items, size=9, draw=True) -> float:
        """Wrapped paragraphs (text, fill), every line of them (the page makes room: see layout_update)."""
        for text, fill in items:
            lines = p.wrap(text, size, "", X1 - X)
            if draw:
                p.text(X, y, "\n".join(lines), size, fill=fill)
            y += len(lines) * p.line_h(size) + 6
        return y

    def upd_version(self, p, X, X1, y, size, draw) -> float:
        if draw:
            self.label(p, X, y, _("THIS VERSION"), X1 - X)
        y += 30
        if draw:
            bw = min(320, max(200, p.tw(_("Newer releases on GitHub…"), 9, "semi") + 50), X1 - X)
            p.text(X, y + 17, self.fit(_("Honkai Studio {version}").format(version=VERSION), 14, "semi",
                                       max(40, X1 - X - bw - 20)), 14, "semi", anchor="w")
            self.pill_button(p, (X1 - bw, y, X1, y + 34), _("Newer releases on GitHub…"), self.open_releases,
                             "update:releases", size=9)
        y += 44
        return self.paragraphs(p, X, X1, y, [(_("Opens the releases page in your browser. Honkai Studio never looks "
                                                "for updates by itself."), FAINT)], size - 1, draw) + 6

    def upd_steps(self, p, X, X1, y, size, draw) -> float:
        if self.import_next:                      # after an import: what is left to do instead of how to update
            if draw:
                self.label(p, X, y, _("NOW, BY HAND"), X1 - X)
            return self.paragraphs(p, X, X1, y + 28, [("• " + t, DIM) for t in self.import_next], size, draw) + 4
        if draw:
            self.label(p, X, y, _("HOW TO UPDATE"), X1 - X)
        return self.paragraphs(p, X, X1, y + 28, [
            (_("1. Download the new zip from the releases page, right-click it › Extract all… into a new folder. "
               "Never extract it over this folder: that would replace the files you edited in the app."), DIM),
            (_("2. Start Honkai Studio.bat in the new folder, open Settings › Update › Import from a previous version "
               "and pick the old folder. Restart when it asks."), DIM),
            (_("3. Quit the old Recorder and run Recorder\\setup.bat once in the new folder (its shortcuts point at "
               "the folder it ran from); run tools\\make_shortcut.ps1 again if you made a Start-menu shortcut. Round "
               "reminders that start with Windows move to the new folder by themselves. The old folder is never "
               "changed: delete it yourself once everything is there."), DIM)], size, draw) + 4

    def upd_import(self, p, X, X1, y, size, draw) -> float:
        rep, pl = self.import_report, self.import_plan
        if draw:
            self.label(p, X, y, _("IMPORT FROM A PREVIOUS VERSION"), X1 - X)
        y += 30
        if self.importing:
            label = _("Cancel the import")
            stopping = self._import_stop is not None and self._import_stop.is_set()
            bw = min(X1 - X, max(200, p.tw(label, 10, "semi") + 50))
            if draw and not stopping:
                self.pill_button(p, (X, y, X + bw, y + 38), label, self.cancel_import, "update:cancel")
            y += 0 if stopping else 50
            return self.paragraphs(p, X, X1, y, [(self.busy, WHITE)], size + 1, draw)
        if pl is not None:
            free = "" if pl.free is None else _("{size} free on this drive.").format(size=migrate.size_text(pl.free))
            items = [(_("From {folder}: {files}, {size}.").format(
                folder=pl.old, files=ngettext("{n} file", "{n} files", len(pl.files)).format(n=len(pl.files)),
                size=migrate.size_text(pl.total)) + (" " + free if free else ""), WHITE),
                (_("Start the import (bottom right) copies them; the open modes save first and nothing is saved "
                   "after it until you restart. You can cancel it between two files."), DIM)]
            label = _("Choose another folder…")
            bw = min(X1 - X, max(200, p.tw(label, 10, "semi") + 70))
            if draw:
                self.pill_button(p, (X, y, X + bw, y + 38), label, self.pick_old_folder, "update:import", "folder")
                lab2 = _("Don't import")
                bw2 = min(X1 - X - bw - 12, max(140, p.tw(lab2, 10, "semi") + 40))
                if bw2 > 60:
                    self.pill_button(p, (X + bw + 12, y, X + bw + 12 + bw2, y + 38), lab2, self.forget_plan,
                                     "update:forget")
            return self.paragraphs(p, X, X1, y + 50, items, size, draw)
        label = _("Choose the previous Honkai Studio folder…")
        bw = min(X1 - X, max(260, p.tw(label, 10, "semi") + 70))
        if draw:
            self.pill_button(p, (X, y, X + bw, y + 38), label, self.pick_old_folder, "update:import", "folder")
        y += 50
        if self.busy:
            return self.paragraphs(p, X, X1, y, [(self.busy, WHITE)], size + 1, draw)
        if rep is not None:
            return self.paragraphs(p, X, X1, y, [(line, WHITE if i == 0 else DIM) for i, line in enumerate(rep)],
                                   size, draw)
        return self.paragraphs(p, X, X1, y, [
            (_("Copies your settings, score history, YouTube sign-in, cards, Library pictures, your own templates, "
               "projects and intro / outro music, the phase library, and the downloaded tools and models (AnimeStudio, "
               "Real-ESRGAN, BG Remover). The app files you edit in the app (calendar, descriptions, looks, Library "
               "lists, cut rules, starter templates) are merged: your changes stay and the new version's additions "
               "come in."), DIM),
            (_("Not copied: the Library's pictures from the game (animestudio\\work: the first Update from game "
               "rebuilds them) and rendered videos in the preset Output folders. Nothing in the old folder is changed. "
               "A file this folder already had is kept as <name>.before-import first."), FAINT)], size, draw)

    def upd_columns(self, p, X, X1, y, bottom, draw=True, choice=None):
        """Lay the three parts out in one column, or two (version + steps | import) when one doesn't fit; text 9,
        then 8, then 7 pt. Returns the choice (columns, size) and whether it fit."""
        options = [(1, 9), (1, 8), (2, 9), (2, 8), (2, 7)]
        for cols, size in ([choice] if choice else options):
            if cols == 1:
                parts = [[self.upd_version, self.upd_steps, self.upd_import]]
                spans = [(X, X1)]
            else:
                mid = (X + X1) / 2
                parts = [[self.upd_version, self.upd_steps], [self.upd_import]]
                spans = [(X, mid - 20), (mid + 20, X1)]
            ends = []
            for fns, (a, b) in zip(parts, spans):
                yy = y
                for fn in fns:
                    yy = fn(p, a, b, yy, size, draw) + (10 if fn is not fns[-1] else 0)
                ends.append(yy)
            if draw or max(ends) <= bottom or (cols, size) == options[-1]:
                return (cols, size), max(ends) <= bottom
        return options[-1], False

    def layout_update(self, p, w, h):
        rep = self.import_report
        self.header(p, [_("Update"), _("version {version}").format(version=VERSION),
                        _("importing…") if self.importing else
                        (_("import stopped: restart") if self.import_failed else _("imported: restart to finish"))
                        if rep is not None else _("you choose when")])
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, X1, y, bottom = px0 + 28, px1 - 28, py0 + 22, py1 - 12
        choice, _fit = self.upd_columns(p, X, X1, y, bottom, draw=False)
        if choice[0] == 2:
            mid = (X + X1) / 2
            p.rect((mid, y + 4, mid + 1, bottom - 4), (255, 255, 255, 40))
        self.upd_columns(p, X, X1, y, bottom, draw=True, choice=choice)
        if self.import_plan is not None and not self.busy:
            self.big_button(p, w, h, _("Start the import"), self.start_import, key="update:start",
                            primary=False)        # copies GBs and rewrites settings: a click, never Enter
        elif rep is not None and not self.busy and not self.importing:
            self.big_button(p, w, h, _("Restart Honkai Studio"), self.restart_app, key="update:restart")
        self.notices(p, w, h, self.message or _("Updating never touches the old folder: Import copies your things "
                                                "into this one."))
