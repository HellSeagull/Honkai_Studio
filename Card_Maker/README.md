# Card Maker (Honkai Studio)

Honkai: Star Rail character card generator, now a mode of **Honkai Studio**. Works offline. HoYoLAB is
only used, when available, to import your own characters.

## Start

Open **Honkai Studio** (Start menu, taskbar, or `..\Honkai Studio.bat`), click the icon at the top left and pick
**Card Maker**; or start it straight on this page with `..\Honkai Studio.bat --cards`. The app opens in the mode
you used last. No server, no browser: the page is drawn by Python (`cardmaker/`), in the same style as the
Video Maker and BG Remover.

The old web version (`web/`, `app/`, `server.ps1`, `start.bat`) still works but is no longer needed; its Start
menu shortcuts were removed. Edge may still list its installed "Card Maker HSR" app (remove it from
edge://apps if you like). You can delete those files once you are happy with the new page.

## Use

- **My HoYoLAB** (yellow pill, top right): all characters of your own account, from HoYoLAB Battle Chronicle (not just
  the 8 of the showcase). One-time setup: run `set-hoyolab-login.bat` and paste the `ltoken_v2`, `ltuid_v2` and
  `ltmid_v2` cookies of hoyolab.com (F12 > Application > Cookies). They are stored in `secrets/hoyolab.dat`, encrypted
  with Windows DPAPI (only your Windows account can read them). Run it again when HoYoLAB says the login expired;
  delete the file to remove the login. Each fetch is saved to `saves/hoyolab/<uid>.json` and reused if HoYoLAB is
  unreachable. The card shows the game's own final stats until you edit the build (then they are recomputed).
- The roster strip above the preview shows the loaded account: click a face, or **← →**, to switch character.
- **Open…**: saved HoYoLAB fetches, Enka showcases saved before the Enka import was removed (`saves/enka/`), your
  saved builds (✕ deletes one), **Load JSON** (a build file or an Enka JSON) and **Save JSON**.
- **New build**: make a card by hand: pick the character, level, eidolon, skills, traces, light cone, then each relic
  (set, main stat, level, substats). The substat value fills in from the roll count; type the game's exact value to
  override it. Every imported build can be edited the same way (tabs **Character / Light cone / Relics / Card**).
- **Save build** (Ctrl+S) stores it in `saves/builds/`.
- **Card** tab: style "Showcase" (1500×616, art strip, eidolons, skill/trace tree, light cone, stats, relic column) or
  "Default"; export size (2×, 1440p = 2560 px, 4K = 3840 px); player name/UID, subtitle, roll counts, game text
  language. Drag the art in the preview to move it, mouse wheel over it to zoom.
- **Export PNG** (Ctrl+E) writes `output/<character>-card.png` (`-2`, `-3`… if it exists). The 📁 button at the top right
  picks another folder, the round button next to Export opens it. **Exports** (left bar) shows what was made: click one
  to open it.
- The last build, its account and the settings are remembered in `user_settings.json`.

## Data (all local)

- `data/StarRailRes/`: game data and images from [Mar-7th/StarRailRes](https://github.com/Mar-7th/StarRailRes), only
  the folders the card uses (`index_new/en`, `index_new/fr`, icons, character and light cone art; about 760 MB).
  It is not in the Honkai Studio download: the first time you open Card Maker, its page offers a **Download**
  button and fetches it once (no git needed; progress shown, Cancel leaves nothing half-written). The files stay on
  this computer.
- `update-data.bat`: gets new characters/light cones/relics after a game update (only new or changed files are
  downloaded). Not needed otherwise. Older installs where `data/StarRailRes` is a git checkout keep using `git pull`.
  Same thing by hand: `..\.venv\Scripts\python -m cardmaker.download` from this folder.
- `data/enka-api-docs/` (older installs only): Enka's lookup tables and API docs, a backup the app doesn't read.
- Another game text language: add its code (cn cht de en es fr id jp kr pt ru th vi) as `index_new/<code>` to
  `FOLDERS` in `cardmaker/download.py` and to `LANGS` in `cardmaker/data.py`, then run `update-data.bat`
  (git checkout: `git sparse-checkout add index_new/<code>` inside `data/StarRailRes`).

## How stats are computed (`cardmaker/data.py`, ported from the web app's `calc.js`)

- Base HP/ATK/DEF = character + light cone (`base + step × (level − 1)` for their ascension).
- "Base SPD"-style bonuses add to the base; `%` bonuses multiply the base; flat bonuses add last.
- Light cone passive stats apply only when its path matches the character's.
- Relic main stat = `base + step × level`; substat = `base × rolls + step × extra steps`.
- Set bonuses: 2-piece and 4-piece stat bonuses (conditional battle effects are not counted, like
  in the game's character screen).
- Checked against Enka.Network on 7 characters, and against the game's own numbers from HoYoLAB
  on 79 characters (December 2026): 67 match exactly. Of the others, 9 are SPD off by 1–2 because
  HoYoLAB shows substats rounded, and 3 are unexplained elemental DMG / trace gaps (Misha, Serval,
  Dan Heng). HoYoLAB imports are not affected: they show the game's numbers.
- "Enhanced" characters have a second trace tree; the editor has a switch for it.

Not handled: Enka's `exRankList` (newer eidolon extras) and character skins.
