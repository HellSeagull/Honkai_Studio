# Rules, description (.txt), codec and music rules

How a video is cut and described: card and character-card sections, codec and file size, the YouTube description and tags, `rules.json` fields and music rules. The short version is in the [user guide](guide.md#rules-and-description).

## Card and character cards
- An image (PNG/JPG) in the recording folder goes to **Card** and shows between the intro and the content. A preset can also set a fixed `"card_image"`, used when the folder has none.
- How long it shows: a rule with `"section": "card", "duration": X`. Music over it: `during` with `card`, e.g. `"intro+card"` or `"card+content"`.

## Character cards (before the outro)
- **Character cards** list in the window: images shown one after the other after the content, before the outro (STARWARD, ANOMALY). Add them with **Add…** and order them with ▲▼. A `Characters` subfolder of the recording folder also fills the list.
- How long each one shows: a rule with `"section": "characters", "duration": 4`.
- Music over them: a music rule with `"during": "characters"`. In STARWARD and ANOMALY, a track whose name starts with `characters` plays there. Change its `match` to your track's name, and use `"repeat": "fill"` if the track is shorter than the cards.
- The description gets a `Characters` line. Its label is `"characters"` in the preset's description block.

## Codec (file size)
- Default: **av1-gpu, CRF 23**. It encodes AV1 on the NVIDIA GPU (RTX 40 series or newer), using the same CRF number translated to NVENC's scale. On SUPERSTRING (2:29 at 1440p60) it made **192 MB in 31 s**, compared with x264's 353 MB in 57 s, and scored slightly better on VMAF (86.6 vs 84.9). Without a supported GPU it switches to x264 automatically.
  - AV1 plays on YouTube, VLC, Chrome/Edge and Windows 11 (AV1 Video Extension, preinstalled). It does **not** open in Vegas Pro 14 or on very old phones and TVs. Use `x264` if the file has to go back into an editor.
- For comparison, Vegas's "Internet HD 1440p" template (MainConcept AVC, 12 Mb/s average) is about the same size as av1-gpu but clearly lower quality: VMAF 74.
- **Quality CRF** is the main size control: higher = smaller file, lower quality. On 1440p60 gameplay, CRF 23 is about 30% smaller than CRF 20. For YouTube, a bigger file only costs upload time, since YouTube re-encodes it anyway (a higher-bitrate upload comes out a bit cleaner).
- **Codec** `x264` plays everywhere. `x265` (HEVC) is only about 15–20% smaller than x264 at the same CRF on this kind of footage, and renders about 8× slower.
- A preset can set these in rules.json: `"settings": { "codec": "av1-gpu", "crf": 23 }`.

## YouTube description (.txt)
- Every render also writes `<output>.txt` next to the video (`SUPERSTRING.mp4` → `SUPERSTRING.txt`). **📝 Write description** writes it without rendering. In order:
  1. The title, built from the card image's name split by `_`.
  2. `"subtitle"` (optional second line; not needed now that the Template Generator writes the header line, e.g. `Honkai Impact 3rd Superstring Dimension 592D Week 7 v9.1`).
  3. The card's `.txt`: the file with the same name next to the card image (Template Generator output): header line, team lines `HLE S2 | FDD S2 | …`, channel link…
  4. `Intro:` link (`"intro_url"`), `Music:` one YouTube link per song, `Outro:` link (`"outro_url"`). A preset can set its own
     `intro_url` / `outro_url` in `rules.json`; otherwise the ones in `user_settings.json` are used. Your own links live there
     (not in the shared files), together with `"channel_url"`, which fills `{channel}` in the Template Generator's description layouts
     (a line holding `{channel}` is left out when it is not set):
     `"channel_url": "https://www.youtube.com/channel/…", "intro_url": "https://www.youtube.com/watch?v=…", "outro_url": "…"`
  5. The timecodes. When the card's `.txt` has a chapters block (Memorial Arena, Starward, Anomaly: `0:00 - Intro`, `?:?? - Team 1: …`), each `?:??` is filled with the start of its video segment, in order: intro, card, each content clip, the character cards, outro (intro and card share the first line when the chapters have one line less, as in Memorial Arena). Otherwise (SUPERSTRING) the Video Maker writes its own: intro+card, content or its phases, outro. If the counts don't match, the lines left over stay `?:??` and the status bar says so.
  6. The card's hashtags.
  7. After a `===== TAGS … =====` line: the video's **YouTube tags** for the Tags box (don't paste this part into the description). **🏷 Copy tags** puts them on the clipboard without writing anything.
