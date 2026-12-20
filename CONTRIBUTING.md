# Contributing to Honkai Studio

Thanks for helping. Honkai Studio is one Tk window (Windows, Python 3.12) with modes and pages. See
[README.md](README.md) for what it does and [CLAUDE.md](CLAUDE.md) for the code layout.

## Set up

- Easiest: double-click `Honkai Studio.bat`. It creates `.venv` and installs the libraries.
- By hand: `py -3.12 -m venv .venv`, then `.\.venv\Scripts\python -m pip install -r requirements.txt`.
- The Recorder is a separate tray program with its own environment (`Recorder\setup.bat`, `Recorder\requirements.txt`).
- GIMP 3 is optional (only for the old `.xcf` templates); the JSON templates and Pillow renderer need no GIMP.

## Check a change

There is no test suite.

```powershell
.\.venv\Scripts\python -m py_compile <file.py>   # quick syntax check
.\.venv\Scripts\python tools\check.py            # compile everything + compare saved card/recording readings
.\.venv\Scripts\python main.py                   # run the app and try the page you changed
```

`tools\check.py` readings come from your own local `checks.json`; the compile part works for everyone.

## Rules in short

- New features are **modes or pages of the shell**, in the existing look (blurred backdrop, frosted panels, white
  text, yellow pill button, round icon buttons). No new windows, no HoYoverse logos.
- Canvas pages build on `studio/canvaspage.py`: repaint with `begin_paint()` / `present()`, hover is an overlay,
  never repaint on mouse moves.
- Text never leaves its box: measure with `p.tw()`, `p.wrap()`, `p.text(..., width=, lines=)`, `self.fit()`.
- **AZERTY**: match number-row shortcuts by key code (48-57, numpad 96-105), never by keysym.
- **Never delete for good**: cleanup moves files to the Recycle Bin; presets, cards, projects and `Output` stay.
- **Per-game / per-mode data lives in JSON**, not code. Paths are relative to the project folder, no personal paths.
- Pre-fill values (from recordings, templates, last settings) rather than making users type.
- A new library goes into `requirements.txt` **and** the check/install lines of `Honkai Studio.bat`.
- Update the README or the tool's doc when behaviour changes.

## Add a preset (a kind of video / card)

1. `rules.json`: add the preset (cuts, music, description, tags). Titles and tags can be overridden per user in
   Settings > Presets.
2. `Template_Generator/modes/<MODE>/mode.json`: the Card page's slot columns of a GIMP template (it names that
   template). A JSON template doesn't need one: its slots are its columns.
3. A template: a JSON template in `Template_Generator/templates/<Name>/template.json` (format in
   `docs/template-format.md`; draw it in the Template Editor mode). Starter templates are tracked as `Starter_*`.
4. Description and phase text: `docs/description-and-rules.md`.

## Add a game

This project covers Honkai Impact 3rd and Honkai: Star Rail only; other games are welcome in forks. Outline: a folder `Template_Generator/games/<GAME>/` with its
`library.json`; its detection and bundle details in `animestudio/games.json`; character/boss data in
`gamedata.json`; its rounds and resets in `calendar.json`; OCR words and presets in `rules.json`.

## Translations

The interface text lives in the code as English, wrapped in `_("…")` (`studio/i18n.py`); each other language is one
flat file `lang/<code>.json` (`{"English text": "Translation"}`), plus `"_name"` (the language's own name, shown in
**Settings › Language**) and, if 0 takes the singular like in French, `"_plural": "n > 1"`.

- **Add a language**: create `lang/<code>.json` with `{"_name": "Deutsch"}` (the code is the Windows language code:
  `de`, `es`, `pt`…), then run `.venv\Scripts\python tools\i18n_check.py --update`: every text is added with an empty
  value. Translate the values; an empty value shows the English text, so a half-done file works.
- **Keep it up to date**: after a code change, `tools\i18n_check.py` lists missing and unused keys (`--update --prune`
  adds / drops them) and texts whose `{placeholders}` differ from the English ones. Keep each `{name}` as it is.
- Never translate preset or game names, your titles / tags / descriptions, or the OCR words of `videomaker/identify.py`.
- Translations are often longer than English: run the app in your language and check that no text leaves its box.

## Never commit

- Secrets: `youtube/client_secret.json`, `youtube/token.json`, `Card_Maker/secrets/`.
- Game art and pictures (`Template_Generator/games/*/pictures/`, extracted pictures, icons drawn from game art),
  `.xcf` templates, your own `Template_Generator/templates/*` (only `Starter_*` and `Example_Three` are tracked).
- Your settings and caches: `user_settings.json`, `studio.json`, `musicvideo.json`, `history.json`, `checks.json`,
  `study/cache/`, `Recorder/config.json`, `.venv/`.
- `animestudio/work/` and `animestudio/bin/`, names outputs, decrypted data, recordings, music and videos.
- Personal paths, links or e-mail addresses.

`tools\make_release.py` builds a release zip from tracked files only and refuses if any of the above is tracked.
