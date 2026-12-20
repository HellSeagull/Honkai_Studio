# Card step redesign: picture library + slots

Status: decided 2026-12-12. Library **per game** · existing pictures **extracted** from the current .xcf files ·
slot names **as below** · rendering with **Pillow, no GIMP** (templates become a background PNG + slot positions,
exported once from your reworked .xcf). Fields per mode: proposed from the current templates (question 4).

## Why

Today every character, weapon, stigmata and boss is a hidden layer inside each `.xcf` (48–347 MB per file).
The app reads those layers and shows them as checkboxes and drop-downs. That makes the page bloated, the
templates heavy, and the project impossible to publish (GitHub refuses files over 100 MB, and game art can't
be redistributed).

New idea: templates hold only the **layout**. Pictures live in a **library** of PNG files listed in JSON.
The page shows one **column per slot** (character, boss…), filled by clicking pictures.

## 1. Folders

```
Template_Generator/
  games/
    HI3/
      library.json            every picture of the game (characters, bosses, weapons, stigmata, type icons…)
      pictures/
        characters/  bosses/  weapons/  stigmata/  types/  ranks/  weather/
    HSR/
      library.json
      pictures/ …
  modes/
    SUPERSTRING/
      mode.json               which template, its slots, its typed fields, output name
      template.xcf            layout only (your reworked file)
      pictures/               pictures only this mode uses (frames, backgrounds), optional
    MEMORIAL/  STARWARD/  ANOMALY/  THUMBNAIL_HI3/  THUMBNAIL_MA/
```

The library is **per game**, not per mode: Superstring, Memorial Arena and both thumbnails use the same
Hi3rd characters and bosses. One copy of each picture, one place to add a new character. A mode can still
keep its own extras in `modes/<MODE>/pictures/`.