- **YouTube tags** (max 500 characters, counted like YouTube does; over that, the other names go first, then the characters/bosses):
  1. The preset's fixed `"tags"` (placeholders work: SUPERSTRING's `{2}` = the boss of the card name, ANOMALY's `{king}` `{cycle}` `HSR {version}`), plus STARWARD's `"mode_tags"` for the mode in the card name (`Pure Fiction, PF`…). ANOMALY's Knights aren't in the card's `.txt`: its tags hold `{knights}`, this rotation's Knights from `Template_Generator\games\HSR\gamedata.json` `"values"` (in fight order; the Recordings window orders the fights by it, the King last). A list placeholder gives one tag per name.
  2. Every character and boss of the video, from the card's team and `►` fight lines and the character cards, matched with the Template Generator's entries (`"tags_game"`: HI3 for SUPERSTRING/MEMORIAL).
  3. Their other names, from `"tag_names"` in each game's `Template_Generator\games\<GAME>\gamedata.json` (`"Acheron": "Acheron, Raiden Mei"`, `"FoV": "Fu Hua, Garuda, Fenghuang of Vicissitude, FoV"`), with yours over them (Library › a character › **YouTube tags**, saved in `user_settings.json` `"game_data"`). A character without one gets its name, label and key; a name shared by several battlesuits (`Mei`, `Kiana`) is tagged as written. A name in the Library's **Other names** (or gamedata `"aliases"`) finds its character too. An old `"tag_names"` block in rules.json is still read (under yours).
