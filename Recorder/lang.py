"""The Recorder's tray menu and messages in Honkai Studio's interface language.

The Recorder sits in Honkai Studio's folder and already reads its studio/ package (round reminders), so it uses the
same translations: studio/i18n.py, lang/<code>.json and user_settings.json "language" (Settings › Language).
A language changed there applies at the Recorder's next start. Without Honkai Studio next to it: English.
Logs (app.log) stay in English: translate only what is shown.
"""
import sys

from config import APP_DIR

try:
    if str(APP_DIR.parent) not in sys.path:
        sys.path.insert(0, str(APP_DIR.parent))
    from studio.i18n import _, ngettext            # noqa: F401
except Exception:                                    # no Honkai Studio next to the Recorder
    def _(text: str) -> str:
        return text

    def ngettext(singular: str, plural: str, n: int) -> str:
        return singular if n == 1 else plural
