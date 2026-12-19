"""Publish on YouTube: upload the finished video with its title, description, tags, thumbnail and playlist.

Uses YouTube's official upload API (YouTube Data API v3) signed in with the user's own Google account:
  youtube/client_secret.json   made once in Google Cloud (see README, "Publish on YouTube")
  youtube/token.json           written after the first sign-in (keep it private: it lets the app post)
Everything comes from Video Maker's <video>.txt:
  line 1                 the title (100 characters max)
  the rest               the description (until the TAGS section)
  ===== TAGS (...) ===== the comma-separated list for YouTube's Tags box
A video uploaded by a personal (not audited) API project stays private until it is switched in YouTube Studio.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from studio.i18n import _

APP_DIR = Path(__file__).resolve().parent.parent
YT_DIR = APP_DIR / "youtube"
CLIENT_SECRET = YT_DIR / "client_secret.json"
TOKEN = YT_DIR / "token.json"
SCOPES = ["https://www.googleapis.com/auth/youtube"]   # upload + thumbnail + add to a playlist
GAMING = "20"
TAGS_MARK = re.compile(r"^=+\s*TAGS\b.*$", re.MULTILINE)


@dataclass
class Post:
    video: str
    title: str
    description: str
    tags: list[str] = field(default_factory=list)
    thumbnail: str = ""             # a picture; made into a 1280x720 JPEG under 2 MB
    playlist: str = ""              # playlist id, "" = none
    privacy: str = "private"        # private | unlisted | public
    publish_at: str = ""            # ISO time (UTC) for a scheduled video (stays private until then)
    category: str = GAMING
    language: str = "en"


def read_post(video: str | Path) -> Post:
    """The upload's values, from <video>.txt."""
    video = Path(video)
    txt = video.with_suffix(".txt")
    text = txt.read_text(encoding="utf-8") if txt.exists() else ""
    from .description import clean_text, tidy_title   # no literal {placeholder} goes to YouTube
    text = clean_text(text)
    tags_part = ""
    m = TAGS_MARK.search(text)
    if m:
        text, tags_part = text[:m.start()], text[m.end():]
    lines = text.splitlines()
    title = tidy_title(next((l.strip() for l in lines if l.strip()), video.stem)) or video.stem
    rest = "\n".join(lines[lines.index(next(l for l in lines if l.strip())) + 1:]).strip() if title != video.stem \
        else text.strip()
    tags = [t.strip() for t in tags_part.replace("\n", ",").split(",") if t.strip()]
    return Post(str(video), clean_title(title), clean_description(rest), fit_tags(tags))


def clean_title(t: str) -> str:
    t = t.replace("<", "").replace(">", "").strip()
    return t if len(t) <= 100 else t[:99].rstrip() + "…"


def clean_description(d: str) -> str:
    d = d.replace("<", "‹").replace(">", "›")          # YouTube refuses < and > in a description
    while len(d.encode("utf-8")) > 5000:
        d = d[:-50]
    return d


def fit_tags(tags: list[str]) -> list[str]:
    """YouTube allows 500 characters of tags (a tag with a space counts 2 more, for its quotes)."""
    out, total = [], 0
    for t in tags:
        cost = len(t) + (2 if " " in t else 0) + (1 if out else 0)
        if total + cost > 500:
            break
        out.append(t)
        total += cost
    return out


