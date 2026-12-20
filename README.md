# Honkai Studio

Record your Honkai runs, and Honkai Studio turns them into a score card and a finished YouTube video. It works with
**Honkai Impact 3rd** and **Honkai: Star Rail**.

![Honkai Studio: the Video Maker with the mode switcher open](docs/images/hero.png)

![From recordings to a finished video: Recordings, Card, Clips, Music, Render, Done](docs/images/flow.gif)

## What it does
- **Records your fights** in the background and keeps the last two minutes ready to save.
- **Reads your score** from the recording: boss, team, score and cycles.
- **Makes the card** for your video (and a thumbnail), with no extra software needed.
- **Cuts and mixes** your clips with intro, outro and music, then **renders** the video.
- **Writes the title, description and tags** for YouTube.
- **Uploads for you** if you want (optional), and keeps a history of your scores.

## What you need
- **Windows 10 or 11**
- **Python 3.12 or 3.13** (python.org). `Honkai Studio.bat` uses 3.12 first, then 3.13; a newer Python may lack some libraries.
- **ffmpeg**, for the Recorder (`winget install Gyan.FFmpeg`)
- **Game text in English** (Windows needs the English OCR language too)

Optional: **GIMP 3** (only for your own `.xcf` templates), an **NVIDIA RTX 40** card (faster AV1 renders; others use x264
by themselves), a one-time **Google setup** (YouTube upload).
Full list: [docs/requirements.md](docs/requirements.md).

## Get started
You need no GIMP, no game art and no YouTube account.

1. **Install.** Download the zip from the [Releases](https://github.com/HellSeagull/Honkai_Studio/releases) page (or clone
   this project). Right-click the zip › **Extract all…** first (started from inside the zip, nothing can be saved), then
   double-click **`Honkai Studio.bat`** in the extracted folder. Windows may warn that the file came from the internet
   ("Windows protected your PC": **More info** › **Run anyway**, or right-click the zip › Properties › **Unblock** before
   extracting). The first start installs everything (a few minutes, internet needed) and opens **Setup**: five short,
   pre-filled steps. Later starts are instant. The app speaks your Windows language when it has it (English, Français);
   **Settings › Language** picks another one.
   ![The empty Video Maker window](docs/images/step1-video-maker.png)
2. **First recording.** Install ffmpeg, run `Recorder\setup.bat` once, then start **Honkai Recorder** from the Desktop or
   Start menu. Run the game borderless / windowed fullscreen. **Alt+F9** starts / stops a recording, **Alt+F10** saves the
   last 2 minutes, **Alt+Shift+F10** switches the instant replay on / off. You can change them in **Settings › Recorder**.
   ![Settings › Recorder: hotkeys, screen and graphics card](docs/images/step2-recorder-settings.png)
3. **Sort the takes.** In the tray menu choose **Open Recordings** (or pick **Video Maker**). Each take is read by itself.
   Pick the game with the **Honkai Impact 3rd / Star Rail** pills, fix a wrong take by clicking another one, then **Next: Card**.
   ![The Recordings page with takes sorted into columns](docs/images/step3-recordings.png)
4. **First card.** Scores, boss names and cycles are already filled in. Click an empty picture slot to add a picture, or
   leave it empty. Click **Generate**, look at the card, then **Make project**.
   ![The Card step on a starter template](docs/images/step4-card.png)
5. **First video.** On **Clips** check the order (**▲ ▼**, **✕** to leave one out), then **Next: Music** → **Pick…** a track →
   **Auto mix** → **Next: Render** → **Render video**. The description `.txt` is written next to the video.
   ![The Render page](docs/images/step5-render.png)
6. **Done.** **It's done · Clean up** moves the finished video to your Videos folder and sends the used takes to the
   Recycle Bin (nothing is deleted for good).
   ![The Done step with its clean-up choices](docs/images/step6-done.png)