- **STARWARD / ANOMALY teams** (`"team_size": 4`): the character cards make the teams, 4 cards each in list order. Each chapter line with `►` gets the next full team (`Knight 1 ► Acheron, Cipher, Robin, Gallagher - 0 Cycle`); in ANOMALY, with fewer than 16 cards the King keeps `...`. The cards' hashtags are added to the hashtags, each once. A card's character is the longest start of its name that is an HSR character in the Template Generator's `descriptions.json` (`SW 999` → SW999, `Yao Guang`), using its name/label and tags there; otherwise the first part split by `_`, or the first word (`Acheron_Eagle.png`, `Rin DPS.png` → Acheron, Rin). Set the labels and tags in the Template Generator's YouTube page.
- **STARWARD title**, one per mode (chosen by the card's name, `Memory of Chaos_Starward_1`): `Pure Fiction Starward 4.7 Week 4 | Acheron, Cyrene, Aha | 120000 pts | Honkai Star Rail 4.7` (Apocalyptic Shadow the same), `MoC 12 Starward 4.7 Week 6 | Himeko, SW999, Phainon | 0 Cycles | Honkai Star Rail`. `{version}`/`{week}` are the Template Generator's HSR values (top of its YouTube page), `{mains}` the characters on the thumbnail, `{total}`/`{cycles}` the sum of the chapters' scores.
- **ANOMALY title**: `Anomaly Arbitration : King Asat Pramad | Platinum 0 Cycle | Honkai Star Rail v4.7`, with the King, cycle and version from the Template Generator's HSR values.
- **ODYSSEY** (Star Rail 5.0, 8 / 12 / 16 / 24 characters): `"team_size": 4` as above, and `"teams_by_difficulty": {"1": 2, "2": 3, "3": 4, "4": 6}`. `{difficulty}` (title, tags) is the difficulty whose team count the character cards make (24 cards → 6 teams → 4), else the card's team line (one line per team). Title: `Odyssey : Difficulty 4 | Honkai Star Rail v5.0`. The recordings aren't read on screen yet: pick **Odyssey** in the Recordings page's Preset picker (needed in the
Recorder's `StarRail.exe` folder), or keep them in a folder whose name holds ODYSSEY (Auto then picks it).
- The Template Generator's team line under the header (`Khaslana | SW999 | Castorice`) is replaced by one line per team from the character cards, each name with its **Eidolon and Superimposition** in front, read from the card picture: `32 Acheron | 01 Ashveil | 00 Mortenax | 00 Tribbie` (`22 Acheron` = E2 S2). The chapter lines keep plain names. E = lit Eidolon icons under the name; S = the Roman numeral next to the light cone, counted only for a 5★ light cone (yellow stars on its picture), otherwise 0 (`21 Firefly`, `10 RM`). A picture that isn't a character sheet gets no number. Cards from the **Card Maker** (`Card_Maker`, "Showcase" style, any PNG size) are recognised by their shape (1500 × 616) and read with their own layout: lit Eidolon circles in the column right of the art, the numeral on the gold badge left of `Lv. 80`, the ★ row on the light cone picture. Its default file name `acheron-card.png` works; rename the cards whose tag isn't a Template Generator key (`tohsakarin-card.png` → `Rin.png`).
- Templates are in each preset's `"description"` block in rules.json (your own: **Settings › Presets**, below), e.g. SUPERSTRING `595D_Deliverance Kevin_BLEED_755.png` with the server tag EU → `[EU] Nirvana 595D - Deliverance Kevin - Bleed 755 Pts | Honkai Impact 3rd 9.1`.
- **MEMORIAL title**: `[MA EX] SSS Kalpas 47904 | SSS Heimdall 39960 | SS Yae Kasumi 31840 | Honkai Impact 3rd 9.1 Week 8`. Each
  fight is `{rankN} {bossN} {scoreN}`: the card's **Boss rank**, the boss list's short name (the typed name when it is a boss entry
  itself, like `Yae Kasumi`, else the boss picture's entry: `SSS Kalpas` → Kalpas, so the game's long `Flame-Chasers: Kalpas` stays on
  the card only; set a boss's `"label"` in `descriptions.json` to change it) and the score. The week is the Card page's **Round**
  (`{round}`). They come from `<card>.card.json`, written with the card's `.txt` (Generate, or a change in the Version / Round boxes).
  A card without one: the short names from its file name, no rank, the game's current values. The per-fight Shorts use `{rank}` `{short}`.
- `{version}` `{round}` `{week}`… are always the Card page's values (Version / Round boxes = the Template Generator's `"Values"` of the
  preset's `"game"`, or its `"tags_game"`). `"description_vars"` at the top of rules.json are only a fallback for a value neither has.
- With `"phases": true` in the description block (SUPERSTRING), the content line becomes one line per fight phase, already shifted to final-video time (intro + card + the content trim):
  `0:08 - Phase 1`, `1:11 - Transition`, `1:31 - Phase 2`. The phases come from the study library below; a clip that was never studied is detected from it (scanning takes ~15 s per 2–3 min of recording the first time).
  A fight with one phase only gets the boss's name instead of `Phase 1`: `"lone_phase": "{2}"` (the card name's 2nd part).
- MEMORIAL, STARWARD, ANOMALY and ODYSSEY have no phase lines: with `"each_content": true`, each timecode is the start of one content clip (labelled by its `{pair}` from the card name; ODYSSEY: `Fight {n}`).

### Your own titles, tags and server tag
- **Settings › Presets** edits, per preset: the video title (one per card mode when the preset has several, like STARWARD's
  `Memory of Chaos` / other modes), the per-fight Short title, the second line (`"subtitle"`), the fixed tags and the
  timecode lines (`"intro"`, `"content"`, `"characters"`, `"outro"`). The preview fills them as you type, with the preset's
  `"sample_cards"` (card names in rules.json; a card of that name in your card folder is used for real, with its ranks and
  team line) and this week's values; it lists every placeholder with its value and counts YouTube's limits (100 / 500).
- Where it is saved: `rules.json` holds the shipped defaults (tracked). What you type goes to `user_settings.json` (local, never
  committed), laid over rules.json wherever a preset is read (`PresetBook.description` / `.short`), so a `git pull` that changes
  rules.json never conflicts with your texts:
  `"preset_texts": {"SUPERSTRING": {"description": {"title": "…", "tags": "…"}, "short": {"title": "…"}}}`.
  A per-mode title is merged mode by mode. A text typed back to the default, emptied, or reset with **Default** is removed
  (rules.json's is used again). No `preset_texts` = rules.json exactly. Both files are watched: an edit in an editor shows at once.
- **Server tag**: `{server_tag}` in a title = `[<server>]` from `user_settings.json` `"server"` (Settings › Presets or Setup ›
  Channel: EU, NA, Asia, SEA, JP, KR, TW/HK/MO, or none). With none it is empty and the title has no double space
  (`Nirvana 595D - …`). SUPERSTRING's title starts with it.

## Rules
All in **rules.json**: edit them with ✎ on the Clips / Music pages, or in any editor. Settings files (rules.json, user_settings.json,
the recorder's config, the Template Generator's descriptions.json) are **watched**: a change is used within a second, no reload
button. A file that can't be read is reported in Notices and the last good version stays in use. The order they're checked in:
1. `name_rules`: cuts written in the file name, e.g. `boss_cut5-15.mkv` keeps 5s to 15s, `clip_10s.mkv` keeps the first 10s.
2. The preset's `rules`.
3. `fallback_rules`: the full clip.

Rule fields: `match` / `regex`, `section`, `start`, `end` (negative = from the end), `duration`, `mute`, `speed`, `volume`. Each preset can also override settings (fade, resolution…).

### Music
- **🎵 Pick…** (Music list) opens your music library folder, subfolders included, with search and a ▶ Listen button. You add tracks to the playlist and order them there; it shows the picked length next to the content length.
- **Repeat** per track (picker column; double-click it or use "Repeat selected"): 1×–4×, or **Loop to fill**, which repeats that track to cover whatever time the other tracks leave. Also settable in rules as `"repeat": 2` or `"repeat": "fill"`.
- The playlist is remembered per preset (in `user_settings.json`). Opening a recording folder adds that folder's own audio (e.g. the Intro_Outro theme) plus the last playlist of its preset.
- Rules with `"section": "music"` cut each music track by name, for example start at `"0:30"` and use 60 s at volume 0.8.
- A preset's `"music"` block sets the mix:
  - `volume`: music level
  - `during`: where it plays (all / content / intro+content / content+outro)
  - `loop`, `fade_in`, `fade_out`
  - `per_clip`: one content track per content clip, faded out at the clip's end (the Music page's **One track per clip**)
  - `duck`: sidechain, so the music dips while the clips have sound
  - `loudness_lufs`: final loudness, −14 = YouTube; a limiter keeps peaks below −1 dB
- See SUPERSTRING in rules.json for an example.

Uses the ffmpeg on PATH if there is one, otherwise the copy bundled with `imageio-ffmpeg`.

## Game data that keeps up with patches

One shared file per game, `Template_Generator\games\<GAME>\gamedata.json` (tracked: a `git pull` brings the new patch, the
new Knights, new characters' tags). Never edit it for yourself: what you change in the app goes to `user_settings.json`
`"game_data": {"<GAME>": {…}}` (same shape, laid over it: dicts key by key, `versions` by name, dated values by date).
Read by `videomaker/gamedata.py`.

- `"versions": [{"name": "4.7", "start": "2026-11-11"}]`, `"days": 42`, `"at": "04:00"`, `"check": true`: the patches
  (server dates). Past the last one, a new patch is guessed every `days` (4.7 → 4.8); `check` = not confirmed.
- `"counters": {"week": {"resets": "Mon 04:00", "first": 1}}`: a number counted from the patch start (`first`, + 1 at each
  reset, server time). Hi3rd's `"round"` (Memorial Arena) has `"first": 0`: its first round opens on the first Tuesday after
  the patch; before that, the last round of the patch before goes on.
- `"values": {"king": [{"from": "2026-11-11", "value": "IronTomb"}], "knights": [...]}`: values that change on a date.
- `"tag_names"`, `"aliases"`: YouTube tags and other spellings of characters / bosses (see Tags above).

**Suggestions, never silent changes.** From this the app works out `{version}` `{week}` `{round}` `{king}` for today. Where
they are typed (Template Generator › *Version & …* row, Card page) a gold chip **new 4.8 · Use** (or **suggested … · Use**)
shows next to a stored value that is older or empty; one click takes it. **This week › THIS PATCH** shows the patch on, when the
next one is expected, the suggested values and **Use suggestions** when yours are behind; **Edit calendar › <GAME>: the patch**
corrects the dates (saved as yours). A value never typed (a new user) uses the suggestion directly, so titles and cards
are filled from the first video. Stored values (`descriptions.json` `"Values"`) are only changed by you.

