# Recordings: how takes are read

Details behind the **Recordings** page: what the OCR reads, how takes are grouped and picked. The short version is in the [user guide](guide.md#-recordings).

## Recordings (sorts the recorder's clips)
Open it from the recorder's tray (**Open Recordings**, or double-click its icon), or `.venv\Scripts\pythonw main.py --video`. It shows the recorder's folder of a game (`Videos\BH3` / `Videos\StarRail`, from `Recorder\config.json`): switch with the **Honkai Impact 3rd / Star Rail** pills at the top. 📁 picks another folder, F5 reads it again. The takes are on the left; Notices (what was picked, files not used) on the right.
- **+N more** (many takes of one fight) opens every take of that fight, best score first: click one to use it, double-click to
  watch it, Esc or a click outside closes it.
- **Uncheck a take** (a wrong reading or pick): click the checked one (✓) again. The fight or team is then left out of the
  project ("left out" on the ribbon) until you click one of its takes. A fight or team with no take at all still blocks Make project.
- **Preset picker** (Recordings page, pills under the game pills): `Preset: Auto · <read preset>` then every preset of
  `rules.json`. **Auto** = the preset most takes are read as (a tie goes to the newest take's), else the folder's path
  (the deepest folder whose name holds a preset name, e.g. `…\ODYSSEY\`). A gold dot marks each preset some take was read as. Clicking a
  preset overrides the reading: the run is that preset's, takes read as another preset are left out ("Not used"), takes read
  as no preset (team clips, unrecognised modes) go with it, and Make project / the card / the description follow it. It is
  kept in memory until another folder is shown (game pill or 📁), not saved.
- **ODYSSEY** (Star Rail 5.0) is **not recognised by the OCR** (no HUD words for it yet). Its takes go to the Recorder's
  `StarRail.exe` folder like the others, where any Starward / Anomaly take read there would win Auto and a folder name can't
  help: pick **Odyssey** in the Preset picker (or keep the takes in a folder whose name holds ODYSSEY, then Auto finds it).
- Runs of **several presets in one folder** (e.g. Memorial Arena and Superstring takes in `Videos\BH3`): on Recordings, the
  Preset picker chooses the run (Auto = the most common); on the other steps one pill per preset read shows under the game
  pills. Each run shows only its own takes (recordings without a preset, like team clips, go with any).
- Memorial Arena **team clips before the card exists** ("no card yet"): Team 1, 2, 3 in recording order, each above the fight
  of the same rank. Once the card is made (its "Team N:" lines), they are matched with their team by the names read.
- The **results score** is voted frame by frame over the last seconds of the take (a frame caught while the score still counts
  up, 47895 on its way to 47904, loses to the settled frames). A short fight whose boss name was missed gets a second, denser
  look for it.
- Starward: a boss fought twice (fight 1 and fight 3) gets two columns (takes are grouped in recording order).
- Anomaly: the cycles are read two ways: the digit of the **Cycles Used** badge (compared with the digits it has learned in
  `study\cycles\`; teach it a new one with `main.py --cycle-template VIDEO SECONDS DIGIT`), and the purple **⧗6** marker of the action
  order (top left): still there at the end of the fight = 0 cycle. Memory of Chaos (Starward) has the same marker (⧗ | AV, no 6):
  a 0-cycle fight writes "0 Cycle" on its side of the Starward card (the Cost line stays). The Card page gets **King** (the last fight) and **Cycles** (their sum),
  written to the Template Generator's description values on Generate card.
- The folder is **watched**: a new take is read as soon as the recorder has finished saving it (its `<clip>.json` appears; a file copied by hand counts once its size stops changing), and joins its column. Deleted files disappear.
- Every recording is read with the Windows OCR (built into Windows, ~5 s per file the first time, then cached in `study/cache/identify.json`):
  - **Team clip** (Memorial Arena, ~20 s character screen): the names read at the top left are matched with the card's `Team N:` lines → Team 1/2/3.
  - **Fight**: the boss name above its life bar, and the final score from the results screen (`Memorial Arena / Max Combo / Time / Score`). Without a results screen it falls back to the HUD's `Score` counter and says "check".
  - A **windowed recording** (the game smaller than the capture, inside a black border) is found from a few frames, and every frame is read inside the game picture only. The render cuts that border off too: the game fills the video.
  - Starward's mode: `Grit Value` on screen = Pure Fiction, no `Points` at all = Memory of Chaos (the Card step then sets the Game mode, e.g. `MoC`); Points alone stay "Starward" (Pure Fiction or Apocalyptic Shadow, pick it on the card).
  - Starward: a fight whose boss can't be read still gets its own column ("Boss not read"), it is never left out.
  - The **card** is found by score in the Template Generator's output folder (its fight lines `WoP ► Alien Guard: Supplement ► 47904`). A score that matches the card is confirmed.
- Each team/fight gets its **best take**: highest score, then the newest. Other takes are the small pictures under it: click one to use it, double-click any picture to watch it.
- **Make project** writes `<PRESET>\<card name>.vmproj` (intro, outro, music and settings from that preset's `<PRESET>.vmproj`, the card picture, the clips in order Team 1, fight 1, Team 2…) and opens it in Video Maker. You only pick the music there.
- `main.py --identify FILE…` prints the same reading without the window.
- **SUPERSTRING**: recognised by its HUD (`Exalted: Nirvana`, `Bonus Pts`); its value is the **Bonus Pts** read just before the results screen (782), the results' Score (3782) is kept aside. Size check: Memorial Arena scores have 5 digits, SUPERSTRING Bonus Pts 3; a reading of another size is dropped as a misread.
- **Star Rail** (STARWARD / ANOMALY): recognised by its HUD (`Your Turn`, `TOTAL DAMAGE`, `Cycles Used`…). The boss/Knight name above its bar is read (`Banacademic`, `Asat Pramad`), and Pure Fiction's `Points`. Anomaly's cycle count isn't read (one stylised digit). Tested on clips cut from finished videos, not yet on raw recordings.
