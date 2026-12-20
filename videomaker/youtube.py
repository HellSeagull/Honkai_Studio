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
class UploadFailed(Exception):
    """The video upload failed after its retries. .error: the cause; .removed: ids of the half-uploaded videos
    deleted from the channel; .left: True when one may still be there (check YouTube Studio → Content)."""

    def __init__(self, error: BaseException, removed=(), left=False):
        super().__init__(str(error))
        self.error, self.removed, self.left = error, list(removed), left


STUDIO_CONTENT = "https://studio.youtube.com/"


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


FINISHED: set[str] = set()                         # ids of the uploads finished in this session: never deleted


def finished_ids(video=None) -> set[str]:
    """Video ids known to be finished uploads: this session's, plus every <video>.youtube.json record in the
    folder of `video` (an earlier upload of a video with the same title)."""
    ids = set(FINISHED)
    if video:
        try:
            for f in Path(video).parent.glob("*.youtube.json"):
                try:
                    vid = json.loads(f.read_text(encoding="utf-8")).get("id")
                except Exception:
                    continue
                if vid:
                    ids.add(vid)
        except OSError:
            pass
    return ids


def _session_video_id(error=None) -> str | None:
    """The video id of the failed upload session, when YouTube gave one (a video resource in the error's body).
    The resumable session itself only returns the id once the upload is complete."""
    try:
        data = json.loads(error.content.decode())
        if isinstance(data, dict) and data.get("kind") == "youtube#video" and data.get("id"):
            return data["id"]
    except Exception:
        pass
    return None


def _unfinished(yt, vid: str) -> bool:
    """False when YouTube says the video is a finished upload (processed); True if unfinished / processing,
    or when its status can't be read (it is then judged by title, time and the finished ids only)."""
    try:
        items = yt.videos().list(part="status", id=vid).execute().get("items", [])
    except Exception:
        return True
    return not items or items[0].get("status", {}).get("uploadStatus") != "processed"


def abandon(yt, req, title: str, since: float, progress=lambda frac, msg: None, video=None,
            own_id: str | None = None) -> tuple[list[str], bool]:
    """After a cancel or a failure: close the upload session, then delete the half-uploaded video YouTube made
    for it. Only one video is deleted: own_id when the session gave it, else the newest upload with the same title
    created after `since` that is not a finished upload (never this session's finished ones nor any id recorded in
    a .youtube.json next to `video`) and not processed. Returns (deleted ids, still_there)."""
    uri = getattr(req, "resumable_uri", None)
    if uri:
        try:
            resp, _x = req.http.request(uri, method="DELETE")
            log(f"cancel: session closed ({resp.status})")
        except Exception as e:
            log(f"cancel: closing the session failed: {e}")
    keep = finished_ids(video)
    if own_id:
        if own_id in keep:
            log(f"cancel: {own_id} is a finished upload, not deleted")
            return [], False
        try:
            yt.videos().delete(id=own_id).execute()
            log(f"cancel: deleted the unfinished video {own_id}")
            return [own_id], False
        except Exception as e:
            log(f"cancel: deleting {own_id} failed: {_reason(e)}")
            return [], True
    try:
        uploads = yt.channels().list(part="contentDetails", mine=True).execute()["items"][0][
            "contentDetails"]["relatedPlaylists"]["uploads"]
    except Exception as e:
        log(f"cancel: no uploads list: {e}")
        return [], True
    from datetime import datetime
    for attempt in range(8):                       # the half video can take a few seconds to show up
        progress(0.0, _("Removing the unfinished upload from YouTube…"))
        try:
            items = yt.playlistItems().list(part="snippet", playlistId=uploads, maxResults=15).execute().get("items", [])
        except Exception as e:
            log(f"cancel: listing uploads failed: {e}")
            items = []
        found = []
        for it in items:
            sn = it["snippet"]
            vid = sn.get("resourceId", {}).get("videoId")
            try:
                when = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00")).timestamp()
            except Exception:
                when = 0
            if vid and vid not in keep and sn.get("title") == title and when >= since - 120:
                found.append((when, vid))
        for _when, vid in sorted(found, reverse=True):          # newest first; only one is deleted
            if not _unfinished(yt, vid):
                log(f"cancel: {vid} is a finished upload, not deleted")
                continue
            try:
                yt.videos().delete(id=vid).execute()
                log(f"cancel: deleted the unfinished video {vid}")
                return [vid], False
            except Exception as e:
                log(f"cancel: deleting {vid} failed: {_reason(e)}")
                return [], True
        time.sleep(3)
    log("cancel: no unfinished video found to delete")
    return [], True


