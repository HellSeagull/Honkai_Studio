# CLAUDE.md — Honkai Studio

One Tk window for the user's Honkai Impact 3rd / Star Rail YouTube tools: recordings → card → clips →
music → render → done/publish, plus BG Remover, Card Maker and Template Generator as modes.
User-facing docs: `README.md` (short, for casual users; keeps a "Publish on YouTube" heading the code names), `docs/guide.md` (full guide), other `docs/` pages and each tool's own README. Keep them up to date when behaviour changes.

## Rules (must follow)

1. **New features are modes or pages of the shell**, in the existing launcher style (blurred backdrop, frosted
   rounded panels, white text, yellow pill main button, round icon buttons, left icon bar). No new separate
   windows, and no HoYoverse logos. The Recorder (`Recorder\`, its own `.venv`, tray app) stays a separate program.
2. **Paths are relative to `Honkai_Studio`.** One shared `.venv` at the root (Python 3.12) for Video Maker,
   BG Remover and Card Maker. A new library goes into `Honkai Studio.bat`: its `LIB_` / `PKG_` / `USE_` lines and `GROUPS`.
3. **Pre-fill, don't make the user type.** Fill values from recordings, templates and last settings. Give automatic
   defaults and allow editing in the app. Use one pre-filled JSON, not many hand-written files.
4. **Never delete for good.** Clean up moves files to the Recycle Bin. Preset folders, cards, `.vmproj` files and
   `Output` folders are never removed. Don't clean the Memorial test set (`Videos\BH3_tests` takes, kept out of the Recorder's
   folder so Recordings stays clean; `MEMORIAL\Output`).
   Test cleanup only on copies.
5. **AZERTY keyboard**: match number-row shortcuts by key code (48–57, numpad 96–105), never by keysym, and don't
   give Shift+digit its own meaning.
6. **Template Generator output naming**: Generate overwrites a same-name file. Only thumbnails and HSR Starward
   are numbered `_<n>`. Anomaly overwrites within its ISO week. Thumbnails are `.jpg` only. Starward and Anomaly
   write a `.png` plus a `.jpg` copy.
7. **HSR character cards**: `videomaker/charsheet.py` keeps both readers (Enka exports and Card Maker
   "Showcase" 1500×616, chosen by aspect ratio) until the user says the switch is done. `Card_Maker/cardmaker/render.py`
   keeps the old pixel positions. After changing either one, re-check fresh exports at 2560 and 3840 px.
8. **Phase study is SUPERSTRING only.** MEMORIAL, STARWARD, ANOMALY and ODYSSEY get one timecode per content clip.
9. **Score reading**: Memorial Arena card score = 5 digits. SUPERSTRING card value = results Score − 3000
   (3 digits), from the take that ends on the results screen. Read recordings from the end where possible.
10. **YouTube**: secrets live in `youtube\client_secret.json` / `youtube\token.json`. Never print, copy or commit
    them. Uploads stay private until the user switches them in Studio. Never upload twice
    (`<video>.youtube.json`).
11. GIMP renders (Card step) can come out cut short when VRAM is full. Warn about it, don't try to "fix" it.
12. Don't edit `_backup*` folders. They are the user's snapshots.
13. **Goal: a public GitHub project.** Write new code generically (per game / per mode data in JSON, no personal paths,
    no hard-coded preset lists where data can say it). Never ship secrets (`youtube/client_secret.json`, `token.json`,
    `Card_Maker/secrets/`), game art, `.xcf` templates or user settings/caches.
14. **Canvas pages share `studio/canvaspage.py`** (CanvasPage): repaint = `begin_paint()` → Paint → `present(p, base)`.
    Hover is an overlay (`set_hover`), never a repaint: page code must not repaint on mouse moves. Values dragged
    live use `Slider` (`self.drags`; an area drawn on a picture: `AreaDrag`); `slide(direction)` before a page change animates it (`slide_in()` = the shell's mode change: pass `present(p, base)` so panels can slide). A picture that takes seconds (first template preview…) goes through `in_background()`, never in a first paint. Settings files are
    watched with `studio/watch.py` (no reload buttons). In-app JSON editing uses `studio/sheet.py`.
15. **Text never leaves its box**: measure with `p.tw()` / `p.wrap()` / `p.text(..., width=, lines=)` / `self.fit()`.
    No `7.2 * len(text)` width guesses, no wrapped text without a reserved height. Translations run longer
    than English (French +20–30 %): every label is fitted or wrapped, never assumed short.
16. **Interface text is translated** (`studio/i18n.py`): wrap every user-visible string in `_("English text")` at the
    moment it is shown; placeholders with named fields filled after it (`_("{n} clips").format(n=n)`), never a
    sentence glued from pieces; plurals `ngettext("{n} clip", "{n} clips", n).format(n=n)`. Module-level texts
    (lists, dataclasses) are marked `N_("…")` and translated where they are drawn (`_(NAME)`). Never translate user
    content (titles, descriptions, tags, preset texts, `rules.json` / `descriptions.json`), preset / game / mode
    data names (SUPERSTRING, HI3…), file names, OCR words (`identify.py`), CLI output, logs, traceback texts;
    error dialogs shown to the user are translated. Don't name a throwaway variable `_` in a function that calls
    `_()`. After adding texts run `tools\i18n_check.py --update` and translate the new `lang/fr.json` entries.

## Model & effort (applies the global `~/.claude/CLAUDE.md`)

The global rules (Pro plan: lowest tier that can succeed, always set `model` + `effort` on subagents, never `fable`
or `max` without asking, a one-line `/model` `/effort` tip once per task if the session is clearly mismatched)
apply here. Typical tiers in this project:

| Task here | Model | Effort |
|---|---|---|
| Find where something is in `videomaker/`, read `Recorder\app.log`, check `rules.json` / `user_settings.json` values | `haiku` | `low` |
| README / CLAUDE.md updates, a `rules.json` preset change, a small change in one page of `launcher.py` | `sonnet` | `medium` |
| A feature across shell + pages, Template Generator ↔ Card step plumbing, description/timecode bugs | `opus` | `medium` |
| OCR / score reading (`identify.py`), phase detection (`phases.py`), charsheet readers, render/codec/GPU, a new mode's design | `opus` | `high` |

## Layout

```
main.py                 # entry: shell (no args) + Video Maker CLI (--study, --phases, --inbox, --identify…)
Honkai Studio.bat      # launcher: creates .venv, installs libs, starts pythonw main.py
studio/                # i18n.py (_ / N_ / ngettext, language choice: user_settings.json "language", absent = Windows
                        #  language if lang/ has it; Settings › Language; shell.relanguage() repaints every mode live),
                        # shell.py (window + modes: VIEWS table; a warm-up thread imports them, idle modes are built + painted
                        #  ahead hidden, class attr `preload = False` opts out (Recordings, Music Video, Library: they scan
                        #  folders); a mode change waits for the new mode's picture, then CanvasPage.slide_in; minimum size
                        #  capped to the work area (min_size); saves_off after an import starts; reminders_here() at start =
                        #  watcher.take_over()), switcher.py, settings.py, appearance.py (backdrop), folders.py,
                        # canvaspage.py (shared page base), sheet.py (JSON settings sheet), watch.py (file watcher), librarypage.py,
                        # (librarypage.py "From game" view: animestudio/staging.py reads work/library read-only, Update runs gamelib
                        #  in a studio/jobs.py Job; pictures enter library.json only by lib.add_picture copies)
                        # jobs.py (Job: background thread + after() polling, coalesced status/progress, cancel flag),
                        # look.py (the shared look: colours, fonts, icons, glass/pill/backdrop helpers, Paint)
                        # historypage.py (Score History mode, reads videomaker/history.py → history.json, local)
                        # presetspage.py (Settings › Presets: preset titles/tags/description lines + server tag, saved in
                        #  user_settings.json preset_texts / server, laid over rules.json by videomaker/rules.py PresetBook)
                        # weekpage.py (This week mode: rounds/resets from calendar.json, posted-this-round from history.json)
                        # watcher.py (round reminders started with Windows; take_over(): Run entry re-pointed to this folder,
                        #  other folder's watcher asked to quit (QUIT_EVENT), INFO file in %TEMP%)
                        # lookspage.py (Looks mode: filters.json filters + looks, live preview on a Library picture)
                        # editorpage.py (Template Editor mode: draws Template_Generator/templates/<Name>/template.json)
                        # setuppage.py (Settings › Setup first-run steps + Settings › Recorder; mixin of settings.py),
                        # firstrun.py (first run detection: studio.json setup_done / user_settings.json in use),
                        # version.py (VERSION, the one source: Settings › Update + tools/make_release.py; RELEASES_URL),
                        # updatepage.py (Settings › Update: version, releases link, Import from a previous version) +
                        #  migrate.py (the import: copies USER_FILES / USER_FOLDERS, merges EDITABLE app files 3-way with
                        #  the release's .release/base/ copies, repoints old-folder paths; never writes the old folder;
                        #  plan() measures first (size, free space; nothing written), run(stop=) cancels between files,
                        #  a full drive stops it (Report.cancelled / .full); *.deleted.json are user files merged by list)
                        # recorderkeys.py (Recorder\config.json hotkeys / game_process, reads Recorder config.py + detect.py)
videomaker/             # launcher.py (Recordings: the wizard's shell — loading, navigation, paint dispatch; still re-exports
                        # the look and the model), pages/ (one mixin per step: recordings, card, clips, music, render,
                        # done + PublishDialog; common.py = model, recorder folders, helpers several pages share), engine.py (render),
                        # rules.py, description.py (YouTube .txt), identify.py (Windows OCR), phases.py + studypage.py
                        # (Phase Study mode),
                        # cardstep.py / tgpage.py / tgmode.py (Template Generator as a page), charsheet.py,
                        # gamedata.py (games/<GAME>/gamedata.json + your layer: suggest() version/week/round/king, never writes
                        #  "Values" by itself), cleanup.py (Done), youtube.py (Publish), musicpicker.py (UserConfig: user_settings.json), theme.py (app id, title bar)
Template_Generator/     # GIMP 3 templates (.xcf), profiles.py, template_engine.py, descriptions.json, output\,
                        # games/<GAME>/ (library.json + pictures/<kind>/<style>/; gamedata.json = shared patch data:
                        #  versions/counters/dated values (king, knights), tag_names, aliases, read by
                        #  videomaker/gamedata.py, user layer = user_settings.json "game_data"), library/ (lib.py, extract.py),
                        # modes/<MODE>/mode.json (Card page slot columns, read by videomaker/slotform.py),
                        # template_gui.py (old GTK program, still works), tools\realesrgan,
                        # templates/<Name>/template.json + jsontemplate.py: templates without GIMP or profiles.py
                        # (templates/Starter_*: the tracked starter pack, shapes + fonts only, "preset" = its mode)
                        # (Pillow; format in docs/template-format.md; listed after the .xcf ones on the Card page)
                        # kit.py (GIMP exports each template once to kits/<stem>/) + pilrender.py / piltext.py
                        # (cards rendered with Pillow from the kit, the GIMP actions ported; GIMP = fallback)
                        # filters.json + filters.py (looks of uploads: curves, colour adjust, colourize, gradient map,
                        # inner glow = baked into the picture; shadow / glow / outline = drop shadows drawn by the renderers)
                        # facecrop.py (anime face → Memorial upload crop; tools/animeface cascade read with numpy)
                        # autoplace.py (Starward / Anomaly: picture placed in any block by its face + facing;
                        # games/<GAME>/framing.json keeps found / user-drawn faces; mode.json upload "auto")
musicvideo/             # Music Video mode: audio.py (librosa beats/energy/spectrum), scenes.py (video study + black bars),
                        # lyrics.py (LRCLIB, .lrc, pasted lines lined up), plan.py (beat cuts ↔ scenes), overlay.py
                        # (visualizer, logo, lyrics), asslyrics.py (animated lyric styles: an ASS file burnt in by ffmpeg/libass), render.py (ffmpeg in/out, frames drawn in Python), page.py; styles.json
BG_Remover/bgremover/   # cut-out mode (rembg / onnxruntime-directml, upscale)
Card_Maker/cardmaker/   # HSR card mode (HoYoLAB data, Pillow renderer; download.py fetches data/StarRailRes from
                        #  GitHub on first use, gitignored, never shipped)
Recorder/               # separate tray recorder (own .venv), writes <clip>.json next to each saved clip, and
                        # %TEMP%\Honkai Recorder.json (pid, folder) for the "already running" message;
                        # detect.py (screen size, GPU vendor -> output size / encoder "auto"; stdlib only)
animestudio/            # AnimeStudio CLI fork: version.py (pin), install.py, cli.py (wrapper), filters/, tools/ (names + library scripts),
                        # gamelib.py + games.json (game folders detection, update_from_game pipeline), work/ (staging, gitignored)
rules.json              # presets SUPERSTRING / MEMORIAL / STARWARD / ANOMALY / ODYSSEY: cuts, music, description, tags
                        # (ODYSSEY = HSR 5.0, no GIMP template / OCR: card = templates/Starter_Odyssey, preset from the folder name
                        #  or the Recordings page's Preset picker: launcher.py preset_force)
LICENSE, THIRD_PARTY_NOTICES.md, requirements.txt (root .venv), CONTRIBUTING.md, docs/releasing.md,
tools/make_release.py   # release zip from tracked files only (refuses never-ship paths); dist/ is ignored
lang/<code>.json        # interface translations (fr.json): {"English": "…"} + "_name", "_plural"; missing/empty = English
tools/i18n_check.py     # _()/N_()/ngettext texts vs lang/*.json: missing, unused, {placeholder} mismatches; --update adds
study/                  # phase library, cycles digits, cache (cache is safe to delete)
calendar.json           # tracked: per game, each recurring content's round end / rotation (This week mode, edited in-app)
checks.json, history.json  # local: test files for tools/check.py (never recycled by Done), score history
studio.json, user_settings.json, musicvideo.json   # app state (last mode, backdrop strength, playlists, folders)
```

Each mode is a `tk.Frame` with `keys`, `save()`, optional `can_close()` / `reopen()`.

## AnimeStudio CLI (`animestudio/`)

Picture extraction from the game bundles uses the HellSeagull/AnimeStudio fork (a separate C# repo; its `FORK.md`
documents the CLI flags and the `--containers` filters). This package never builds it: it downloads a pinned release.

- `version.py` pins the release: `TAG` and `SHA256` (the zip URL is built from the tag). **To bump**: set `TAG` to the
  new `vYYYY.MM.DD[.n]` tag and copy the hash from that release's `AnimeStudio-CLI-<tag>-win-x64.zip.sha256` asset.
  The next use installs it.
- `install.py`: on first use, downloads the zip (urllib), checks the sha256, unpacks into `animestudio/bin/<tag>/`
  (gitignored; old tag folders are left alone). `.\.venv\Scripts\python -m animestudio install` does it by hand.
- `cli.py`: `run(args)` (list args, no shell, raises `CliError` on failure: the CLI exits 0 on most errors, so its output is
  checked too, see `FAILURE`), `build_asset_map`,
  `export_pictures` (types / names / containers filters, map loaded back with `Load,AssetMap`),
  `export_for_library` (writes `<root>/bh3_target` / `sr_target` for the library script), `help_text`.
  Use only flags the fork's CLI defines. `filters/` are copies of the fork's `filters/*_pictures.txt`: re-copy them
  when the fork changes them.
- `tools/`: standalone scripts (stdlib only) that name and sort the extracted pictures (`bh3_names/`, `sr_names/`,
  `library/build_library.py`, details in `tools/README.md` and `bh3_names/FINDINGS.md`). Run them with
  `python -I` (isolated mode: they read game files). Their library format is not `Template_Generator/library/`'s;
  don't merge the two. `build_library.py` deletes and rebuilds its output folder: never point it at a user folder.
  Their outputs (names JSON, decrypted data) hold game data: never commit them.
- `gamelib.py`: `update_from_game(game, install, cache, status=, progress=, stop=)` = ensure_installed → (SR: AssetMap,
  `work/maps/`, reused while a stamp of the bundle folder matches) → CLI export → names (BH3: data cache script; SR:
  `sr_textmap.py` + `sr_roundicon_names.py` on DesignData files found by content) → `build_library.py`, all under
  `animestudio/work/` (app-owned, gitignored: `extract/<bh3|sr>_target`, `names/`, `library/` + `index.json`,
  `index.prev.json` = per game, its entries before its last update; `updated.json`). Both games share `library/`: an
  update replaces only its own extract + names and rebuilds from every extract present, so the other game stays.
  Only `work/` folders are ever cleared (guarded). Per-game data (CLI game, bundle sub-folder, cache, HoYoPlay registry
  keys) is in `games.json`. Game folders: Settings › Folders (`studio/folders.py`, `reads=True`), saved in
  `user_settings.json` as `<game>_game_folder` / `<game>_cache_folder` (absent = detected). CLI:
  `python -m animestudio update HI3|HSR [--game-folder DIR] [--cache DIR]` (cache: HI3 only; HSR's names come from its
  install). The Library "From game" view reads it for both games.

## Commands

```powershell
.\.venv\Scripts\python main.py                      # open Honkai Studio (last mode)
.\.venv\Scripts\python main.py <folder> --dry-run   # show how each clip will be cut
.\.venv\Scripts\python main.py --identify FILE...   # what each recording is
.\.venv\Scripts\python main.py --phases VIDEO -p SUPERSTRING
.\.venv\Scripts\python -m py_compile <file.py>      # quick syntax check (no test suite)
.\.venv\Scripts\python tools\check.py               # compile all + compare card/recording readings with saved ones
.\.venv\Scripts\python tools\check.py --save        # save the current readings as expected (checks.json, local)
```

There is no test suite. Check changes with `tools\check.py`, the CLI commands above and, for UI work, by running the
app. Git: public repo https://github.com/HellSeagull/Honkai_Studio (SHA-256 objects, branch `main`); commit as
`HellSeagull <HellSeagull@users.noreply.github.com>` (repo config), never with personal paths, links or emails.
