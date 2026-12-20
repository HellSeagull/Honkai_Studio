# Releasing

## Make a release

1. Set the new version in `studio/version.py` (`VERSION = "1.2.0"`): Settings › Update shows it and the zip is named
   after it. Commit everything and make sure the tree is clean (`git status`).
2. Check the build: `.\.venv\Scripts\python tools\check.py` (compile all, translations complete, card and recording
   readings).
3. `.\.venv\Scripts\python tools\make_release.py` writes `dist\Honkai_Studio-<version>.zip` (`--version X` overrides
   `studio/version.py`, e.g. for a test zip). It packs **tracked files only** and refuses if a never-ship path (secrets,
   game art, `.xcf`, user settings, caches, `animestudio\work`...) is tracked. Dev-only files stay out (`CLAUDE.md`,
   `USER_FRIENDLY_TODO.md`, every `.gitignore`); `LICENSE`, `THIRD_PARTY_NOTICES.md` and `README.md` go in. The top folder
   in the zip is always `Honkai_Studio\` (no version or date), and `Honkai_Studio\.release\base\` holds copies of the files
   users edit in the app (`studio/migrate.py` `EDITABLE`): the next version's **Settings › Update › Import** uses them to
   tell the user's changes from this release's. `dist\` is git-ignored.
4. Tag and publish on GitHub: tag `vX.Y.Z` (the same version), short notes (what changed, and "Updating: extract into a new
   folder, then Settings › Update › Import"), the zip attached. With the GitHub CLI:
   `gh release create vX.Y.Z dist\Honkai_Studio-X.Y.Z.zip --title "Honkai Studio X.Y.Z" --notes-file NOTES.md`
   (or Releases › Draft a new release on the website).
5. Users download the zip, right-click › Extract all, and double-click `Honkai Studio.bat`. Updating users extract it into
   a new folder and import from the old one ([guide › Updating](guide.md#updating)).

## Suggested repository description

> Honkai Impact 3rd / Honkai: Star Rail video toolkit for Windows: recordings to score card, clips, music, render and YouTube publish in one app, plus card templates, background remover and music videos.

## Suggested topics

`honkai-impact-3rd`, `honkai-star-rail`, `youtube`, `video-editing`, `ffmpeg`, `tkinter`, `python`,
`game-recording`, `thumbnail-generator`, `ocr`, `windows`, `music-video`

These are drafts: set them yourself under the repository's About settings on GitHub.
