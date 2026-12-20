# Requirements

What Honkai Studio needs, what is optional, and what you lose without it. The short list is in the [README](../README.md#what-you-need).

| | Needed? | What for / what you lose without it |
|---|---|---|
| **Windows 10 or 11** | required | Windows OCR (reading recordings), the Recorder's screen capture, DirectML (BG Remover). |
| **Python 3.12 or 3.13** (python.org, with the `py` launcher) | required | `Honkai Studio.bat` makes the `.venv` and installs the libraries on its first run (internet needed once). It uses 3.12 first, then 3.13, then any newer Python; a Python newer than 3.13 may lack some libraries (no wheels yet), so install 3.12 if one fails. |
| **ffmpeg** (`winget install Gyan.FFmpeg`) | for the **Recorder** | The Recorder needs a full build with `ddagrab` (found in `Recorder\config.json` `ffmpeg_path`, `Recorder\ffmpeg\bin`, PATH or winget's folder). Render and Music Video use the ffmpeg on PATH, else the copy bundled with `imageio-ffmpeg` (nothing to install). Animated lyric styles need libass (full builds have it), else lyrics are drawn plainly. |
| **A GPU encoder** | optional | Recorder: picks the graphics card's encoder by itself (NVIDIA NVENC, AMD AMF, Intel Quick Sync, H.264 by default) when ffmpeg has it and it starts, else the CPU (slower). `Recorder\config.json` `"encoder"` forces one. Render: the default **AV1 GPU** needs an RTX 40 or newer; otherwise it switches to x264 by itself (you can also pick x264 / x265). |
| **English game text + English Windows OCR** | for reading recordings | See [Game language, screens and servers](#game-language-screens-and-servers). Without it, takes aren't recognised and you sort them by hand. |
| **GIMP 3** | optional | Only for your own `.xcf` templates: reading their layers and preparing them once for the fast renderer. The starter templates (`template.json`) and prepared templates render without it. When it isn't found, the Card page says *GIMP not found: Fast renderer only* and hides the GIMP-only buttons. Installed somewhere else: **Settings › Folders › GIMP 3**. |
| **A DirectX 12 GPU** | optional | BG Remover runs on it (onnxruntime-directml), else on the CPU (slower). Its model is downloaded on first use. |
| **Real-ESRGAN** (`Template_Generator\tools\realesrgan`) | optional | The *AI anime* upscaler. Not included: without it the Standard upscaler is used. |
| **Internet** | optional parts | LRCLIB lyrics (Music Video), HoYoLAB (Card Maker), YouTube upload (Publish), the AnimeStudio CLI (Library › From game: a pinned release is downloaded once and checked by its SHA-256). Card Maker: about 760 MB of game data downloaded on first use (internet needed once; again only for `update-data.bat` after a game update). |

## Game language, screens and servers
- **Game language: English only.** Recordings are read with the Windows OCR in English (`en-US`) and matched with the
  game's English words (`Score`, `Max Combo`, `Bonus Pts`, `Your Turn`, `Cycles Used`, `Points`…) and English boss
  names (`descriptions.json`). With the game in French, German, etc., those words aren't found and takes stay
  unrecognised; Chinese / Japanese / Korean text isn't read at all. Windows itself can be in any language, as long as
  **English (United States)** is added in Settings › Time & language › Language & region (that installs its OCR).
  Without it, Recordings says so.
- **Screens: recordings must be 16:9**, at any size (frames are read at 1280×720, the HUD places are fractions of the
  picture). A windowed game inside a black border is found and read inside its 16:9 picture. The Recorder turns other
  screens into 16:9: its output size comes from your screen (the screen itself when it is 16:9, else its largest
  16:9 area: a 16:10 2560×1600 screen gives 2560×1440), and it records the game's window, else that 16:9 area of the
  screen. Settings › Recorder shows what it detected; `output_width` / `output_height` in `Recorder\config.json`
  force a size. Tested on a 2560×1600 screen; ultrawide screens are cropped at the sides, which can cut off HUD text.
  A take of another shape (21:9, 4:3…, recorded with another program) is stretched to 16:9 and little of it is read:
  Recordings says *this take is 21:9* instead of guessing. Crop it to 16:9, or choose the preset in the Preset picker.
- **Servers:** the OCR and the presets don't depend on the server (the English text is the same on Global servers).
  The This week mode's reset times come from `calendar.json`: one server time zone per game (shipped for Europe,
  UTC+1; times marked "check the time" are guesses). Other servers: This week › Edit calendar › Server time zone
  (America −5, Asia +8). The server tag at the start of SUPERSTRING titles (`[EU]`) is a setting: **Settings › Presets**
  (or Setup › Channel), *No tag* by default.