7. **Upload (optional).** Copy the title, description and tags from the `.txt` into YouTube Studio, or see
   [Publish on YouTube](#publish-on-youtube-optional).

More detail on every step: [docs/guide.md](docs/guide.md#getting-started-in-10-minutes).

## Everyday use
The icon at the **top left** opens the mode switcher.

| Mode | What it is for |
|---|---|
| **Video Maker** | Recordings → Card → Clips → Music → Render → Done: the whole video. [Guide](docs/guide.md#video-maker) |
| **This week** | Which recurring content ends when, and whether you already posted it. [Details](docs/this-week.md) |
| **Settings** (gear) | Backdrop, interface language (English / Français), folders, video titles and tags, Recorder hotkeys, first-run Setup, version and Update. [Guide](docs/guide.md#settings--folders-presets-recorder-setup-update) |

More tools are under **Advanced**: [Library](docs/library.md), [Looks and Template Editor](docs/editor-and-looks.md),
[Card Maker](Card_Maker/README.md), [BG Remover](BG_Remover/README.md), [Music Video](docs/music-video.md),
[Phase Study](docs/phase-study.md) and [Score History](docs/guide.md#-score-history). Card Maker downloads its Star Rail
game data (about 760 MB) the first time you open it.

## Updating
1. Download the new zip and **Extract all…** into a **new** folder. Never extract it over your current folder: that would
   replace the files you changed in the app (calendar, descriptions, looks, Library lists, templates).
2. Start `Honkai Studio.bat` in the new folder, open **Settings › Update › Import from a previous version** (Setup offers it
   too) and pick your old folder. It shows how much it will copy first, and refuses if the drive is too small. You can
   cancel it between two files. Your settings, history, YouTube sign-in, cards, Library pictures, templates and projects
   are copied; the files you edited in the app are merged (your changes stay, the new version's additions come in).
   Click **Restart Honkai Studio**.
3. Quit the old Recorder (right-click its tray icon › Quit) and run `Recorder\setup.bat` once in the new folder (the
   Recorder's shortcuts point at the folder it ran from). Round reminders that start with Windows move to the new folder
   by themselves.

The old folder is never changed: delete it yourself once everything is there. **Settings › Update** shows your version and
opens the Releases page (the app never checks for updates by itself). [Details](docs/guide.md#updating).

## Publish on YouTube (optional)
You can skip this. After a render, the `.txt` next to the video holds the title, description and tags: paste them into
YouTube Studio by hand (**Copy tags** puts the tags on your clipboard). Or use the **Publish on YouTube** button on the
Done step after a one-time Google setup (about 10 minutes). Uploads stay private until you switch them in YouTube Studio.
Setup steps: [docs/guide.md](docs/guide.md#-publish-on-youtube-optional).

## Help
- **"GIMP not found"?** That is fine. The fast renderer and the starter templates work without it. If GIMP is installed
  elsewhere: **Settings › Folders › GIMP 3**.
- **My takes aren't recognised.** Set the game text to English and add *English (United States)* in Windows
  (Settings › Time & language › Language & region). [Details](docs/requirements.md#game-language-screens-and-servers).
- **My hotkeys do nothing.** The NVIDIA overlay or the Game Bar may use the same keys. Change them in **Settings › Recorder**; it warns you.
- **My screen isn't 16:9.** The Recorder records the biggest 16:9 area. Ultrawide screens are cropped at the sides.
  Takes recorded another way (21:9…) aren't read: Recordings says so. Crop them to 16:9, or choose the preset in the Preset picker.
  [Details](docs/requirements.md#game-language-screens-and-servers).
- **Where are my clips?** In `Videos\Honkai Recorder\<game exe>\` by default. **Settings › Folders** lists every folder.
- **AV1 won't open in my editor.** Pick x264 on the Render page.
- **Something went wrong.** Errors are written to `logs\honkai_studio.log` in the Honkai Studio folder. It may hold full
  paths (your user name, folder names): read it and remove what you don't want public before you attach it to an issue.

## More
- All documentation: [docs/](docs/README.md)
- Contributing: [CONTRIBUTING.md](CONTRIBUTING.md)
- Licence: [MIT](LICENSE). Third-party credits: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)

Honkai Studio is a fan project and is not affiliated with HoYoverse.
