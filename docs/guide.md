# Honkai Studio: user guide

The full guide. The short version is the [README](../README.md); every page of the documentation is listed in the [docs index](README.md). What you need to run it: [requirements](requirements.md).

![The whole flow, Recordings to Done](images/flow.gif)

## The modes

One window for every Honkai tool. The icon at the **top left** opens the mode switcher. A new user sees the **Simple** list (Video Maker, This week, Settings); the other modes
are folded under **ADVANCED** (one click unfolds them, and it is remembered). If you already use the app, Advanced
starts unfolded. Folding only hides rows: the mode you are in always stays listed. While you are idle, the modes of the
list get ready in the background (Video Maker, Music Video and Library wait for your first visit: they read your
folders), so changing mode slides the new one in at once.
- **Video Maker** (Simple): Recordings → Card → Clips → Music → Render → Done (below).
- **BG Remover**: cuts a character out of its background, transparent PNG up to 4K ([`BG_Remover/README.md`](../BG_Remover/README.md)).
- **Card Maker**: Star Rail character cards from HoYoLAB or by hand ([`Card_Maker/README.md`](../Card_Maker/README.md)).
  The first time, its page downloads the Star Rail game data it needs (about 760 MB, once, from the public
  Mar-7th/StarRailRes project on GitHub; no git needed). After a game update, `Card_Maker\update-data.bat` gets the new
  characters.
