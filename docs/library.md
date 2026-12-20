# Library and pictures from the game

The Library mode and the AnimeStudio-based "From game" view in detail. The short version is in the [user guide](guide.md#library). AnimeStudio internals for developers: [animestudio/tools/README.md](../animestudio/tools/README.md).

## Library

One picture library per game: `Template_Generator\games\<GAME>\library.json` lists the entries, their pictures are in
`pictures\<kind>\<style>\` (a style = how the picture looks in one template: card portrait, Memorial tile, thumbnail…).

**The list ships pre-filled, the pictures don't.** `library.json` comes with the author's entries (about 230 for Hi3rd and
50 for Star Rail: characters, bosses, weapons, stigmata, Astral Ops… with names, short names, other names, types, tags and
the file names their pictures would have). `pictures\` is not shipped (game art): those entries show an empty tile with
their name until you add a picture (**Add picture…**, Ctrl+V, From game › **Add to**), and the file name it gets is yours
to keep. They are kept because the names do work without pictures: recordings are matched with them, titles, tags and
descriptions use them, and the Card page lists them. An entry you never need can be **Recycle**d.
The Library mode shows one tab per kind and a grid of entries (search box at the top). Click an entry to:
- set its **name**, **short name** and **tags** (saved when you leave the field), its **type** (QUA, MECH…; Star Rail:
  Physical, Fire…) and, for Hi3rd characters, its **default weapon and stigmata** (click, then pick one in the grid);
- a **character, boss or King** has everything the other pages need in one place (see *A new character* below):
  **Other names**, **Hashtags** and **YouTube tags**;
- sort its **pictures**: click one to show it, then **Make default** (★ = the first of that style), **Own entry** (it becomes
  an entry of its own) or **Recycle picture**;
- **Add picture…** (or Ctrl+V to paste one) into the style shown next to *Add / paste as* (‹ › to change it);
- **Merge into…** another entry: for two spellings of one character (its pictures and tags move over); **Recycle** removes
  the entry. It asks first: its name, tags, other names and links go, its pictures go to the Recycle Bin, and the entry
  itself is kept in `library.deleted.json` next to `library.json` (newest last), so you can copy it back by hand.

A boss entry can also list its **`"titles"`**: its name as the game writes it above the life bar (`"titles": ["Alloy
Mechatron: King Pom-Pom"]`, edited in `library.json`). Recordings are matched with them word by word, so a half-read
title still finds its boss and stray OCR text is never used as a name.

### A new character

**+ New** in the Characters (or Bosses / Kings) tab, or **New entry** on a game picture in **From game** (named from the
game's own data; a Hi3rd battlesuit also brings its battlesuit name as an other name). Then, in the panel on the right:
- **Name** / **Short name** (a new entry's short name follows the name until you change it);
- **Other names**, comma-separated (`"aliases"` in `library.json`): other spellings written on cards and in titles. They find
  the character for the YouTube tags, and a boss's other names also match the name read on a recording (like `"titles"`);
- **Hashtags** (`#acheron #raidenmei`): also written to its line in the Template Generator's `descriptions.json` (made when
  the entry gets its name, never renamed or removed), so descriptions, team lines and character cards know it;
- **YouTube tags** (`Acheron, Raiden Mei`): the names the video is tagged with. Saved as yours in `user_settings.json`
  `"game_data"`, over the shared list of `games\<GAME>\gamedata.json` (see [game data](description-and-rules.md#game-data-that-keeps-up-with-patches));
- **Type**, and its picture: **Add picture…**, Ctrl+V, or From game › **Add to**.
The Card page lists it at once (it reads the Library).

Every change is saved at once; editing `library.json` by hand works too (it is read again by itself). Nothing is deleted
for good: pictures go to the Recycle Bin. Small copies for the grid are cached in `games\<GAME>\.thumbs` (safe to delete).

The library was first filled from the GIMP templates with
`.venv\Scripts\python -m Template_Generator.library.extract` (what to take from each template: `library\extract.json`).
Running it again only adds pictures it hasn't seen and keeps your edits.

## Pictures from the game (Hi3rd and Star Rail)

Game pictures can be taken from your own game install with the AnimeStudio CLI (downloaded on first use):
- **Honkai Impact 3rd**: battlesuit cards, stigmata, weapons, Astral Ops, quest boss icons. It reads two folders, shown
  in **Settings › Folders**: **Honkai Impact 3rd folder** (found from HoYoPlay; its `BH3_Data\StreamingAssets\Asb\pc`
  bundles are read) and **Honkai Impact 3rd data cache** (`%USERPROFILE%\AppData\LocalLow\miHoYo\Honkai Impact 3rd\Data\data`,
  where the picture names come from; start the game once so it exists). Battlesuits (with their character), stigmata
  (with their set) and weapons are named.
- **Star Rail**: character splash art (skins too), light cones, relics, medals, story CGs. It reads one folder,
  **Honkai: Star Rail folder** (found from HoYoPlay): the `StarRail_Data\StreamingAssets\Asb\Windows` bundles, and the names
  from `StarRail_Data\Persistent\DesignData\Windows` (its English text map and the avatar, light cone, relic and medal
  tables, found by content). **Characters**, **light cones**, **relics** (one folder per set, each piece with its name
  and slot) and **medals** (named after their challenge group) are named; story CGs are sorted by folder. The first
  update first indexes all the bundles (an asset map, kept in `animestudio\work\maps\` and rebuilt only when the game's
  bundles change), so it takes longer; later ones reuse it.

The folders are detected; **Change…** picks another one (kept in `user_settings.json`), **Default** goes back to the
detected one. Nothing in the game folders is changed.

In the Library mode, **From game** (next to *Entries*, by the title) shows them:
- **Update from game** (yellow button the first time, then *Update* on the right) extracts, names and sorts the pictures
  (a few minutes). Its progress shows in the panel; **Cancel** stops it and keeps the pictures from before. If a folder
  isn't found, the message says so and **Settings › Folders** opens the right page. The line next to the button says when
  the pictures were last updated and how many there are.
- The game pills by the title choose the game. One tab per category (Hi3rd: Battlesuits, Stigmata, Weapons, Astral Ops,
  Boss icons; Star Rail: Characters, Light cones, Relics, Medals, Story CGs; plus Unsorted: the folders of the staging
  library, named in `animestudio\games.json` › `staging`), a search box (Ctrl+F) and the grid; each tile shows the
  picture's name from the game (and its character or set).
- **NEW** marks the pictures that weren't there at the update before, and the **New** tab lists only them.
- Choose an entry in *Entries* first: back in From game, the **★ tab** (gold, named after the entry) lists the pictures
  that fit its name or short name (character, set or picture name; case, spaces and close spellings don't matter).
- Click a picture: the bar under the grid offers **Add to <entry>** (into the style shown next to it, ‹ › to change it;
  pre-filled with the entry's own style), **Add to…** (the grid lists the entries of the matching kind: click one) and
  **New entry** (named after the character / set / picture, of the kind `games.json` gives the category, e.g.
  battlesuits and Star Rail characters → Characters, story CGs → Splash art; if an entry of that name is already there
  the picture goes to it). Categories without a kind (light cones, relics, medals) still work with **Add to…**; their
  **New entry** is named after the light cone, the relic set or the medal's group.

Pictures are **copied** into `Template_Generator\games\<GAME>\pictures\` like any added picture; the staging files are never
moved or deleted. Recycle picture undoes an add. Small copies for the grid are cached in `animestudio\work\.thumbs`.

From the command line: `.\.venv\Scripts\python -m animestudio update HI3` or `update HSR` (`--game-folder DIR` to
override; `--cache DIR` for HI3). It extracts into `animestudio\work\` and builds a sorted, named staging library in
`animestudio\work\library\` (with `index.json`; each game's pictures before its last update are kept in `index.prev.json`,
for NEW). Both games share that folder: an update replaces only its own game's pictures and the other game's stay. It is
rebuilt on each run, is separate from `library.json` and is re-read by the Library mode by itself.