def thumbnail_jpeg(src: str | Path, out: Path) -> Path:
    """1280x720 JPEG under YouTube's 2 MB limit."""
    from PIL import Image
    im = Image.open(src)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        flat = Image.new("RGB", im.size, (0, 0, 0))
        flat.paste(im, mask=im.getchannel("A"))
        im = flat
    im = im.convert("RGB").resize((1280, 720), Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    for q in (92, 85, 78, 70, 60):
        im.save(out, "JPEG", quality=q)
        if out.stat().st_size < 2_000_000:
            break
    return out


# ------------------------------------------------------------------ sign-in
def ready() -> bool:
    return CLIENT_SECRET.exists()


def signed_in() -> bool:
    return TOKEN.exists()


def credentials(interactive: bool = True):
    """Saved sign-in, refreshed; else (interactive) Google's sign-in page in the browser, once."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    creds = None
    if TOKEN.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            TOKEN.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except Exception:
            creds = None
    if not interactive:
        raise RuntimeError(_("Not signed in to YouTube."))
    if not CLIENT_SECRET.exists():
        raise FileNotFoundError(_("Put client_secret.json in {folder} first (README: Publish on YouTube).").format(folder=YT_DIR))
    from google_auth_oauthlib.flow import InstalledAppFlow
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent",
                                  success_message=_("Signed in. You can close this tab and go back to Video Maker."))
    YT_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN.write_text(creds.to_json(), encoding="utf-8")
    return creds


def service(interactive: bool = True):
    from googleapiclient.discovery import build
    return build("youtube", "v3", credentials=credentials(interactive), cache_discovery=False)


def playlists(yt) -> list[tuple[str, str]]:
    """(id, title) of the channel's playlists."""
    out, token = [], None
    while True:
        r = yt.playlists().list(part="snippet", mine=True, maxResults=50, pageToken=token).execute()
        out += [(i["id"], i["snippet"]["title"]) for i in r.get("items", [])]
        token = r.get("nextPageToken")
        if not token:
            return out


def channel(yt) -> str:
    r = yt.channels().list(part="snippet", mine=True).execute()
    items = r.get("items", [])
    return items[0]["snippet"]["title"] if items else ""


# ------------------------------------------------------------------ upload
class Cancelled(Exception):
    """The upload was stopped. .removed: the ids of the half-uploaded videos deleted from the channel;
    .left: True when YouTube may still show one (it couldn't be found to delete)."""

    def __init__(self, removed=(), left=False):
        super().__init__("cancelled")
        self.removed, self.left = list(removed), left


LOG = YT_DIR / "upload.log"


def log(line: str):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + line + "\n")
    except OSError:
        pass


def abandon(yt, req, title: str, since: float, progress=lambda frac, msg: None) -> tuple[list[str], bool]:
    """After a cancel: close the upload session, then delete the half-uploaded video YouTube already made for it
    (same title, created after `since`). Returns (deleted ids, still_there)."""
    uri = getattr(req, "resumable_uri", None)
    if uri:
        try:
            resp, _x = req.http.request(uri, method="DELETE")
            log(f"cancel: session closed ({resp.status})")
        except Exception as e:
            log(f"cancel: closing the session failed: {e}")
    try:
        uploads = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0][
            "contentDetails"]["relatedPlaylists"]["uploads"]
    except Exception as e:
        log(f"cancel: no uploads list: {e}")
        return [], True
    from datetime import datetime, timezone
    deleted = []
    for attempt in range(8):                       # the half video can take a few seconds to show up
        progress(0.0, _("Removing the unfinished upload from YouTube…"))
        try:
            items = yt.playlistItems().list(part="snippet", playlistId=uploads, maxResults=15).execute().get("items", [])
        except Exception as e:
            log(f"cancel: listing uploads failed: {e}")
            items = []
        for it in items:
            sn = it["snippet"]
            vid = sn.get("resourceId", {}).get("videoId")
            try:
                when = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00")).timestamp()
            except Exception:
                when = 0
            if vid and vid not in deleted and sn.get("title") == title and when >= since - 120:
                try:
                    yt.videos().delete(id=vid).execute()
                    deleted.append(vid)
                    log(f"cancel: deleted the unfinished video {vid}")
                except Exception as e:
                    log(f"cancel: deleting {vid} failed: {_reason(e)}")
        if deleted:
            return deleted, False
        time.sleep(3)
    log("cancel: no unfinished video found to delete")
    return [], True


