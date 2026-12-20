# Templates without GIMP: `template.json`

A card template that needs neither a GIMP `.xcf` nor Python code in `profiles.py`. It is a folder
`Template_Generator/templates/<Name>/` holding `template.json` and the pictures it names. Pillow renders it
(`Template_Generator/jsontemplate.py`); the Card page builds its columns from it. The Template Editor mode
(`studio/editorpage.py`) writes these folders; they can also be written by hand (the editor watches the file).

## The file

```json
{
 "title": "Starward (simple)",          // the tab name on the Card page
 "game": "HSR",                         // "HI3" / "HSR": Library, description tags
 "size": [1920, 1080],
 "output": {"name": "{title}_{score_L}", "format": "png", "numbered": false, "jpg_copy": true},
 "description": true,                   // write the YouTube .txt (descriptions.json, as the other templates)
 "layers": [                            // bottom first
  {"id": "bg", "type": "image", "file": "background.png", "box": [0, 0, 1920, 1080], "fit": "cover"},
  {"id": "L", "type": "slot", "label": "Left", "kind": "character", "box": [40, 140, 560, 900],
   "fit": "cover", "align": [0.5, 1.0], "look": "HSR character", "name_to": "name_L", "row": "Characters"},
  {"id": "frame", "type": "image", "file": "frame.png", "box": [0, 0, 1920, 1080]},
  {"id": "score_L", "type": "text", "label": "Score", "row": "Characters", "column": "L",
   "box": [40, 900, 560, 90], "text": "40000", "font": "Bahnschrift Bold", "size": 64, "color": "#ffe14a",
   "align": "center", "valign": "middle", "lines": 1, "upper": false,
   "stroke": {"width": 3, "color": "#000000"}, "shadow": {"x": 4, "y": 6, "radius": 0, "color": "black", "opacity": 0.9}}
 ]
}
```

Boxes are `[x, y, width, height]` in card pixels.

### Layer types
| type | what it is | keys |
|---|---|---|
| `image` | a fixed picture of the template | `file` (in the folder), `box`, `fit` (`cover` / `contain` / `stretch`), `opacity` (0..1), `hidden` |
| `slot` | a picture chosen on the Card page (Library, file, clipboard) | `label`, `kind` (Library kind: character, boss, splash, king, logo…), `box`, `fit`, `align` [x, y] 0..1, `clip` (default true: cut to the box), `radius` (rounded corners of the cut), `shape` / `points` (cut to an `ellipse` or a `polygon`, as for shapes), `fade` [left, top, right, bottom] (parts of the box the picture fades out over), `look` (filters.json look, default none), `mask` (a picture in the folder: its alpha cuts the slot), `name_to` (a text layer that gets the picked entry's name), `fill` / `fight` (pre-filled, see below), `row`, `required` |
| `text` | a text typed on the Card page | `label`, `box`, `text` (default), `font` (installed font name; a variable font's style too: `Bahnschrift SemiBold`) or `font_file` (in the folder), `size` (largest; shrinks to fit), `color`, `align` (`left` / `center` / `right`), `valign` (`top` / `middle` / `bottom`), `lines` (most lines; words wrap), `upper`, `stroke` {width, color}, `shadow` (drop shadow values, as filters.json), `tracking` (letter spacing, % of the size), `line_height`, `row`, `column` (a slot id: shown under that column), `fixed` (a caption of the template: not typed on the Card page), `fill` / `fight` (pre-filled, see below), `required` |
| `shape` | drawn by the template: panels, bars, glows, backgrounds (no picture file) | `box`, `shape` (`rect` (default) / `ellipse` / `polygon` with `points` [[x, y]…] as 0..1 of the box), `radius` (rect corners), `fill` (a colour, `#rrggbbaa` too) or `gradient` {`colors`, `stops`, `angle` (0 = left to right, 90 = top to bottom), `type` `linear` / `radial`, `center`, `size`, `box`}, `blur` (frosted glass: what is under it blurred), `soft` (blurred edge), `fade` (as slots), `stroke` {width, color or gradient}, `shadow` / `glow` {x, y, radius, color, opacity} |

Every layer may have `"hidden": true` (kept in the file, not drawn), `opacity`, and `"when_empty": "<slot id>"` (drawn
only while that slot has no picture: a placeholder).

- `"when": {"<text id>": ["3", "4"]}`: drawn only while that text's value is one of these (all the texts named must
  match). A slot hidden this way is left out of the description and isn't required. Starter Odyssey hides its team
  rows by its `difficulty` text: rows 3 and 4 have `"when": {"difficulty": ["2", "3", "4"]}` / `["3", "4"]`, rows 5
  and 6 `["4"]`.
- A text's `"choices": ["1", "2", "3", "4"]`: picked with pills on the Card page instead of typed (its `text` is the
  one picked first).