- **Template Generator**: the Card step's page with **every** template (cards and thumbnails), nothing pre-filled. Same settings,
  presets, `descriptions.json` and `output\` as the GIMP program in `Template_Generator\` (still there: `Template Generator.bat`).
- **Music Video**: a song + a list of videos → a video cut on the beat, with a circle visualizer and lyrics. See [Music Video](#-music-video).
- **Library**: the pictures the cards use (characters, bosses, weapons, stigmata…), per game. See [Library](#library).
- **Score History**: your score on each boss, video after video, per preset. See [Score History](#-score-history).
- **Settings** (gear, under a line): the backdrop of every mode (see [Background](#background)), the interface **Language**, **Folders**, the
  **Recorder**'s hotkeys / games / detected screen and encoder, **Setup** (the first-run steps) and **Update** (the version,
  Import from a previous version: see [Updating](#updating)).
- **Also open**: the **Recorder** (`Recorder\`, tray app, Alt+F10 saves by default) stays its own program; the switcher starts it.

Very detailed descriptions (pixel sizes, shadow values, face ratios, OCR and phase details…) are in [`docs/`](README.md); each
section below ends with a "Details" link.

## Getting started in 10 minutes

You need the [requirements](requirements.md) (Windows, Python 3.12 or 3.13, ffmpeg for the Recorder). Nothing else is required: no GIMP, no game art,
no YouTube account.

1. **Install.** Download the zip from the [Releases](https://github.com/HellSeagull/Honkai_Studio/releases) page (or clone
   the repository). Right-click the zip › **Extract all…** somewhere you can write to (a `.bat` started from inside the zip
   can't install or save anything). Double-click **`Honkai Studio.bat`** in the extracted folder; if Windows warns that it
   came from the internet ("Windows protected your PC"), click **More info** › **Run anyway** (or, before extracting,
   right-click the zip › Properties › **Unblock**). The interface follows the Windows display language when there is a
   translation for it (English, Français), else English; **Settings › Language** picks one. The first run makes the `.venv`, installs the libraries (a few minutes, internet needed) and opens
   the window on **Setup** (five short steps, all pre-filled: your games, the Recorder's folder and hotkeys, your
   channel / intro / outro links, the music and video folders; ✕ skips, **Settings › Setup** brings it back). Later
   starts are instant and open the mode used last. Optional: `powershell -ExecutionPolicy Bypass -File tools\make_shortcut.ps1` adds
   **Honkai Studio** to the Start menu.
   ![The empty Video Maker window](images/step1-video-maker.png)
2. **First recording.** Install ffmpeg (`winget install Gyan.FFmpeg`), run `Recorder\setup.bat` once (Python environment and
   the **Honkai Recorder** shortcuts), then start **Honkai Recorder** from the Desktop or Start menu: a tray icon appears.
   Run the game **borderless / windowed fullscreen**, with English text (see above). **Alt+F9** starts / stops a recording,
   **Alt+F10** saves the last 2 minutes, **Alt+Shift+F10** switches the instant replay on / off. The NVIDIA overlay uses
   the same keys: change them in **Settings › Recorder** (click **Change…**, press the new keys; a warning shows keys the
   NVIDIA overlay or the Windows Game Bar use, or two actions sharing one). A running Recorder takes them within a few seconds. Clips go to `<output_dir>\<game exe>\`, by default
   `Videos\Honkai Recorder\<game exe>\`. Record each fight to its results screen.
   ![Settings › Recorder: hotkeys, screen and graphics card](images/step2-recorder-settings.png)
3. **Sort the takes.** In the tray menu choose **Open Recordings** (or pick **Video Maker** in Honkai Studio). The page
   reads each new take by itself (boss, score, team) and groups it per fight. Pick the game with the **Honkai Impact 3rd /
   Star Rail** pills at the top; a wrong reading: click the take you want instead, or uncheck it. Then click **Next: Card**.
   ![The Recordings page with takes sorted into columns](images/step3-recordings.png)
4. **First card.** The Card step opens with the template made for your mode already chosen (the **Starter** ones need no
   GIMP). Scores, boss names and cycles are filled from the recordings. Click an empty picture slot and pick a picture
   (**New picture…** / **Paste picture**, or one from the Library once you have filled it), or leave a slot empty: it shows
   a dark panel. Click **Generate** (a few seconds), look at the card, then **Make project**.
   ![The Card step on a starter template](images/step4-card.png)
5. **First video.** **Clips** shows the video in play order: the preset's intro and outro, the card, your clips; use **Add**
   (per section) to add your own intro / outro files, **▲ ▼** to reorder, **✕** to leave a clip out. **Next: Music** →
   **Pick…** a track (or **Add** a file), then **Auto mix** sets the volumes for you → **Next: Render** → **Render video**.
   A progress bar runs; the description `.txt` is written next to the video.
   ![The Render page](images/step5-render.png)
6. **Done.** The **Done** step offers **It's done · Clean up**: it moves the finished video and its `.txt` to your Videos
   folder and sends the used takes to the Recycle Bin (nothing is deleted for good).
   ![The Done step with its clean-up choices](images/step6-done.png)
7. **Upload (optional).** Uploading is up to you. The `.txt` next to the video holds the title (line 1), the description and
   the tags: copy them into YouTube Studio by hand, and **Copy tags** (Render and Done steps) puts the tags on the clipboard.
   The **Publish on YouTube** button needs a Google Cloud client secret first, a one-time 10-minute setup:
   [Publish on YouTube (optional)](#-publish-on-youtube-optional).

Not in the 10 minutes: your own `.xcf` templates (GIMP 3), the Library "From game" pictures, Music Video, Score History.

## Updating
A new version is a new zip: it goes into a **new folder**, and your things come over from the old one.

1. **Settings › Update** shows your version; **Newer releases on GitHub…** opens the Releases page in your browser (the app
   never checks the internet for updates by itself). Download the new zip and right-click it › **Extract all…** into a new
   folder (the zip's top folder is always `Honkai_Studio`, so extract it somewhere else than your current one).
   **Never extract it over your current folder**: it would replace the app files you edited in the app (see below).
2. Start `Honkai Studio.bat` in the new folder. Setup's first step offers **Updating? Import from a previous version…**;
   any time later it is **Settings › Update › Choose the previous Honkai Studio folder…**. Pick the old folder (the one with
   `Honkai Studio.bat`). The open modes save first, then the import runs:
   - **Copied**: your settings (`user_settings.json`, `studio.json`, `musicvideo.json`, `reminders.json`), score history
     (`history.json`), `checks.json`, the Recorder's settings (`Recorder\config.json`), the YouTube sign-in
     (`youtube\client_secret.json`, `token.json`), BG Remover and Card Maker settings, saves and downloads, your cards
     (`Template_Generator\output`), Library pictures (`games\<GAME>\pictures`), your own templates (`templates\<Name>`,
     `.xcf`), backdrops (`icons\backgrounds`), the phase library (`study\library`), the preset folders' projects and intro /
     outro music, and the downloaded tools (AI upscaler, cut-out models, AnimeStudio CLI). Rendered videos in a preset's
     `Output` folder stay in the old folder. Not copied: the Library's pictures from the game (`animestudio\work`): the
     first **Update from game** in the Library rebuilds them. The kept copies of deleted Library entries and looks
     (`library.deleted.json`, `filters.deleted.json`) are carried over; if the new folder has some already, the two lists
     are joined.
   - **Merged**: the app files you can edit in the app: `calendar.json` (This week), `rules.json` (cut and music rules),
     `Template_Generator\descriptions.json` (template texts, tags, the **Values**), `filters.json` (Looks), each game's
     `library.json` (Library entries) and `framing.json` (faces), and the starter templates' `template.json` (Template
     Editor). Your changes stay and the new version's additions come in (new entries, new presets, new texts). Releases
     after 1.1.0 carry the files they started from (`.release\base\`), so a value you never changed takes the new
     version's. From 1.1.0 or older (or a git clone), wherever the two differ yours wins; `rules.json` is merged only if you changed it in
     the app (`rules.json.bak` exists), and a starter `template.json` you may have changed keeps the new one and saves yours
     next to it as `template.previous.json` (rename it to `template.json` to get your design back).
   - Paths into the old folder in your settings and projects (the card folder, a project's rules file…) now point at the
     new folder. A file the new folder already had (you started it before importing) is kept as `<name>.before-import.json`
     (`-2`, `-3`… if you import again: a backup is never overwritten).
   - Picking the folder first measures the import: the number of files and their size, and the free space on the new
     folder's drive. With too little room (what it needs plus a margin) it refuses and says how much is needed and free.
     **Start the import** (bottom right) then copies; the page shows MB copied, the total and a rough time left.
     **Cancel the import** stops it between two files (the files copied stay; import again to finish: files already
     there are skipped). A full drive stops it with a "drive full" message. While it runs, Honkai Studio can't be closed,
     and from the moment it starts no mode saves anything until you restart.
   The report lists what was copied and merged (long lists show the first few files, then how many more), and
   **Now, by hand** lists what is left to do. Click **Restart Honkai Studio**: every mode then reads your things.
3. Quit the old folder's Recorder (right-click its tray icon › Quit), then run `Recorder\setup.bat` once in the new folder
   (its own Python environment, and its shortcuts, which point at the folder it ran from). If a second Recorder is started
   while one runs, its message names the folder of the running one (or says it may be the previous folder's copy). Round
   reminders with **Start with Windows** on move by themselves: the import (and every start of Honkai Studio) points the
   Windows startup entry at the new folder and says so once; a reminder watcher still running from the old folder is
   closed (watchers from this version on), or, for 1.2.0 and older, stops at the next sign-out. A Start-menu shortcut made
   with `tools\make_shortcut.ps1`: run it again from the new folder.

Nothing in the old folder is changed or deleted: it stays a complete backup. Delete it yourself once everything is there.

## Video Maker

Builds **intro + content clips + outro** with music, cutting each clip by rules picked from its file name and its preset (SUPERSTRING, MEMORIAL, STARWARD, ANOMALY, ODYSSEY).
- In the app: **Recordings** → **Make project** → **Clips** → **Music** → **Render** → **Done** (the pages below).
- Folder import: `intro*` → Intro, `outro*` → Outro, other videos (MKV, MP4…) → Content in name order, WAV/MP3 → Music. The preset comes from the folder name. Output: `<preset>.mp4` in the Windows Videos folder (its `.txt` next to it), overwritten without asking.
- You can also add, remove and reorder files by hand on the Clips page; the project is saved as a `.vmproj`.
- Without the window: `.venv\Scripts\python main.py <folder> [--preset ANOMALY] [-o out.mp4] [--dry-run]`

Start: **Honkai Studio** in the Start menu / taskbar, or double-click **Honkai Studio.bat**. It opens the mode used last;
`Honkai Studio.bat --video`, `--cutout [pictures…]`, `--cards` or `--musicvideo` picks one.

### 🎬 Recordings
Open it from the recorder's tray (**Open Recordings**, or double-click its icon), or `.venv\Scripts\pythonw main.py --video`. It shows the recorder's folder of a game (from `Recorder\config.json`): switch with the **Honkai Impact 3rd / Star Rail** pills at the top. 📁 picks another folder, F5 reads it again. The takes are on the left; Notices (what was picked, files not used) on the right.
- Every recording is read with the Windows OCR (about 5 s the first time, then cached): the boss, the score from the results screen, the team clips, the Star Rail mode.
- Each team / fight gets its **best take** (highest score, then the newest). The other takes are the small pictures under it: click one to use it, double-click to watch it. **+N more** opens all the takes of a fight. **Uncheck** a wrong take by clicking its ✓.
- The folder is **watched**: a new take is read as soon as the recorder has saved it.
- **Preset** (pills under the game pills): **Auto** uses the preset the takes are read as (shown next to it), or the folder's
  name when nothing is read; a gold dot marks the presets read in the folder. Click a preset to use it whatever the takes
  read: takes read as another preset are left out, takes read as none go with it. **Odyssey isn't read on screen**: its
  takes land in the Recorder's `StarRail.exe` folder with your other Star Rail takes, so pick **Odyssey** there. The choice
  holds until another folder is shown.
- **Make project** writes `<PRESET>\<card name>.vmproj` (intro, outro, music and settings from that preset's `<PRESET>.vmproj`, the card picture, the clips in order) and opens the Clips page. `main.py --identify FILE…` prints the same reading without the window.

Details (how scores, teams, cycles and modes are read): [docs/recordings-details.md](recordings-details.md).

### 🖼 Card step
Click **Card** in the left bar (or **Next: Card**). It is the Template Generator inside this window:
- **Tabs from the recordings**: the card of the run (and, for Hi3rd, its thumbnail). The starter templates (see [Cards without GIMP](#-cards-without-gimp-starter-pack)) are tabs too; with no `.xcf` the starter one is pre-selected.
- **Pictures from the Library, one column per slot.** Click the picture (or +) and pick in the grid. **New picture…** / **Paste picture** add one that isn't in the Library yet (a new character, a King, a logo, a boss): it is saved in the Library and placed by the renderer. Under each column: **Size**, **Across / Down**, **Flip**, **Look** pills; **Adjust** places a picture by hand and **Keep this** remembers it.
- Typed fields under each column (ATK, weather, difficulty, score…) and a row of values for the whole card. **Generate** turns yellow when nothing required (*) is empty. **Classic form** goes back to the old form for the template.
- Texts, scores and boss pictures are **pre-filled from the recordings**; everything else stays as on your last card.
- **Generate** renders the card (a few seconds without GIMP, ~20 s in GIMP) and writes the YouTube `.txt` next to it in `output\`. The picture opens over the app; click ✕, Escape or outside to close it. **View picture** shows the last one again. Then **Make project** uses this card.
- **GIMP is optional.** Without it the Card page says *GIMP not found: Fast renderer only* and starter / prepared templates still render. Your own `.xcf` templates are read by GIMP once, then rendered with Pillow ("Prepare now" in Output).
- A GIMP render can come out cut short when the GPU memory is full: the page warns, generate again.

Details (every column, look, face placement, sizes): [docs/card-details.md](card-details.md).

### 🎞 Clips, 🎵 Music and ▶ Render steps
- **Clips**: the video in play order (bar of the whole video, then Intro, Card, Content, Character cards, Outro). **Add** per section, **▲ ▼** reorder, **✕** takes a clip out (the file stays), double-click to watch. The ✎ round button edits the preset's **cut rules** in a sheet. **Next: Music**.
- **Music**: lanes show where each track plays. **Pick…** opens your music library (search, ▶ to listen, click to add), **Add** takes a file, **▲ ▼ ✕** and the repeat chip order it. **Auto mix** (yellow) sets Clip sound and Music volume by listening, turns ducking off and levels the video to −14 LUFS. The sound settings are on the right; everything saves at once. **Next: Render**.
- **Render**: the thumbnail, the video's length and the output file (**Change…**, **Open folder**, **Write description**, **Copy tags**); on the right resolution and codec, fps, quality, fade, **Videos fill the frame**. **Render video** works in the background (the round ✕ cancels), writes the `.txt`, then goes to **Done**. Rendering again over an existing video first moves the old one (and its `.txt`) to the Recycle Bin. On a drive without a Recycle Bin (USB stick, network share) it asks: render to a new numbered file (`<name> (2).mp4`, which becomes the project's output) or replace the old one for good. A test file listed in `checks.json` is never replaced: the render goes to a numbered file.

Details: [docs/video-details.md](video-details.md). Cut rules, music rules, codec and the description text: [Rules and description](#rules-and-description).

### Background
**Settings** (gear in the switcher) sets the backdrop of every mode: **Choose picture…** or **Paste from clipboard** (Ctrl+V).
A picture smaller than the screen is enlarged with the AI upscaler (Real-ESRGAN anime, from `Template_Generator\tools\realesrgan`),
then fitted to cover it, and saved as `icons\background.jpg`. **Brightness of the picture** (35–75 %, default 55 %, the old look was
72 %) is kept in `studio.json`. Every picture used is kept in `icons\backgrounds\` and shown under **Used before** (click to use it
again). **No picture** uses the violet night sky (Video Maker: a frame of the best fight in your recordings).

### Settings › Folders, Presets, Recorder, Setup, Update
- **Language**: the language of the app's pages, buttons and messages (English, Français, any `lang/*.json`). **Automatic**
  follows the Windows display language when there is a translation for it. A change shows at once; your own titles,
  descriptions and tags are never translated. Saved as `"language"` in `user_settings.json`.
- **Folders**: every folder the app saves into or reads (recordings, cards, renders, finished videos, music library,
  cut-outs, Star Rail cards, the game folders, GIMP 3): **Change…**, **Open**, **Default**.
- **Presets**: each preset's video title, Short title, second line, tags and timecode lines, with a live preview
  (sample card names, this week's values) and the placeholders it can use, plus the **server tag** (`{server_tag}`:
  `[EU]`, `[NA]`… or none). `rules.json` keeps the defaults; your texts go to `user_settings.json` (`preset_texts`,
  `server`), so a new version doesn't overwrite them; they come over with [Updating](#updating) › Import. **Default** puts a text back. Details:
  [Rules and description](description-and-rules.md#your-own-titles-tags-and-server-tag).
- **Recorder**: its three hotkeys (click **Change…** and press the keys: key codes, so an AZERTY number row works;
  warnings for the NVIDIA overlay's / Windows Game Bar's keys and duplicates; saved in `Recorder\config.json`, a running
  Recorder takes them within a few seconds), the games it follows, the screen size and encoder it detected, and
  **Start the Recorder** when it isn't running.
- **Update**: the version, **Newer releases on GitHub…** (opens the Releases page), how to update and **Import from a
  previous version**: see [Updating](#updating).
- **Setup**: the first-run steps (games, Recorder, links, folders). Shown by itself on a first run only: when
  `studio.json` has no `"setup_done"` and `user_settings.json` holds nothing you set yet; Start or ✕ writes `"setup_done"`.
  Links go to `user_settings.json` `channel_url` / `intro_url` / `outro_url` (a preset's own `intro_url` / `outro_url`
  in `rules.json` still wins), the games to `games` and the Recorder's `game_process`.

### ✅ Done step
Click **Done** once the video is rendered. It finds the project of the chosen takes and its rendered video; click the picture to watch it.
**It's done · Clean up** asks for confirmation, then does what is ticked:
- **Move the video and its description** to your Videos folder (`finished_folder` in `user_settings.json` to change it), named after the YouTube title.
- **Takes used**, **Other takes of this run** and (unticked) **Files not recognised** go to the **Recycle Bin**. Nothing is deleted for good. The card, its description, the `.vmproj`, preset folders (`Output` included) and the test recordings of `checks.json` are always kept.
- The scores go into the [Score History](#-score-history); a score above your best shows **★ New best**.
- **Make a Short**: a vertical 1080×1920 Short from the end of the best fight (45 s by default). **Publish Short** uploads it like the video. For Memorial Arena, Starward and Anomaly the preset can make **one Short per fight**, each editable (✎) and remade (**Remake**).
- SUPERSTRING: **Label the fight in Study first** opens [Phase Study](#-phase-study) on the take before it goes to the Recycle Bin.

Details (Shorts titles, editing, past renders): [docs/video-details.md](video-details.md#done-step-after-the-render).

## ▶ Publish on YouTube (optional)

**You can skip this part.** After a render, the `.txt` next to the video has everything for an upload by hand: the title (line 1), the description and, after `===== TAGS … =====`, the tags (**Copy tags** puts them on the clipboard). The **Publish on YouTube** button is a convenience: it needs the Google Cloud client secret below (one-time setup, about 10 minutes).

On the Done step, **Publish on YouTube** under the finished video opens a window filled from its `.txt`: title (line 1), description, tags (the TAGS
section), the card as thumbnail (**Change…** for another picture), visibility, an optional time to go public (pick the day in a month grid and the time with ‹ ›, or one click: **Now**, **Today / Tomorrow / Saturday** at the hour you
used last time, 18:00 at first), and the playlist (remembered
per preset). **Upload** asks once more, then uploads in the background: a bar under the video shows the percentage, MB sent, speed and time
left, and **Cancel** stops it within a few seconds, closes the upload on YouTube's side and deletes the unfinished video YouTube already
made for it (only that one: same title, created after the upload started); if it can't be found, Notices says so and you delete it
in Studio → Content. If the upload fails (network down after its retries), the app does the same cleanup; when it can't, Notices
says a partial video may be left in Studio → Content. `<video>.youtube.json` is written as soon as YouTube has the video, before
the thumbnail and the playlist: if one of those two steps fails, the video counts as uploaded and Notices lists what is missing
(set the thumbnail / playlist in Studio). Publish on a video that is already up says so and shows its link. Each upload is logged in `youtube/upload.log` (what YouTube confirmed, when). Afterwards the button
opens the video in YouTube Studio. A video is never uploaded twice (`<video>.youtube.json` keeps the link, and moves with the video on Clean up).
The video and each Short are published on their own (each file has its own `.youtube.json`): a Short can go up before the video, after it or without it. One upload runs at a time: **Publish** pressed during an upload (the Shorts stay on a row under its bar) queues that file, shown with a clock; it starts when the current upload ends (a cancelled one too), and a click on it takes it out of the queue.
Videos uploaded from a personal Google project **stay private** until you switch them in YouTube Studio (Google lifts this only after an
audit of the project). About 6 uploads a day fit in the free allowance.

**One-time setup** (about 10 minutes, signed in with the Google account of the channel):
1. Create a project: https://console.cloud.google.com/projectcreate (name: Video Maker).
2. Turn on the YouTube API for it: https://console.cloud.google.com/apis/library/youtube.googleapis.com → **Enable**.
3. Sign-in screen: https://console.cloud.google.com/auth/overview → **Get started**: app name Video Maker, your e-mail, audience
   **External**, your e-mail again → Create.
4. Audience: https://console.cloud.google.com/auth/audience → **Test users → + Add users** → the channel's Gmail. (Publish app would
   need a home page and a privacy policy page; without it you sign in again about once a week, the Publish window opens the tab itself.)
5. Client: https://console.cloud.google.com/auth/clients → **Create client** → type **Desktop app**, name Video Maker → Create →
   **Download JSON**, saved as `Honkai_Studio\youtube\client_secret.json`.
6. First Publish: a browser tab asks you to sign in. Choose the channel's account. Google shows "Google hasn't verified this app"
   (it is your own app): **Advanced → Go to Video Maker** → **Continue**. The sign-in is kept in `youtube\token.json`: keep that file private
   (it lets the app post on your channel); delete it to sign out.
7. Custom thumbnails need a verified channel: https://www.youtube.com/verify (once, by phone).

## Rules and description
- All cuts, music and descriptions are in **`rules.json`**: edit them with ✎ on the Clips / Music pages, or in any editor. Settings files (rules.json, user_settings.json, the recorder's config, `descriptions.json`) are **watched**: a change is used within a second. Order checked: `name_rules` (cuts in the file name, e.g. `boss_cut5-15.mkv`), the preset's `rules`, `fallback_rules` (full clip).
- **Codec**: default **av1-gpu, CRF 23** (RTX 40 or newer; otherwise x264 by itself). AV1 plays on YouTube, VLC, Chrome / Edge and Windows 11, but doesn't open in old editors: pick `x264` then.
- **YouTube description**: every render writes `<output>.txt` (title, card text, intro / outro / music links, timecodes, hashtags, then the **tags**). Your own links (`channel_url`, `intro_url`, `outro_url`) go in `user_settings.json`.
- **Phases**: SUPERSTRING gets one timecode per fight phase; MEMORIAL, STARWARD, ANOMALY and ODYSSEY one per content clip.

Details (rule fields, music rules, title templates, tags, team lines): [docs/description-and-rules.md](description-and-rules.md).

## 🔍 Phase Study
A mode (also opened from the Done step) that finds the phases of a SUPERSTRING recording (Phase 1, Transition, Phase 2, Mobs…) and learns from every video you label: open a video, press a phase's number to name the part under the playhead (AZERTY works), **Use detected** to accept the detection, **Save to library** (Ctrl+S). `main.py --phases video.mkv -p SUPERSTRING` prints the phases without the window.

Details (HUD reading, boss dots, stage counter, detection, library): [docs/phase-study.md](phase-study.md).

## 🎵 Music Video
A song and some videos become one video: the cuts land on the song's beats, a circle visualizer pulses around your logo, and the lyrics are shown with the sung word lit. Steps (left bar): **Song** → **Videos** → **Lyrics** (LRCLIB, or paste them and **Tap along**) → **Plan** (the cuts; **Swap**, **Lock**, **Shuffle**) → **Look** (visualizer, logo, lyrics, video) → **Render** (saved under `Music Video\` in the render folder, never overwritten). A 4-minute song at 1080p60 takes about 6–7 minutes.

Details of every step and slider: [docs/music-video.md](music-video.md).

## 📈 Score History
**Score History** in the mode switcher. Every video finished on the Done step (**It's done · Clean up**) adds a line to
`history.json` at the root (yours, not shared): date, preset, title, each fight's boss and score (or cycles), the total and the
YouTube link once published. The left bar lists the presets; the page shows each boss with its best and last score and a small chart
of every run (gold dot: the best), and the latest videos on the right. It follows the file: no reload needed.

## 🗓 This week
**This week** in the mode switcher. Per game (left bar), each recurring content with the time left until its round ends or resets, the end date in your local time, and whether a video of it is done for the current round (✓ + its title, from `history.json`). The rounds come from `calendar.json`; change them with **Edit calendar** (weekday + time pickers, a month grid; the shipped times are guesses marked **check the time**). **THIS PATCH** shows the patch on and suggests the version / week / round / King from the shared `Template_Generator\games\<GAME>\gamedata.json` (**Use suggestions**: one click, never by itself; the Template Generator values row has the same gold **Use** chip). **New-round reminders** open a panel when a round has been open for 30 minutes; **Start with Windows** adds a small background watcher (in your sign-in Run key, no admin rights; Task Manager lists it as *Honkai Studio reminders*) so you are reminded even when Honkai Studio is closed. Saving the calendar with Start with Windows on also moves the startup entry to this folder if it pointed at another one (an older copy of Honkai Studio).

Details (calendar format, reminders): [docs/this-week.md](this-week.md).

## Checking a change
There is no test suite. `.venv\Scripts\python tools\check.py` compiles every `.py`, then reads your test files again and lists what
reads differently from last time. The test files are listed in `checks.json` (made on the first run; yours, not shared):
`"identify"` = recordings (files or folders), `"charsheet"` = character cards. `--save` keeps the current readings as the expected ones.
Recordings listed there are never sent to the Recycle Bin by the Done step.

## Library
One picture library per game: `Template_Generator\games\<GAME>\library.json` lists the entries, their pictures are in `pictures\<kind>\<style>\`. The list comes **pre-filled** (about 230 Hi3rd and 50 Star Rail characters, bosses, weapons, stigmata… with their names, short names, other names and tags), but **no picture ships** with the app (no game art): their tiles stay empty (just the name) until you add a picture, while recordings, titles and tags already use their names. The Library mode shows one tab per kind and a grid of entries (search box at the top). Click an entry to rename it, set its type and (Hi3rd) default weapon and stigmata (a character / boss also its other names, hashtags and YouTube tags: a **new character** in one place, see [docs/library.md](library.md#a-new-character)), sort its pictures (**Make default**, **Own entry**, **Recycle picture**), **Add picture…** (or Ctrl+V), or **Merge into…** another entry. Every change is saved at once; nothing is deleted for good (pictures go to the Recycle Bin).

**From game** (Hi3rd and Star Rail): **Update from game** extracts the pictures of your own install with the AnimeStudio CLI (downloaded once, pinned and checked by SHA-256), names and sorts them (a few minutes, **Cancel** keeps the old ones). Then pick a picture and **Add to <entry>**, **Add to…** or **New entry**: pictures are copied, the game folders are never changed. Folders are found automatically; **Settings › Folders** changes them.

Details (styles, titles, folders, command line, staging library): [docs/library.md](library.md).

## 🧩 Cards without GIMP (starter pack)

No GIMP, no `.xcf` and no game art? Cards still work out of the box. `Template_Generator\templates\` ships a starter
template for each mode, drawn only with shapes, gradients, frosted panels and Windows fonts (Bahnschrift), rendered with
Pillow:

| Template | Mode | Picture slots | Texts | Saved as |
|---|---|---|---|---|
| Starter Superstring | Superstring (Hi3rd) | 3 valkyries, boss, Astral Op | names, ranks, boss name, weather, difficulty, score | `<difficulty>_<boss>_<weather>_<score>.png` |
| Starter Memorial | Memorial Arena (Hi3rd) | per fight: 3 valkyries, Astral Op, boss | names, ranks, boss name and rank, score | `<boss>_<score>_…` (3 fights) |
| Starter Starward | Starward (Star Rail) | game mode badge, 3 characters, 3 bosses | game mode, title, per fight score and cost | `<mode>_Starward_<n>.png` + `.jpg` |
| Starter Anomaly | Anomaly (Star Rail) | 3 splash arts, King | title, version / week, King, cycles | `Anomaly Arbitration_<ISO week>.png` + `.jpg` |
| Starter Odyssey | Odyssey (Star Rail 5.0) | per team: 4 characters (up to 6 teams) | difficulty (1–4: 2 / 3 / 4 / 6 team rows shown), title, version (at the top of the page), per team name and score (beside the team's title), per character name (filled from the picked character), Eidolon (E0–E6 pills), picture cut around the face | `Odyssey_Difficulty <n>.png` + `.jpg` |
| Starter Thumbnail | YouTube thumbnail, 1280×720 (Hi3rd) | character, boss | rank, score, boss / difficulty | `Thumbnail_<boss>_<n>.jpg` |

They are pre-filled like the GIMP ones: scores, boss names, cycles and the game mode from the recordings, the version /
week / King from `descriptions.json`, and a boss picture when the Library has an entry of that name. An empty slot shows
a dark panel with a faint label, so a card made before you have any pictures still looks finished.

**Fill the Library with your own pictures** (Library mode, no `.xcf` needed):
- **New** (+) in the kind's tab (Characters, Bosses, Splash art…) makes an entry: type its name;
- **Add picture…** or **Ctrl+V** (a picture copied from a browser or a screenshot tool) adds it to the entry;
- or straight from the Card page: click an empty slot, then **New picture…** / **Paste picture**;
- **From game** (Hi3rd and Star Rail): the pictures of your installed game, see
  [Pictures from the game](library.md#pictures-from-the-game-hi3rd-and-star-rail).

**Customise them** in the **Template Editor** mode: move and resize boxes, change fonts and colours, the shapes'
colour, corners and frosting (**Used for** picks the mode whose Card step uses the template). The starter templates are
plain `template.json` files (format: [docs/template-format.md](template-format.md)); `git checkout` brings one back.

## 🧩 Templates without GIMP

A template can also be a folder `Template_Generator\templates\<Name>\` with a `template.json` and its pictures: no
`.xcf`, no code. It shows up as a tab of the Card page after the GIMP templates, with one column per picture slot
(Library picker, New picture… / Paste picture, Size / Across / Down / Flip / Look pills) and its texts under their
column or in the row under the columns. **Generate** renders it with Pillow in a few seconds, names it from its
`output.name` pattern (`{title_text}_{date}`…) and, with `"description": true`, writes the YouTube `.txt` like the
others. The format is in [docs/template-format.md](template-format.md); `Example_Three` is a sample (three
characters with name and score, a title, a logo; its pictures are drawn, no game art). Your own template folders
are kept out of git (they hold game art). Draw them in the **Template Editor** mode below.

## ✏️ Template Editor
Draws the templates above without GIMP. Left: your templates, **+ New template** and the layers; middle: the card as Generate makes it; right: the selected layer's settings. Click a box to select it, drag to move, drag a corner to resize (it snaps; hold Alt not to), arrows nudge. **+ Picture slot**, **+ Text** and **+ Image…** add layers. Every change is saved to `template.json` at once; **Undo** / Ctrl+Z goes back.

## 🎨 Looks
The filters given to pictures put into a card (characters, bosses, the King, logos) and the looks made of them, in `Template_Generator\filters.json`: **+ New look**, **+ New filter**, a live preview on a Library picture. A look = colour filters then shadows / glows / outlines.

Details of both modes: [docs/editor-and-looks.md](editor-and-looks.md).

## Look
- Colours: top of `videomaker\theme.py` (same night/violet/gold palette as the Template Generator).
- Icon: `.venv\Scripts\python tools\make_icon.py <picture.png>` writes `icons\video_maker.ico`, used by every window and the taskbar.
- Shortcut: `powershell -ExecutionPolicy Bypass -File tools\make_shortcut.ps1` creates **Honkai Studio.lnk** here and in the Start menu (pin either one to the taskbar; `-Icon some.ico` uses your own icon). Run it again if the folder moves.

## Keyboard
On the painted pages, **Tab** / **Shift+Tab** move a yellow ring through the buttons and **Enter** / **Space** press the
one it is on. With no ring, **Enter** presses the page's yellow button (Make project, Next…), except when it would
replace or recycle files or start a long job (Render video over an existing render, Generate over a same-name card,
Clean up, Start the import): those need a click, or Tab to them first. While Settings is busy (an import), the
keyboard reaches only what the mouse can (Cancel). In a text field, Tab and Enter keep their usual meaning.

## When something goes wrong
Errors are written to `logs\honkai_studio.log` in the Honkai Studio folder (a log over 1 MB becomes `.log.1` at the next
start). It may hold **full paths** (your Windows user name, folder and file names): read it and remove what you don't
want public before you attach it to a GitHub issue.

## Contributing and licence
See [CONTRIBUTING.md](../CONTRIBUTING.md). Honkai Studio is released under the [MIT licence](../LICENSE); third-party
credits (including the nagadomi animeface cascade) and the game-content disclaimer are in
[THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