def _mb(n: float) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def upload(yt, post: Post, progress=lambda frac, msg: None, cancel=None) -> dict:
    """Upload, then thumbnail and playlist. Returns {"id", "url", "warnings"}; writes <video>.youtube.json as soon
    as YouTube returns the video id (before the thumbnail and playlist: never uploaded twice), again with warnings.
    cancel: a threading.Event; set it to stop between two pieces (raises Cancelled). A failure after the retries
    raises UploadFailed (the half-uploaded video is deleted when it can be found)."""
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
    try:
        from httplib2 import HttpLib2Error         # httplib2's "server not found" etc. are not OSErrors
    except ImportError:                            # pragma: no cover
        HttpLib2Error = OSError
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
            removed, left = abandon(yt, req, post.title, t0, progress, video=post.video)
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
            _failed(yt, req, post, t0, e, progress)
        except (ConnectionError, TimeoutError, OSError, HttpLib2Error) as e:
            if tries < 5:
                tries += 1
                log(f"  network error, retry {tries}/5: {e}")
                time.sleep(2 ** tries)
                continue
            _failed(yt, req, post, t0, e, progress)
    vid = resp["id"]
    FINISHED.add(vid)                              # a later failed upload with the same title never deletes it
    log(f"upload done: {vid} after {time.time() - t0:.0f} s")
    warnings = []
    out = {"id": vid, "url": f"https://youtu.be/{vid}", "studio": f"https://studio.youtube.com/video/{vid}/edit",
           "title": post.title, "privacy": status["privacyStatus"], "publish_at": post.publish_at,
           "uploaded": time.strftime("%Y-%m-%d %H:%M:%S"), "warnings": warnings}
    _save_record(post.video, out)                  # the video is on YouTube now: never upload it again
    if post.thumbnail and Path(post.thumbnail).exists():
        progress(1.0, _("Thumbnail…"))
        try:
            jpg = thumbnail_jpeg(post.thumbnail, YT_DIR / "thumb.jpg")
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(jpg), mimetype="image/jpeg")).execute()
        except Exception as e:                     # the video is up: a step after it only gives a warning
            log(f"thumbnail failed: {_reason(e)}")
            # YouTube refusing it (403: custom thumbnails need a verified channel) vs. anything else (network…)
            refused = isinstance(e, HttpError) and getattr(e.resp, "status", None) == 403
            text = (_("thumbnail not set (is the channel verified for custom thumbnails?): {reason}") if refused
                    else _("thumbnail not set: {reason}"))
            warnings.append(text.format(reason=_reason(e)))
    if post.playlist:
        progress(1.0, _("Playlist…"))
        try:
            yt.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": post.playlist, "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
        except Exception as e:
            log(f"playlist failed: {_reason(e)}")
            warnings.append(_("not added to the playlist: {reason}").format(reason=_reason(e)))
    if warnings:
        _save_record(post.video, out)
    return out


def _save_record(video, out: dict):
    """Writes <video>.youtube.json; if that fails the upload still counts (a warning says the guard is missing)."""
    try:
        record(video, out)
    except OSError as e:
        log(f"record failed: {e}")
        msg = _("couldn't save {name} ({error}): don't publish this video again, it is on YouTube").format(
            name=record_path(video).name, error=e)
        if msg not in out["warnings"]:
            out["warnings"].append(msg)


def _failed(yt, req, post: Post, since: float, error: BaseException, progress):
    """The upload gave up: delete the half-uploaded video YouTube may have made, then raise UploadFailed."""
    log(f"upload failed: {_reason(error)}")
    if not getattr(req, "resumable_uri", None):    # no upload session yet: YouTube made no video
        raise UploadFailed(error, [], False) from error
    try:
        removed, left = abandon(yt, req, post.title, since, progress, video=post.video,
                                own_id=_session_video_id(error))
    except Exception as e:                         # offline: nothing could be checked
        log(f"failed upload: cleanup impossible: {e}")
        removed, left = [], True
    raise UploadFailed(error, removed, left) from error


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