- A slot's `"team": <n>`: the description's `{teams}` gets one line per team (the slots with the same `team`, in
  layer order) instead of one line for every character.
- A slot's `"face": true` (or `{"size": 2.6, "up": 0.5}`: the box's height = `size` × the face's height, the face's
  centre `up` of the way down): a picked picture is cut around its face to the slot's shape, as Memorial's portraits.
  The face is the one `games/<GAME>/framing.json` knows (found once by `facecrop.py`, or drawn in Starward /
  Anomaly). The area is kept in the card's settings (`_upload.<slot id>.crop`, 0..1 of the picture, `null` = the
  whole picture): the picture file is never changed. No face found: the Card page asks for the area to keep;
  **Re-crop** draws it again.
- A text's `"header": true` (with `column`): shown on the title line of its column's row (beside the row's name)
  instead of under the column: a team's name and score.
- `"form_top": true` (top level): the card-wide texts (those without `column`) and the Classic form / Open the
  Library buttons are at the top of the Card page, above the rows.

### Used by a mode, pre-filled from the recordings
- `"preset": "SUPERSTRING"` (top level): the Card step of that mode's runs offers this template (after the mode's GIMP
  template when its `.xcf` is there; pre-selected when it is the only one). `"thumbnail_for": ["SUPERSTRING", …]`: the
  same for the YouTube thumbnail. The Template Editor sets `preset` with **Used for**.
- A text's `fill`: a pattern filled when the run's card is made, e.g. `"{score}"`, `"HSR {version}  ·  WEEK {week}"`,
  or a list (the first whose values are all known: `["{score}", "{cycles} Cycle"]`). Values: the fight number `fight`
  (0 = first) gives `{boss}`, `{score}`, `{mode}`, `{cycles}`; then `descriptions.json` "Values" of the template's game
  (`{version}`, `{week}`, `{round}`, `{king}`, `{cycle}`…). A value missing leaves the text as it was.
- A slot's `fill` (a name pattern; a `boss` slot with `fight` uses `{boss}`): the Library entry of that name, of the
  slot's kind, is put in it.
- The starter pack (`Starter_*`) uses all of these: look at them for examples (`Starter_Odyssey`: `when`, `choices`,
  `team`, `face`, `header`, `form_top`).

### On the Card page
- One column per `slot`, in layer order, grouped by `row` (layers without one: a row of their own). A column has
  the Library picker (with New picture… / Paste picture) and the zoom (Size) / Across / Down / Flip / Look pills.
- A `text` with `column` is typed under that slot's column (`header`: on its row's title line); the others are in
  the row under the columns (`form_top`: at the top). A text with `choices` is picked with pills (Eidolon E0…E6).
- Picking a Library entry for a slot with `name_to` fills that text with the entry's name as the picker shows it
  (its short name, else its name); it stays editable and is only replaced when another entry is picked.
- Values are saved per template like the others' (`Template_Generator/.settings.json`): `_upload.<slot id>` (the
  picture and its pills) and `text.<text id>`.

### Output name and description
- `output.name`: `{title}`, `{date}`, `{iso_week}` (week of the year), and `{<text id>}` / `{<slot id>}` (the picked entry's name). Parts that come
  out empty are dropped; characters Windows refuses are removed.
- `numbered`: `_<n>` added so nothing is overwritten (thumbnails); `jpg_copy`: a `.jpg` next to the `.png`.
- `description`: the YouTube `.txt` from `descriptions.json` (its layout for this template is made on first use).
  Slots of kind `boss` give `{bosses}`; the others give the team (`{teams}`, `{characters}`); every text id is a
  value (`{score_L}`).

## How it fits in
- `cardstep.templates()` lists these folders after the GIMP templates; `profiles.profile_for()` returns a profile made
  from the file, so the output name and the description work like the others.
- The Draft's catalog and model are small stand-ins (no layers to read, no GIMP); Generate always renders with Pillow.
- Looks of slots come from `filters.json` (the Looks mode), the same as uploads into GIMP templates.
