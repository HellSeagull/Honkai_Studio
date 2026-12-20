# Template Editor and Looks

The two editing modes in detail. Short version: [user guide](guide.md#-template-editor). Format of `template.json`: [template-format.md](template-format.md).

## Template Editor

Draws the templates above without GIMP. **Left:** your templates, **+ New template** (size, game, and a start: a
blank card, a picture, or one of your GIMP templates as it is set on its tab, which becomes the background picture),
then the template's layers, top first (click to select; up / down, hide, remove). **Middle:** the card as Generate
makes it, with Library pictures of each slot's kind in the slots (‹ › shows others). **+ Picture slot**, **+ Text** and
**+ Image…** add layers. Click a box to select it, drag it to move it, drag a corner to resize it: it snaps to the card's
edges and middle and to the other boxes (hold Alt not to snap); arrows nudge by 1 px, Shift+arrows by 10. **Right:** the
selected layer's settings (id, label, box, and per type: kind of Library pictures, fit, alignment, look, the text its
name fills, Card page row; or font, size, colour, alignment, lines, capitals, outline, shadow, the column it is typed
under), or with **The template itself** selected: title, game, size, background, output name, numbering, format, .jpg
copy, description, Open folder, Recycle template. Every change is saved to `template.json` at once; **Undo** / Ctrl+Z
goes back. Renaming a layer also renames it where other layers and the output name use it. Pictures you add are copied
into the template's folder. **Recycle template** asks first, then moves the template's whole folder to the Recycle Bin
(restore it from there); on a drive without a Recycle Bin it stays.

## Looks

The filters given to pictures put into a card (uploads: characters, bosses, the King, logos) and the looks made of
them, all in `Template_Generator\filters.json`. Left: the looks, then the filters (**+ New look**, **+ New filter**).
Middle: a Library picture (Hi3rd / Star Rail, ‹ › for another) with the selected look or filter, worked at card size
(~900 px) and shown smaller. Right: the selected one.
- A **look** = colour filters in order, then shadows / glows / outlines in order: **+ Add**, ▲ ▼, ✕; click a filter's
  name to open it. A Card page column names its look in `mode.json` (`upload` → `look`); its Look pills pick another.
- Filters: **Colour adjust** (hue, saturation, lightness, brightness, contrast), **Colourize** (one colour, keeping
  lights and darks; strength), **Gradient map** (the picture's brightness mapped on colour stops; strength),
  **Inner glow** (colour along the inside of the edge; size, opacity), **Shadow / Glow / Outline** (GIMP's Drop Shadow:
  offset, blur, spread, colour, opacity; Glow = no offset, Outline = spread with a sharp edge), and the **curves**
  imported from GIMP (read only here: `python -m Template_Generator.filters import-curve "<name>"`).
- Colours: type `#rrggbb`, click a swatch, or **Pick…**. Double-click a slider: back to its default.
- The name field renames it in filters.json and in every `mode.json` that names it. **Delete** only works for what no
  look or template uses, and asks first. **Undo** (beside Duplicate and Delete) restores the last one deleted;
  every deleted one is also kept in `Template_Generator\filters.deleted.json`; **Duplicate** copies it. The first filters had French names, renamed to `Honkai curve`,
  `Score shadow`, `Hi3 shadow`, `Logo shadow`: an old name saved somewhere (`Courbe Honkai`, `Ombre Score`, `Ombre Hi3`,
  `Ombre Logo`) still gets the same filter (`ALIASES` in `filters.py`).
- Colour filters change the picture itself (a copy cached in `kits\_looks`), so GIMP and Pillow cards look the same;
  shadows are drawn by the renderers. Every change is saved at once and the file is watched.