def _mb(n: float) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def upload(yt, post: Post, progress=lambda frac, msg: None, cancel=None) -> dict:
    """Upload, then thumbnail and playlist. Returns {"id", "url", "warnings"}; writes <video>.youtube.json.
    cancel: a threading.Event; set it to stop between two pieces (raises Cancelled)."""
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    status = {"privacyStatus": post.privacy, "selfDeclaredMadeForKids": False, "embeddable": True}
    if post.publish_at:
        status.update(privacyStatus="private", publishAt=post.publish_at)
    body = {"snippet": {"title": post.title, "description": post.description, "tags": post.tags,
                        "categoryId": post.category, "defaultLanguage": post.language,
                        "defaultAudioLanguage": post.language},
            "status": status}
    # 4 MB pieces: the percentage moves often and Cancel answers within a few seconds
    media = MediaFileUpload(post.video, chunksize=4 * 1024 * 1024, resumable=True, mimetype="video/*")
    total = max(1, os.path.getsize(post.video))
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media, notifySubscribers=True)
    resp, tries = None, 0
    progress(0.0, _("Uploading 0 of {total}…").format(total=_mb(total)))
    t0 = time.time()
    log(f"upload start: {post.video} ({total} bytes) \"{post.title}\"")
    while resp is None:
        if cancel is not None and cancel.is_set():
            log("upload cancelled by the user")
            removed, left = abandon(yt, req, post.title, t0, progress)
            raise Cancelled(removed, left)
        try:
            st, resp = req.next_chunk()
            if st:
                sent, dt = st.resumable_progress, max(0.001, time.time() - t0)
                speed = sent / dt
                left = (total - sent) / speed if speed > 0 else 0
                m, sec = divmod(int(left), 60)
                h, m = divmod(m, 60)
                eta = (_("{h} h {m} min").format(h=h, m=f"{m:02d}") if h
                       else _("{m} min {s} s").format(m=m, s=f"{sec:02d}") if m else _("{s} s").format(s=sec))
                progress(sent / total, _("{sent} of {total}  ·  {speed} Mbit/s  ·  {eta} left").format(
                    sent=_mb(sent), total=_mb(total), speed=f"{speed * 8 / 1e6:.1f}", eta=eta))
                log(f"  confirmed {sent} / {total} ({sent / total * 100:.1f} %) after {dt:.1f} s")
            tries = 0
        except HttpError as e:
            if e.resp.status in (500, 502, 503, 504) and tries < 5:
                tries += 1
                time.sleep(2 ** tries)
                continue
            raise
        except (ConnectionError, TimeoutError, OSError):
            if tries < 5:
                tries += 1
                time.sleep(2 ** tries)
                continue
            raise
    vid = resp["id"]
    log(f"upload done: {vid} after {time.time() - t0:.0f} s")
    warnings = []
    if post.thumbnail and Path(post.thumbnail).exists():
        progress(1.0, _("Thumbnail…"))
        try:
            jpg = thumbnail_jpeg(post.thumbnail, YT_DIR / "thumb.jpg")
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(jpg), mimetype="image/jpeg")).execute()
        except HttpError as e:
            warnings.append(_("thumbnail not set (is the channel verified for custom thumbnails?): {reason}").format(
                reason=_reason(e)))
    if post.playlist:
        progress(1.0, _("Playlist…"))
        try:
            yt.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": post.playlist, "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
        except HttpError as e:
            warnings.append(_("not added to the playlist: {reason}").format(reason=_reason(e)))
    out = {"id": vid, "url": f"https://youtu.be/{vid}", "studio": f"https://studio.youtube.com/video/{vid}/edit",
           "title": post.title, "privacy": status["privacyStatus"], "publish_at": post.publish_at,
           "uploaded": time.strftime("%Y-%m-%d %H:%M:%S"), "warnings": warnings}
    record(post.video, out)
    return out


def _reason(e) -> str:
    try:
        return json.loads(e.content.decode())["error"]["message"]
    except Exception:
        return str(e)[:200]


def record_path(video: str | Path) -> Path:
    return Path(video).with_suffix(".youtube.json")


def record(video, info: dict):
    record_path(video).write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")


def published(video: str | Path) -> dict | None:
    """The upload already made for this video (so it isn't uploaded twice)."""
    try:
        return json.loads(record_path(video).read_text(encoding="utf-8"))
    except Exception:
        return None