For the public GitHub: `games/*/pictures/` and `*.xcf` are git-ignored. The repo ships the folder structure,
a pre-filled `library.json` (entries with names and tags, no pictures: see [library.md](library.md#library)) and template
instructions. Each user adds their own pictures (in the app, see §4).

## 2. `library.json` (per game)

```json
{
  "kinds": {
    "character": {"label": "Characters", "folder": "characters"},
    "boss":      {"label": "Bosses",     "folder": "bosses"},
    "weapon":    {"label": "Weapons",    "folder": "weapons"},
    "stigmata":  {"label": "Stigmata",   "folder": "stigmata"},
    "type":      {"label": "Types",      "folder": "types"}
  },
  "items": [
    {"id": "hoti", "kind": "character", "name": "Herrscher of Thunder", "short": "HoTi",
     "file": "characters/hoti.png", "type": "MECH", "weapon": "hoti-weapon", "stigmata": "hoti-stig",
     "tags": "Raiden Mei, HoTi"},
    {"id": "mech", "kind": "type", "name": "MECH", "file": "types/mech.png"},
    {"id": "holce", "kind": "boss", "name": "Herrscher of Ice", "file": "bosses/holce.png", "type": "BIO"}
  ]
}
```

- `type`, `weapon`, `stigmata` on a character are its **defaults**: picking HoTi pre-selects MECH and its
  signature gear, and you change them only when needed (same as today's "Choosing a valkyrie selects its
  matching weapon and stigmata").
- `tags` feeds the YouTube tags (replaces `tag_names` in rules.json and the tags in `descriptions.json`).

## 3. `mode.json` (per mode) and the template's slot names

```json
{
  "game": "HI3",
  "template": "template.xcf",
  "slots": [
    {"id": "L", "label": "Left",   "kind": "character", "gear": true},
    {"id": "M", "label": "Middle", "kind": "character", "gear": true},
    {"id": "R", "label": "Right",  "kind": "character", "gear": true},
    {"id": "boss", "label": "Boss", "kind": "boss"}
  ],
  "fields": [
    {"id": "score",      "label": "Score",      "kind": "num",    "required": true},
    {"id": "weather",    "label": "Weather",    "kind": "choice", "options": ["IGNITE", "BLEED", "…"]},
    {"id": "difficulty", "label": "Difficulty", "kind": "text",   "example": "593D"}
  ],
  "per_slot_fields": [ {"id": "atk", "label": "ATK", "kind": "num", "required": true} ],
  "output": "{difficulty}_{boss.name}_{weather}_{score}.png"
}
```

**In the `.xcf`**, one placeholder layer per thing the app fills. Its name says what goes there, and its size
and position are where the picture is fitted (cover-fit, like today):

| Layer name     | Filled with                                  |
|----------------|----------------------------------------------|
| `@L`  `@M`  `@R` | the character picked in that slot          |
| `@L.type`      | that character's type icon                   |
| `@L.weapon`  `@L.stigmata` | its gear (Superstring)           |
| `@boss`  `@boss.type` | the boss and its type icon            |
| `#score`  `#L.atk`  `#weather`  `#difficulty` | text layers: the value typed |

`@` = picture slot, `#` = text slot. Everything else in the file is left as you made it (frames, effects,
fonts). A layer the mode doesn't fill is simply left alone, so you can add decoration freely.

## 4. The page

- One column per slot. Empty slot = a big **+**.
- **+** opens a picture grid of that kind (search box, Enter takes the first, Esc closes). Click one.
- Then a second, small pop-up with the type icons (QUA, MECH, BIO, PSY, IMG, SD), the character's default
  already highlighted. Click to confirm.
- Superstring: under each character, two small slots, **weapon** and **stigmata**, filled the same way
  (defaults from the character).
- Then the few typed fields: ATK per character, score, weather, difficulty. Values from the recordings are
  pre-filled as today (boss, score…).
- **Generate** turns yellow once every required field is set.
- **Library…** button: add pictures by drag & drop or paste (Ctrl+V), name them, set the kind and defaults,
  delete or rename. Saves `library.json` (the settings sheet from the ✎ button, same style). The file watcher
  picks up hand edits too.

## 5. Moving over without retyping

The app can extract the pictures you already have: open each current `.xcf` in GIMP once, export every
character / weapon / stigmata / boss layer to `games/<GAME>/pictures/…`, and write `library.json` with
names, types and signature gear taken from today's catalogs (`.catalog_*.json`, `descriptions.json`). You then
only fix what's wrong in the Library page. Your current templates keep working until the new ones are ready.

## Questions for you

1. **Library per game** (shared by Superstring, Memorial and the thumbnails), as above, or really one per mode?
2. Should I **extract the existing pictures** from the current `.xcf` files into the library (§5)?
3. The **slot names** (`@L`, `#score`…): OK for your template rework, or do you prefer other names?
4. Which fields does each mode need? Superstring: score, weather, difficulty, ATK per character. Memorial
   Arena, Starward, Anomaly and the thumbnails: tell me what they show, or I'll read it from the current
   templates and propose a list.
5. Keep rendering in GIMP for now (your reworked templates), or plan a Pillow renderer like the Card Maker's
   (no GIMP needed, no 20 s wait, no VRAM cut-offs, much easier for other people to install)?

## 6. What the current templates hold (read from their catalogs, 2026-12-12)

| Template | Pictures to extract | Becomes real text (not extracted) |
|---|---|---|
| Template_Abyss_HD (Superstring card) | 30 valkyries, 28 weapons, 28 stigmata, 59 bosses, 11 Astral Ops, 9 states | 62 valkyrie names, 52 boss names |
| Template_MA_HD (Memorial card) | 73 valkyries, 53 bosses, 32 Astral Ops | names, ranks, scores |
| Template_Thumbnail (Superstring thumbnail) | 100 characters, 60 bosses, frames, support/DPS banners | ranks, scores, weather |
| Template_Thumbnail_MA | 65 valkyries, 51 bosses, 13 props, 3 hearts | ranks, scores |
| Template_HSR_Starward | 18 characters, 36 bosses, 3 game-mode pictures | title, scores |
| HSR_Anomaly | 12 splash arts, 7 King pictures | texts |

**Styles.** The same character is a different picture in each template (card portrait, Memorial tile, thumbnail
art…). So a library entry holds one picture **per style**, and each slot of a mode asks for its style:

```json
{"id": "hoti", "kind": "character", "name": "Herrscher of Thunder", "short": "HoTi", "type": "MECH",
 "pictures": {"card": ["character/card/HoTi #2.png"], "memorial": ["character/memorial/HoTi.png"],
              "thumbnail": ["character/thumbnail/HoTi.png"]}}
```

Each style holds a list: variants (outfits, crops: `HLE`, `HLE #1`, `HLE 3`) stay together, the first is the default.
A character without the style a slot needs is shown greyed in the picker, with "add a picture" on it.

The extraction is `Template_Generator/library/extract.py`, driven by `extract.json` (template → groups → kind and
style, plus name aliases). Pictures land in `games/<GAME>/pictures/<kind>/<style>/`.

## 7. Fields per mode (proposed, from today's forms)

- **SUPERSTRING card**: boss (type, states, two info lines e.g. IGNITE / 593D), Astral Op (+ rank), score, weapon
  tiles 5★/6★, 3 valkyries each with weapon, stigmata, type, rank, ATK and weapon sync I/II/III, version + week,
  two hue sliders (SEAL, BG).
- **MEMORIAL card**: 3 rows; each row: boss (type, rank, score), Astral Op (+ rank), 3 valkyries (type, rank).
- **Superstring thumbnail**: boss, frame, the characters shown, support/DPS banners, rank text, score text,
  weather text (+ hue).
- **Memorial thumbnail**: 3 columns, each a valkyrie, a boss, a rank and a score; props.
- **STARWARD**: mode (Pure Fiction / Apocalyptic Shadow / MoC), title, bosses and characters per side, scores,
  hue.
- **ANOMALY**: splash arts per side, King, logo, texts, hue.

Fill-ins from the recordings stay as today (bosses, scores, cycles, King…).

## 8. Build order

1. **Extraction** (GIMP, once, read-only on your .xcf files): every picture layer → `games/<GAME>/pictures/<kind>/`,
   grouped into library entries by name (HoTi, HoTi #2… → one entry, one picture per style), defaults (type,
   signature weapon/stigmata) from today's catalogs and `descriptions.json`. A report lists what it couldn't match.
2. **Library page** (in the app): grid per kind, fix names / types / defaults, merge or split entries, add pictures
   by drop or paste.
3. **New Card page**: slot columns, picture + type pickers, typed fields, Generate when complete.
4. **Pillow renderer**: per mode, a background PNG + slot boxes exported once from your reworked .xcf (`@`/`#`
   layers); renders in about a second, no GIMP. The old GIMP path stays until each mode is moved over.
