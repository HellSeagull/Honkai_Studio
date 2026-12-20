"""Settings › Update: the version, how to update, and Import from a previous version (studio/migrate.py).

A mixin of studio.settings.Settings (its Paint helpers, pill buttons, Notices, busy / calls queue). Updating is by
hand: a new version is unzipped into a new folder, then Import copies and merges your things from the old folder
(which is only read). The open modes save first; after the import, Restart starts Honkai Studio again without
letting them write what they still hold over the imported files.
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
from studio.i18n import _
from studio.look import DIM, FAINT, WHITE
from studio.version import RELEASES_URL, VERSION
from videomaker.tgpage import PANEL_TINT

ROOT = Path(__file__).resolve().parent.parent


class UpdatePage:
    import_report: list[str] | None = None    # the last import's lines (then Restart is offered, after a failure too)
    import_failed = False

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
        err = migrate.check(old)
        if err:
            self.message = err
            return self.redraw_later()
        self.commit_entries()
        # what the open modes hold goes to their files first: the import starts from them, and nothing older is
        # written over the imported files afterwards (see imported())
        fresh = getattr(self.shell, "_fresh", set())
        for name, v in list(self.shell.views.items()):
            save = getattr(v, "save", None)
            if save and name not in fresh and v is not self:
                try:
                    save()
                except Exception:
                    pass
        self.busy = _("Importing from {folder}…").format(folder=old.name)
        self.message = ""
        self.redraw()

        def progress(m):
            self.calls.put(lambda: setattr(self, "busy", m))

        def work():
            try:
                rep = migrate.run(old, ROOT, progress)
                lines, err = rep.lines(), ""
            except Exception as e:
                lines, err = [], _("⚠ The import stopped: {error}. The files copied before it stay here. Restart "
                                   "Honkai Studio before you go on: saving is off until then.").format(error=e)
            self.calls.put(lambda: self.imported(old, lines, err))
        threading.Thread(target=work, daemon=True).start()

    def imported(self, old: Path, lines: list[str], err: str):
        self.busy = ""
        self.import_report = lines + ([err] if err else [])
        self.import_failed = bool(err)
        try:
            from videomaker.musicpicker import UserConfig
            UserConfig().reload()                 # every mode's settings dict now holds the imported values
        except Exception:
            pass
        for v in self.shell.views.values():       # modes built before the import: their save() would write old state
            if v is not self and getattr(v, "save", None):
                v.save = lambda: None
        self.message = err or _("Imported from {folder}; nothing in it was changed. Restart Honkai Studio now so every "
                                "mode reads your things.").format(folder=old)
        self.redraw_later()

    def restart_app(self):
        """Honkai Studio starts again from this folder; this window closes without saving (see imported())."""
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
    def paragraphs(self, p, X, X1, y, bottom, items, size=9) -> float:
        """Wrapped paragraphs (text, fill), each kept whole or left out when it doesn't fit above bottom."""
        for text, fill in items:
            lines = p.wrap(text, size, "", X1 - X, 4)
            if y + len(lines) * p.line_h(size) > bottom:
                break
            p.text(X, y, "\n".join(lines), size, fill=fill)
            y += len(lines) * p.line_h(size) + 6
        return y

    def layout_update(self, p, w, h):
        rep = self.import_report
        self.header(p, [_("Update"), _("version {version}").format(version=VERSION),
                        (_("import stopped: restart") if self.import_failed else _("imported: restart to finish"))
                        if rep is not None else _("you choose when")])
        px0, py0, px1, py1 = 120, 160, w - 36, h - 140
        p.glass((px0, py0, px1, py1), 20, tint=PANEL_TINT)
        X, X1, y, bottom = px0 + 28, px1 - 28, py0 + 22, py1 - 12

        self.label(p, X, y, _("THIS VERSION"), X1 - X)
        y += 30
        bw = min(320, max(200, p.tw(_("Newer releases on GitHub…"), 9, "semi") + 50))
        p.text(X, y + 17, self.fit(_("Honkai Studio {version}").format(version=VERSION), 14, "semi", X1 - X - bw - 20),
               14, "semi", anchor="w")
        self.pill_button(p, (X1 - bw, y, X1, y + 34), _("Newer releases on GitHub…"), self.open_releases,
                         "update:releases", size=9)
        y += 44
        y = self.paragraphs(p, X, X1, y, bottom, [(_("Opens the releases page in your browser. Honkai Studio never "
                                                     "looks for updates by itself."), FAINT)], 8) + 12

        self.label(p, X, y, _("HOW TO UPDATE"), X1 - X)
        y = self.paragraphs(p, X, X1, y + 28, bottom - 130, [         # (room kept for the import below)
            (_("1. Download the new zip from the releases page, right-click it › Extract all… into a new folder. "
               "Never extract it over this folder: that would replace the files you edited in the app."), DIM),
            (_("2. Start Honkai Studio.bat in the new folder, open Settings › Update › Import from a previous version "
               "and pick the old folder. Restart when it asks."), DIM),
            (_("3. Run Recorder\\setup.bat once in the new folder (its shortcuts point at the folder it ran from). If "
               "round reminders start with Windows, turn that off and on again in This week › Edit calendar. The old "
               "folder is never changed: delete it yourself once everything is there."), DIM)]) + 10

        self.label(p, X, y, _("IMPORT FROM A PREVIOUS VERSION"), X1 - X)
        y += 30
        label = _("Choose the previous Honkai Studio folder…")
        bw = min(X1 - X, max(260, p.tw(label, 10, "semi") + 70))
        self.pill_button(p, (X, y, X + bw, y + 38), label, self.pick_old_folder, "update:import", "folder")
        y += 50
        if self.busy:
            p.text(X, y, self.fit(self.busy, 10, "semi", X1 - X), 10, "semi")
            y += p.line_h(10) + 8
        elif rep is not None:
            self.paragraphs(p, X, X1, y, bottom, [(line, WHITE if i == 0 else DIM) for i, line in enumerate(rep)])
        else:
            self.paragraphs(p, X, X1, y, bottom, [
                (_("Copies your settings, score history, YouTube sign-in, cards, Library pictures, your own templates, "
                   "projects and intro / outro music, and the downloaded tools. The app files you edit in the app "
                   "(calendar, descriptions, looks, Library lists, cut rules, starter templates) are merged: your "
                   "changes stay and the new version's additions come in."), DIM),
                (_("Nothing in the old folder is changed. Rendered videos in its preset Output folders stay there. "
                   "A file this folder already had is kept as <name>.before-import first."), FAINT)])
        if rep is not None and not self.busy:
            self.big_button(p, w, h, _("Restart Honkai Studio"), self.restart_app, key="update:restart")
        self.notices(p, w, h, self.message or _("Updating never touches the old folder: Import copies your things "
                                                "into this one."))
