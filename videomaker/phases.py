"""Phase study: find the phases of a fight recording (Phase 1, Transition, Phase 2, Mobs...).

How it works
  1. scan()    decodes the video at 640x360, FPS frames per second, and keeps for each frame a few small
               pictures (grey 160x90, colour 64x36, the boss-bar strip) plus a thumbnail for the window.
  2. features  turns those into numbers that describe the HUD:
               - which HUD parts are on screen. Each video learns its own HUD shape: pixels that have an edge
                 in most frames (skill buttons, HP bars, score...) are the HUD; a frame is then scored by how
                 much of that shape it shows, per screen area. Cutscenes and ult animations score ~0.
               - the boss-bar strip at the top (boss name, bar colours), the overall colours, motion,
                 and where in the video the frame is.
  3. detect()  compares every frame with the frames of the videos you labelled and saved to the library
               (nearest neighbours), then picks the most likely sequence of phases with a duration-aware
               Viterbi pass: phases follow the order seen in the library (Phase 1 -> Transition -> Phase 2)
               and can't be shorter than about half their shortest labelled length, so a 3 s ult
               animation doesn't become a Transition.
  Boss phase dots: the red/grey dots after the boss name count its phases (no dots = 1 phase, red = phases
  left including the current one), so Phase = total - red + 1. They are read at 1280x720 during the scan
  and fence the detection in: a frame showing Phase 2's dots can only be Phase 2 or the Transition into it,
  and phases beyond the dot count are never used.
  Stage counter: "Current 1/2" under the pause button. A fight with mobs before the boss has 2 stages
  (1/2 = mobs, 2/2 = boss); a boss-only fight shows 1/1. Read during the scan by matching the text
  against the templates below: frames of an earlier stage can only be Mobs, frames of the last stage never.
  With an empty library detect() splits the video where the HUD appears/disappears and names the parts
  from the dots where it can ("?" elsewhere).

Storage (next to rules.json):
  study/library/<PRESET>/<id>.json   segments you saved, the video path, length
  study/library/<PRESET>/<id>.npz    the scanned frame data (kept even if the video is moved or deleted)
  study/cache/<id>/                   thumbnails + scan data of videos not (yet) saved; safe to delete
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from .engine import FFMPEG, NO_WINDOW, probe

FPS = 4                     # frames studied per second of video
W, H = 640, 360             # decode size
THUMB = (480, 270)          # thumbnail size kept for the window
GRAY_DS = 4                 # grey picture = 160x90
RGB_DS = 10                 # colour picture = 64x36
STRIP = (0.28, 0.0, 0.67, 0.075)   # boss name + boss HP bar (x0, y0, x1, y1 as fractions of the frame)
STRIP_DS = 2                # strip kept at half the decode size
FEATURE_VERSION = 1
SCAN_VERSION = 3            # 2: boss phase dots read during the scan, 3: stage counter too
UNKNOWN = "?"
# boss name row (name + phase dots) read at 1280x720: x, y, width, height in pixels
DOT_ROW = (358, 4, 500, 28)
# "Current 1/2" stage counter under the pause button, at 1280x720: x, y, width, height
STAGE_BOX = (90, 8, 160, 32)
MOBS_RE = re.compile(r"^mob", re.I)     # the label of the mob stage ("Mobs")

STUDY_DIR = Path(__file__).resolve().parent.parent / "study"
LIBRARY_DIR = STUDY_DIR / "library"
CACHE_DIR = STUDY_DIR / "cache"

# HUD areas, as fractions of the frame (measured on Honkai Impact 3rd at 16:9)
REGIONS = {
    "boss": (0.28, 0.00, 0.67, 0.07),     # boss name + HP bar
    "score": (0.00, 0.00, 0.20, 0.20),    # pause, floor, score, bonus pts
    "timer": (0.82, 0.00, 1.00, 0.07),    # in-game timer, ping
    "player": (0.28, 0.87, 0.67, 1.00),   # player HP / SP bars
    "skills": (0.83, 0.62, 1.00, 1.00),   # attack / evade / ult buttons
    "stick": (0.05, 0.72, 0.20, 0.95),    # joystick
    "team": (0.88, 0.30, 1.00, 0.62),     # switch portraits
    "center": (0.20, 0.20, 0.80, 0.80),   # banners / mechanic text
}

PALETTE = ["#4fa3ff", "#ecc985", "#ff6b8b", "#5fd38d", "#b48cff", "#ff9f43", "#3fd0d4", "#e85fd3", "#9aa5b1"]
UNKNOWN_COLOR = "#4a4570"


def fmt_time(sec: float, precise=False) -> str:
    m, s = divmod(max(0.0, sec), 60)
    return f"{int(m)}:{s:04.1f}" if precise else f"{int(m)}:{int(s):02d}"


# ------------------------------------------------------------------ phases from rules.json
def phase_list(preset_cfg: dict) -> list[tuple[str, str]]:
    """[(name, colour)] from a preset's "phases" (strings or {name, color})."""
    out = []
    for i, p in enumerate(preset_cfg.get("phases", [])):
        if isinstance(p, str):
            out.append((p, PALETTE[i % len(PALETTE)]))
        elif isinstance(p, dict) and p.get("name"):
            out.append((p["name"], p.get("color") or PALETTE[i % len(PALETTE)]))
    return out


# ------------------------------------------------------------------ boss phase dots
def read_dots(row: np.ndarray) -> tuple[int, int] | None:
    """(red dots, all dots) in the boss-name row (28x500 RGB at 1280x720), or None if no dot row is seen.
    Red dots: bright red with glow. Spent dots: light grey, at the same spacing after the red ones.
    The row must follow white text (the boss name), which keeps red effects out."""
    a = row.astype(np.int16)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    red = (r > 170) & (g < 120) & (b < 120) & (r - g > 90)
    band = slice(5, 24)
    cols = red[band].sum(0)
    outside = red[:4].sum(0) + red[25:].sum(0)
    blobs = []
    x = 0
    while x < len(cols):
        if cols[x] < 2:
            x += 1
            continue
        x0 = x
        while x < len(cols) and cols[x] >= 1:
            x += 1
        w = x - x0
        if 4 <= w <= 16 and outside[x0:x].sum() <= 2 and red[band, x0:x].sum() >= 12:
            ys = np.nonzero(red[band, x0:x].any(1))[0]
            if 4 <= ys.max() - ys.min() + 1 <= 14:
                blobs.append(((x0 + x) / 2, ys.mean() + 5))
    if not blobs or len(blobs) > 5:
        return None
    if len(blobs) >= 2:
        d = np.diff([c for c, _ in blobs])
        if d.max() > 26 or d.min() < 10:
            return None
        sp = float(np.median(d))
    else:
        sp = 16.5
    cx0, cy = blobs[0]
    cy = int(round(cy))
    if cy < 5 or cy > a.shape[0] - 6:
        return None
    left = a[cy - 7:cy + 7, max(0, int(cx0) - 70):max(1, int(cx0) - 8)]
    if ((left[..., 0] > 200) & (left[..., 1] > 200) & (left[..., 2] > 200)).sum() < 15:
        return None
    grey_n = 0
    cx = blobs[-1][0]
    for _ in range(4):
        cx += sp
        x0, x1 = int(cx - 5), int(cx + 6)
        if x0 < 4 or x1 + 4 > a.shape[1]:
            break
        win = a[cy - 5:cy + 6, x0:x1]
        v = win.mean(-1)
        sat = win.max(-1) - win.min(-1)
        ring = np.concatenate([a[cy - 5:cy + 6, x0 - 4:x0].reshape(-1, 3), a[cy - 5:cy + 6, x1:x1 + 4].reshape(-1, 3)])
        if ((v > 110) & (sat < 45)).sum() >= 12 and v[3:8, 3:8].mean() > ring.mean() + 25:
            grey_n += 1
        else:
            break
    return len(blobs), len(blobs) + grey_n


# Stage counter text ("Current" excluded) as cyan pixels, 16x34, cut at STAGE_ROWS/STAGE_COLS of the
# STAGE_BOX crop. Made from the average of the library videos. Add a template here for a new count (1/3...).
STAGE_ROWS, STAGE_COLS = (11, 27), (62, 96)
_STAGE_TEXT = {
    (1, 1): """
..................................
.......###..........###...........
......####.....##.#####...........
......####....###.#####...........
.......###....##....###...........
........##....##....###...........
........##....##....###...........
........##...##.....###...........
........##...##.....###...........
........##..##......###...........
........##..##......###...........
........##..##......###...........
........##..##......###...........
..................................
..................................
..................................""",
    (1, 2): """
..................................
.......###.........#####..........
......####.....##.######..........
......####....###.###.###.........
.......###....##..###.###.........
........##....##......###.........
........##....##......##..........
........##...##......###..........
........##...##.....###...........
........##..##.....###............
........##..##.....###............
........##..##....######..........
........##..##....######..........
..................................
..................................
..................................""",
    (2, 2): """
..................................
......######.........#####........
......######.....##.#######.......
......##.###....###.###.###.......
......##..##....##..###.###.......
.........###....##......###.......
.........###....##......##........
........###....##......###........
........###....##.....###.........
......####....##.....###..........
......####....##....####..........
......######..##....#######.......
......#######.##....#######.......
..................................
..................................
..................................""",
}
STAGE_TEMPLATES = {k: np.array([[c == "#" for c in row] for row in v.strip().splitlines()])
                   for k, v in _STAGE_TEXT.items()}


def _cyan(a: np.ndarray) -> np.ndarray:
    a = a.astype(np.int16)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    return (b > 150) & (g > 120) & (b - r > 70)


def read_stage(box: np.ndarray) -> tuple[int, int] | None:
    """(current stage, stages) from the counter crop (32x160 RGB at 1280x720), or None if unreadable.
    The word "Current" must be there (cyan); the digits are matched against STAGE_TEMPLATES, allowing
    a pixel or two of shift, and the best match must be clearly better than the others."""
    m = _cyan(box)
    if m[11:26, 10:58].sum() < 100 or m.sum() > 1500:     # no "Current", or a cyan flash over everything
        return None
    (r0, r1), (c0, c1) = STAGE_ROWS, STAGE_COLS
    scores = {}
    for key, t in STAGE_TEMPLATES.items():
        best = 0.0
        for dy in (-1, 0, 1):
            for dx in (-2, -1, 0, 1, 2):
                if r0 + dy < 0 or c0 + dx < 0 or r1 + dy > m.shape[0] or c1 + dx > m.shape[1]:
                    continue
                w = m[r0 + dy:r1 + dy, c0 + dx:c1 + dx]
                uni = (w | t).sum()
                if uni:
                    best = max(best, (w & t).sum() / uni)
        scores[key] = best
    ranked = sorted(scores, key=scores.get, reverse=True)
    if scores[ranked[0]] < 0.45 or (len(ranked) > 1 and scores[ranked[0]] - scores[ranked[1]] < 0.08):
        return None
    return ranked[0]


def stage_info(stage: np.ndarray | None) -> tuple[int | None, int | None, int | None]:
    """(stages, last frame read as an earlier stage, first frame read as the last stage) from the per-frame
    readings; (None, None, None) when the counter is hardly ever readable. Readings are fitted so the
    stage only goes up (a misread doesn't move the change)."""
    if stage is None:
        return None, None, None
    seen = stage[:, 1] > 0
    if seen.sum() < 8:
        return None, None, None
    vals, cnt = np.unique(stage[seen, 1], return_counts=True)
    total = int(vals[np.argmax(cnt)])
    idx = np.nonzero(seen & (stage[:, 1] == total))[0]
    if total == 1 or len(idx) < 8:
        return total, None, (int(idx[0]) if len(idx) else None)
    last = stage[idx, 0] >= total
    # change point c: readings before c should be earlier stages, from c on the last one
    early_bad = np.concatenate([[0], np.cumsum(last)])            # last-stage readings before c
    late_bad = np.concatenate([np.cumsum((~last)[::-1])[::-1], [0]])  # earlier readings from c on
    c = int(np.argmin(early_bad + late_bad))
    last_early = int(idx[c - 1]) if c > 0 else None
    first_last = int(idx[c]) if c < len(idx) else None
    return total, last_early, first_last


PHASE_RE = re.compile(r"^phase\s*(\d+)$", re.I)


def phase_number(label: str) -> int | None:
    m = PHASE_RE.match(label.strip())
    return int(m[1]) if m else None


def dot_phases(dots: np.ndarray) -> tuple[int | None, np.ndarray]:
    """(number of phases of the boss or None if unknown, per-frame phase number 0 = no reading).
    The total is the most common dot count; red readings become Phase = total - red + 1, smoothed so
    the phase never goes back (a dot hidden by an effect for a moment doesn't count)."""
    n = len(dots)
    seen = dots[:, 0] > 0
    if seen.sum() < 3:
        return None, np.zeros(n, np.int8)
    tot = dots[seen, 1]
    vals, cnt = np.unique(tot, return_counts=True)
    total = int(vals[cnt == cnt.max()].max())
    # trust only complete rows (red + grey = the boss's dot count): a red effect beside the name reads
    # as a lone "1 of 1" dot
    seen = seen & (dots[:, 1] == total)
    if seen.sum() < 3:
        return None, np.zeros(n, np.int8)
    raw = np.where(seen, np.clip(total - dots[:, 0] + 1, 1, total), 0)
    # monotone fit over the readings: cost 1 per disagreeing reading, phases only go up
    idx = np.nonzero(seen)[0]
    obs = raw[idx]
    K = total
    cost = np.zeros((len(idx), K))
    back = np.zeros((len(idx), K), np.int64)
    for j, o in enumerate(obs):
        miss = np.array([0.0 if k + 1 == o else 1.0 for k in range(K)])
        if j == 0:
            cost[j] = miss
            continue
        best_prev = np.minimum.accumulate(cost[j - 1])
        arg_prev = np.array([int(np.argmin(cost[j - 1][:k + 1])) for k in range(K)])
        cost[j] = best_prev + miss
        back[j] = arg_prev
    k = int(np.argmin(cost[-1]))
    fit = np.zeros(len(idx), np.int64)
    for j in range(len(idx) - 1, -1, -1):
        fit[j] = k + 1
        k = back[j, k]
    out = np.zeros(n, np.int8)
    out[idx] = fit
    return total, out


# ------------------------------------------------------------------ segments
@dataclass
class Segment:
    start: float
    end: float
    label: str

    @property
    def length(self) -> float:
        return self.end - self.start


def frames_to_segments(labels: list[str], fps: float, duration: float) -> list[Segment]:
    segs: list[Segment] = []
    for i, lab in enumerate(labels):
        t = i / fps
        if segs and segs[-1].label == lab:
            continue
        if segs:
            segs[-1].end = t
        segs.append(Segment(t, duration, lab))
    if segs:
        segs[0].start = 0.0
        segs[-1].end = duration
    return segs


def segments_to_frames(segs: list[Segment], n: int, fps: float) -> list[str]:
    out = [UNKNOWN] * n
    for s in segs:
        a = max(0, int(round(s.start * fps)))
        b = min(n, int(round(s.end * fps)))
        out[a:b] = [s.label] * (b - a)
    return out


def timecodes(segs: list[Segment], offset: float = 0.0) -> str:
    return "\n".join(f"{fmt_time(s.start + offset)} - {s.label}" for s in segs if s.label != UNKNOWN)


# ------------------------------------------------------------------ scanning
@dataclass
class Scan:
    video: str
    vid: str                      # id: file name + hash of path/size/date
    fps: float
    duration: float
    gray: np.ndarray              # (n, 90, 160) uint8
    rgb: np.ndarray               # (n, 36, 64, 3) uint8
    strip: np.ndarray             # (n, h, w, 3) uint8
    thumb_dir: Path
    dots: np.ndarray | None = None  # (n, 2) int8: red dots, all dots (0, 0 = not seen)
    stage: np.ndarray | None = None  # (n, 2) int8: current stage, stages (0, 0 = not read)

    @property
    def n(self) -> int:
        return len(self.gray)

    def thumb(self, i: int) -> Path:
        return self.thumb_dir / f"{i:06d}.jpg"

    def save_npz(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, gray=self.gray, rgb=self.rgb, strip=self.strip,
                            dots=self.dots if self.dots is not None else np.zeros((self.n, 2), np.int8),
                            stage=self.stage if self.stage is not None else np.zeros((self.n, 2), np.int8),
                            meta=np.array(json.dumps({"video": self.video, "vid": self.vid, "fps": self.fps,
                                                      "duration": self.duration,
                                                      "scan_version": SCAN_VERSION})))

    @classmethod
    def load_npz(cls, path: Path) -> "Scan":
        d = np.load(path)
        m = json.loads(str(d["meta"]))
        s = cls(m["video"], m["vid"], m["fps"], m["duration"], d["gray"], d["rgb"], d["strip"],
                CACHE_DIR / m["vid"] / "thumbs", d["dots"] if "dots" in d.files else None,
                d["stage"] if "stage" in d.files else None)
        s.version = m.get("scan_version", 1)
        return s


def video_id(path: str | Path) -> str:
    p = Path(path)
    st = p.stat()
    h = hashlib.sha1(f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:8]
    stem = re.sub(r"[^\w.-]+", "_", p.stem)[:40]
    return f"{stem}__{h}"


class ScanCancelled(Exception):
    pass


def scan(video: str | Path, progress: Callable[[float, str], None] | None = None,
         cancel: Callable[[], bool] | None = None) -> Scan:
    """Decode the video (or reuse the cached / library scan) and return its frame data."""
    from PIL import Image

    video = str(video)
    vid = video_id(video)
    cache = CACHE_DIR / vid
    thumbs = cache / "thumbs"
    for npz in (cache / "scan.npz", *LIBRARY_DIR.glob(f"*/{vid}.npz")):
        if npz.exists():
            s = Scan.load_npz(npz)
            if s.thumb(s.n - 1).exists() and s.version >= SCAN_VERSION:
                s.video = video
                return s
            # thumbnails cleaned or an older scan (no phase dots / stage counter): decode again

    duration = probe(video).duration or 0
    expected = max(1, int(duration * FPS))
    thumbs.mkdir(parents=True, exist_ok=True)
    sx0, sy0, sx1, sy1 = (int(STRIP[0] * W), int(STRIP[1] * H), int(STRIP[2] * W), int(STRIP[3] * H))
    dx, dy, dw, dh = DOT_ROW
    kx, ky, kw, kh = STAGE_BOX
    # one pass: the 640x360 frame with the boss-name row and the stage counter at 1280x720 stacked under it
    # (padded to 640 wide)
    vf = (f"[0:v:0]fps={FPS},split[a][b];[a]scale={W}:{H}:flags=area[a2];"
          f"[b]scale=1280:720:flags=area,split[b1][c1];"
          f"[b1]crop={dw}:{dh}:{dx}:{dy},pad={W}:{dh}[b2];[c1]crop={kw}:{kh}:{kx}:{ky},pad={W}:{kh}[c2];"
          f"[a2][b2][c2]vstack=inputs=3[out]")
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", video, "-filter_complex", vf, "-map", "[out]",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    gray, rgb, strip, dots, stage = [], [], [], [], []
    size = W * (H + dh + kh) * 3
    t0 = time.time()
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            if cancel and cancel():
                raise ScanCancelled()
            full = np.frombuffer(buf, np.uint8).reshape(H + dh + kh, W, 3)
            f = full[:H]
            dots.append(read_dots(full[H:H + dh, :dw]) or (0, 0))
            stage.append(read_stage(full[H + dh:, :kw]) or (0, 0))
            i = len(gray)
            g = f.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
            gray.append(g.reshape(H // GRAY_DS, GRAY_DS, W // GRAY_DS, GRAY_DS).mean((1, 3)).astype(np.uint8))
            rgb.append(f.reshape(H // RGB_DS, RGB_DS, W // RGB_DS, RGB_DS, 3).mean((1, 3)).astype(np.uint8))
            st = f[sy0:sy1 - (sy1 - sy0) % STRIP_DS, sx0:sx1 - (sx1 - sx0) % STRIP_DS]
            strip.append(st.reshape(st.shape[0] // STRIP_DS, STRIP_DS, st.shape[1] // STRIP_DS, STRIP_DS, 3)
                         .mean((1, 3)).astype(np.uint8))
            Image.fromarray(f).resize(THUMB, Image.BILINEAR).save(thumbs / f"{i:06d}.jpg", quality=82)
            if progress and i % 8 == 0:
                el = time.time() - t0
                frac = min(0.999, (i + 1) / expected)
                left = el / frac - el if frac > 0.02 else 0
                progress(frac, f"Scanning {Path(video).name}: {fmt_time(i / FPS)} / {fmt_time(duration)}"
                               + (f"  (~{left:.0f}s left)" if left else ""))
    except BaseException:
        proc.kill()
        raise
    finally:
        proc.stdout.close()
    err = proc.stderr.read().decode("utf-8", "replace")
    proc.wait()
    if not gray:
        raise RuntimeError(f"Could not read any frame from {video}\n{err[-800:]}")
    s = Scan(video, vid, FPS, duration or len(gray) / FPS, np.stack(gray), np.stack(rgb), np.stack(strip), thumbs,
             np.array(dots, np.int8), np.array(stage, np.int8))
    s.version = SCAN_VERSION
    s.save_npz(cache / "scan.npz")
    if progress:
        progress(1.0, f"Scanned {len(gray)} frames in {time.time() - t0:.0f}s")
    return s


# ------------------------------------------------------------------ features
def _edges(gray: np.ndarray) -> np.ndarray:
    g = gray.astype(np.int16)
    dx = np.zeros_like(g)
    dy = np.zeros_like(g)
    dx[:, :, 1:] = np.abs(g[:, :, 1:] - g[:, :, :-1])
    dy[:, 1:, :] = np.abs(g[:, 1:, :] - g[:, :-1, :])
    return (dx + dy) > 22


def _region_slices(shape_hw, box):
    h, w = shape_hw
    x0, y0, x1, y1 = box
    return slice(int(y0 * h), max(int(y0 * h) + 1, int(y1 * h))), slice(int(x0 * w), max(int(x0 * w) + 1, int(x1 * w)))


def hud_scores(s: Scan) -> tuple[np.ndarray, np.ndarray]:
    """(per-frame HUD score per region (n, R), overall HUD score (n,)). 1 = full HUD, 0 = none."""
    e = _edges(s.gray)                                  # (n, 90, 160)
    persist = e.mean(0)                                 # how often each pixel has an edge
    # HUD = pixels with an edge in most frames; the threshold adapts if the video has few HUD frames
    thr = max(0.35, min(0.6, np.quantile(persist, 0.97)))
    mask = persist >= thr
    scores = []
    for name, box in REGIONS.items():
        if name == "boss":   # too thin at 160x90: use the sharper boss strip; the bar is on in ~half the frames
            sg = (s.strip.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32))[:, None]
            se = _edges(sg)[:, 0]
            sp = se.mean(0)
            sm = sp >= float(np.clip(0.8 * np.quantile(sp, 0.97), 0.2, 0.6))
            scores.append(se[:, sm].mean(1) if sm.sum() >= 3 else np.zeros(s.n))
            continue
        ys, xs = _region_slices(mask.shape, box)
        m = mask[ys, xs]
        k = m.sum()
        scores.append(e[:, ys, xs][:, m].mean(1) if k >= 3 else np.zeros(s.n))
    total = e[:, mask].mean(1) if mask.sum() >= 3 else np.zeros(s.n)
    return np.stack(scores, 1).astype(np.float32), total.astype(np.float32)


def features(s: Scan) -> dict[str, np.ndarray]:
    """Feature groups, each (n, d) float32. Weights are applied in Model."""
    n = s.n
    regions, total = hud_scores(s)
    g = s.gray.astype(np.float32) / 255
    motion = np.zeros((n, 1 + len(REGIONS)), np.float32)
    if n > 1:
        d = np.abs(g[1:] - g[:-1])
        motion[1:, 0] = d.mean((1, 2))
        for j, box in enumerate(REGIONS.values()):
            ys, xs = _region_slices(g.shape[1:], box)
            motion[1:, j + 1] = d[:, ys, xs].mean((1, 2))
        motion[0] = motion[1]
    # boss strip: 3 rows x 24 columns of colour
    st = s.strip.astype(np.float32) / 255
    sh, sw = st.shape[1], st.shape[2]
    rows, cols = 3, 24
    st = st[:, : sh - sh % rows, : sw - sw % cols]
    strip = st.reshape(n, rows, st.shape[1] // rows, cols, st.shape[2] // cols, 3).mean((2, 4)).reshape(n, -1)
    # whole frame colours, 8x4 grid
    c = s.rgb.astype(np.float32) / 255
    color = c.reshape(n, 4, 9, 8, 8, 3).mean((2, 4)).reshape(n, -1)
    stats = np.stack([g.mean((1, 2)), g.std((1, 2)), (c.max(-1) - c.min(-1)).mean((1, 2))], 1)
    pos = (np.arange(n, dtype=np.float32) / max(1, n - 1))[:, None]
    return {"hud": np.concatenate([regions, total[:, None]], 1), "strip": strip, "color": color,
            "stats": stats, "motion": motion, "pos": pos}


GROUP_WEIGHTS = {"hud": 3.0, "strip": 1.5, "color": 1.0, "stats": 0.5, "motion": 0.5, "pos": 1.0}


# ------------------------------------------------------------------ library
@dataclass
class Entry:
    id: str
    preset: str
    video: str
    duration: float
    fps: float
    segments: list[Segment]
    saved: str = ""

    @property
    def json_path(self) -> Path:
        return LIBRARY_DIR / self.preset / f"{self.id}.json"

    @property
    def npz_path(self) -> Path:
        return LIBRARY_DIR / self.preset / f"{self.id}.npz"


class Library:
    def __init__(self, preset: str):
        self.preset = preset
        self.dir = LIBRARY_DIR / preset

    def entries(self) -> list[Entry]:
        out = []
        for p in sorted(self.dir.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                out.append(Entry(p.stem, self.preset, d["video"], d["duration"], d.get("fps", FPS),
                                 [Segment(x["start"], x["end"], x["label"]) for x in d["segments"]],
                                 d.get("saved", "")))
            except (OSError, ValueError, KeyError):
                continue
        return [e for e in out if e.npz_path.exists()]

    def get(self, vid: str) -> Entry | None:
        return next((e for e in self.entries() if e.id == vid), None)

    def save(self, s: Scan, segs: list[Segment]) -> Entry:
        e = Entry(s.vid, self.preset, s.video, s.duration, s.fps, segs, time.strftime("%Y-%m-%d %H:%M"))
        self.dir.mkdir(parents=True, exist_ok=True)
        s.save_npz(e.npz_path)
        e.json_path.write_text(json.dumps(
            {"video": e.video, "duration": round(e.duration, 3), "fps": e.fps, "saved": e.saved,
             "segments": [{"start": round(x.start, 3), "end": round(x.end, 3), "label": x.label} for x in segs]},
            indent=1, ensure_ascii=False), encoding="utf-8")
        return e

    def remove(self, vid: str):
        for p in (self.dir / f"{vid}.json", self.dir / f"{vid}.npz"):
            p.unlink(missing_ok=True)

    def summary(self) -> str:
        es = self.entries()
        if not es:
            return f"{self.preset} library: empty. Label a video and save it to start learning."
        total = sum(e.duration for e in es)
        return f"{self.preset} library: {len(es)} video{'s' * (len(es) != 1)}, {fmt_time(total)} labelled"


# ------------------------------------------------------------------ the notes above, translated where the Study page shows them
def N_(text: str) -> str:                       # marks a text for studio/i18n (the CLI prints English)
    return text


def tr_note(text: str, tr, ntr) -> str:
    """A Detection.note / Library.summary() line in the interface language. tr = studio.i18n._, ntr = ngettext.
    Each sentence is matched on its own; anything else stays as it is."""
    def n_(m, one, many, key="n"):
        return ntr(one, many, int(m.group(key))).format(n=int(m.group(key)))
    subs = [
        (r"Boss shows no phase dots: 1 phase\.", lambda m: tr(N_("Boss shows no phase dots: 1 phase."))),
        (r"Boss phase dots: (?P<n>\d+) phases?\.",
         lambda m: n_(m, N_("Boss phase dots: {n} phase."), N_("Boss phase dots: {n} phases."))),
        (r"Stage counter 1/1: no mobs\.", lambda m: tr(N_("Stage counter 1/1: no mobs."))),
        (r"Stage counter: (?P<n>\d+) stages, mobs until (?P<t>[\d:.]+)\.",
         lambda m: tr(N_("Stage counter: {n} stages, mobs until {t}.")).format(n=m.group("n"), t=m.group("t"))),
        (r"Stage counter: (?P<n>\d+) stages, mobs\.",
         lambda m: tr(N_("Stage counter: {n} stages, mobs.")).format(n=m.group("n"))),
        (r"Detected from (?P<n>\d+) labelled videos?\.",
         lambda m: n_(m, N_("Detected from {n} labelled video."), N_("Detected from {n} labelled videos."))),
        (r"Only this video is in the library, and a video is never detected from itself: split where the HUD "
         r"appears/disappears \(parts showing boss phase dots are named\)\. Name the rest \(keys 1-9\), then "
         r"\U0001F4BE Save to library\.",
         lambda m: tr(N_("Only this video is in the library, and a video is never detected from itself: split "
                         "where the HUD appears/disappears (parts showing boss phase dots are named). Name the "
                         "rest (keys 1-9), then 💾 Save to library."))),
        (r"Library empty: split where the HUD appears/disappears \(parts showing boss phase dots are named\)\. "
         r"Name the rest \(keys 1-9\), then \U0001F4BE Save to library\.",
         lambda m: tr(N_("Library empty: split where the HUD appears/disappears (parts showing boss phase dots "
                         "are named). Name the rest (keys 1-9), then 💾 Save to library."))),
        (r"(?P<p>\S+) library: empty\. Label a video and save it to start learning\.",
         lambda m: tr(N_("{preset} library: empty. Label a video and save it to start learning.")).format(
             preset=m.group("p"))),
        (r"(?P<p>\S+) library: (?P<n>\d+) videos?, (?P<t>[\d:.]+) labelled",
         lambda m: ntr(N_("{preset} library: {n} video, {t} labelled"), N_("{preset} library: {n} videos, {t} labelled"),
                       int(m.group("n"))).format(preset=m.group("p"), n=int(m.group("n")), t=m.group("t"))),
    ]
    for rx, fn in subs:
        text = re.sub(rx, fn, text)
    return text


# ------------------------------------------------------------------ model
_feat_cache: dict[str, dict[str, np.ndarray]] = {}


def cached_features(s: Scan) -> dict[str, np.ndarray]:
    key = f"{s.vid}|{FEATURE_VERSION}|{s.n}"
    if key not in _feat_cache:
        _feat_cache[key] = features(s)
    return _feat_cache[key]


PHASE = "Phase"   # all "Phase N" labels look alike: the frame comparison learns them as one kind


def pooled(label: str) -> str:
    return PHASE if phase_number(label) else label


@dataclass
class Model:
    """Frame comparison learns *kinds* of moments (Phase, Transition, Mobs...); the phase number
    comes from the fight order and the boss phase dots."""
    classes: list[str]            # PHASE, "Transition", "Mobs", other labels
    X: np.ndarray                 # (N, D) weighted, standardised
    y: np.ndarray                 # (N,) class index
    mean: np.ndarray
    std: np.ndarray
    scale: np.ndarray
    log_start: np.ndarray         # (C,) learned
    log_trans: np.ndarray         # (C, C) learned between kinds
    min_len: np.ndarray           # (C,) frames
    max_len: np.ndarray           # (C,) frames (0 = no limit): Transitions are short
    max_phase: int = 1            # highest phase number in the library
    names: dict = field(default_factory=dict)   # phase number -> label text ("Phase 2")
    videos: int = 0

    @property
    def labels(self) -> list[str]:
        return self.classes

    @classmethod
    def train(cls, lib: Library, exclude: str | None = None, order: list[str] | None = None) -> "Model | None":
        X, y, seqs = [], [], []
        entries = [e for e in lib.entries() if e.id != exclude]
        seen = {pooled(sg.label) for e in entries for sg in e.segments if sg.label != UNKNOWN}
        if not entries or not seen:
            return None
        names = [PHASE] if PHASE in seen else []
        names += [x for x in (order or []) if x in seen and x not in names]
        names += sorted(seen - set(names))
        phase_names = {phase_number(x): x for x in (order or []) if phase_number(x)}
        max_phase = 1
        for e in entries:
            s = Scan.load_npz(e.npz_path)
            f = cached_features(s)
            lab = [pooled(x) for x in segments_to_frames(e.segments, s.n, s.fps)]
            keep = [i for i, l in enumerate(lab) if l in names]
            if not keep:
                continue
            X.append(np.concatenate([f[k] for k in GROUP_WEIGHTS], 1)[keep])
            y.extend(names.index(lab[i]) for i in keep)
            seqs.append([sg for sg in e.segments if sg.label != UNKNOWN])
            for sg in e.segments:
                k = phase_number(sg.label)
                if k:
                    max_phase = max(max_phase, k)
                    phase_names.setdefault(k, sg.label)
        if not X:
            return None
        X = np.concatenate(X).astype(np.float32)
        y = np.array(y)
        mean, std = X.mean(0), X.std(0) + 1e-3
        dims = {k: v.shape[1] for k, v in cached_features(Scan.load_npz(entries[0].npz_path)).items()}
        scale = np.concatenate([np.full(dims[k], w / np.sqrt(dims[k]), np.float32) for k, w in GROUP_WEIGHTS.items()])
        C = len(names)
        start = np.full(C, 0.2)
        trans = np.full((C, C), 0.05)
        lens: dict[int, list[float]] = {}
        for segs in seqs:
            if not segs:
                continue
            start[names.index(pooled(segs[0].label))] += 1
            for a, b in zip(segs, segs[1:]):
                trans[names.index(pooled(a.label)), names.index(pooled(b.label))] += 1
            for sg in segs:
                lens.setdefault(names.index(pooled(sg.label)), []).append(sg.length)
        trans /= trans.sum(1, keepdims=True)
        min_len = np.array([max(1, int(np.clip(0.5 * min(lens.get(i, [2.0])), 0.75, 20) * FPS)) for i in range(C)])
        max_len = np.array([int(max(15.0, 1.5 * max(lens[i])) * FPS) if c.lower() == "transition" and lens.get(i)
                            else 0 for i, c in enumerate(names)])
        return cls(names, (X - mean) / std * scale, y, mean, std, scale, np.log(start / start.sum()),
                   np.log(trans), min_len, max_len, max_phase, phase_names, len(seqs))

    def frame_probs(self, f: dict[str, np.ndarray], k: int = 9) -> np.ndarray:
        """(n, C) probabilities of each kind from the k nearest labelled frames."""
        Q = (np.concatenate([f[g] for g in GROUP_WEIGHTS], 1) - self.mean) / self.std * self.scale
        C = len(self.classes)
        P = np.zeros((len(Q), C), np.float32)
        xx = (self.X ** 2).sum(1)
        k = min(k, len(self.X))
        for a in range(0, len(Q), 256):
            q = Q[a:a + 256]
            d = (q ** 2).sum(1)[:, None] + xx[None] - 2 * q @ self.X.T
            idx = np.argpartition(d, k - 1, 1)[:, :k]
            dist = np.sqrt(np.maximum(np.take_along_axis(d, idx, 1), 0))
            w = 1 / (dist + 1e-3 + dist.mean(1, keepdims=True) * 0.25)
            for j in range(C):
                P[a:a + 256, j] = (w * (self.y[idx] == j)).sum(1)
        P /= P.sum(1, keepdims=True)
        return P

    def phase_label(self, k: int) -> str:
        return self.names.get(k, f"Phase {k}")

    def states(self, K: int) -> tuple[list[tuple[int, int | None, str]], np.ndarray, np.ndarray]:
        """Decoding states (kind index, phase number, label): Phase 1..K, a Transition into each of
        Phase 2..K, and the other kinds once. Phases only go forward: Phase k -> [Transition into k+1] ->
        Phase k+1. Other kinds (Mobs...) follow what the library shows."""
        ph = self.classes.index(PHASE) if PHASE in self.classes else None
        tr = next((i for i, c in enumerate(self.classes) if c.lower() == "transition"), None)
        st: list[tuple[int, int | None, str]] = []
        for i, c in enumerate(self.classes):
            if i == ph:
                st += [(i, k, self.phase_label(k)) for k in range(1, K + 1)]
            elif i == tr:
                st += [(i, k, c) for k in range(2, K + 1)] if ph is not None else [(i, None, c)]
            else:
                st.append((i, None, c))
        T = len(st)
        NO = -1e6
        lt = np.full((T, T), NO)
        ls = np.full(T, NO)
        for a, (i, ka, _) in enumerate(st):
            if i == ph:
                ls[a] = self.log_start[i] if ka == 1 else NO
            elif i == tr and ph is not None:
                ls[a] = NO
            else:
                ls[a] = self.log_start[i]
            for b, (j, kb, _) in enumerate(st):
                if a == b:
                    continue
                if i == ph and j == ph:
                    ok = kb == ka + 1
                elif i == ph and j == tr:
                    ok = kb == ka + 1
                elif i == tr and j == ph:
                    ok = ka is None or kb == ka
                elif i == tr and j == tr:
                    ok = False
                else:
                    ok = True
                if ok:
                    lt[a, b] = self.log_trans[i, j]
        return st, ls, lt

    def decode(self, P: np.ndarray, K: int, allow: np.ndarray | None = None,
               free_len: set[int] | frozenset = frozenset()) -> list[str]:
        """Label per frame: the most likely chain of segments, each at least its kind's minimum length.
        allow: (n, T) bool from fences() (which states each frame may be in).
        free_len: kinds whose length is already fixed by the fences (no minimum length)."""
        n, C = P.shape
        logc = np.log(0.85 * P + 0.15 / C)
        st, log_start, log_trans = self.states(K)
        kind = np.array([i for i, _, _ in st])
        logp = logc[:, kind]
        if allow is not None:
            logp = np.where(allow, logp, -1e6)
        min_len = np.where(np.isin(kind, list(free_len)), 1, self.min_len[kind])
        max_len = np.where(self.max_len[kind] > 0, self.max_len[kind], n + 1)
        S = len(st)
        C_ = np.vstack([np.zeros((1, S)), np.cumsum(logp, 0)])     # C_[t] = sum of frames < t
        NEG = -1e18
        best = np.full((n + 1, S), NEG)
        back = np.zeros((n + 1, S, 2), np.int64)  # (segment start u, previous state p)
        sv = np.full((n + 1, S), NEG)             # sv[u, s]: best way to start s at frame u, minus C_[u, s]
        sp = np.full((n + 1, S), -1, np.int64)    # previous state for that start
        sv[0] = log_start
        for t in range(1, n + 1):
            for s in range(S):
                u0, u1 = max(0, t - max_len[s]), t - min_len[s]   # a segment of s ending at t starts in [u0, u1]
                if u1 < u0:
                    continue
                w = sv[u0:u1 + 1, s]
                k = int(np.argmax(w))
                if w[k] > NEG / 2:
                    best[t, s] = C_[t, s] + w[k]
                    back[t, s] = (u0 + k, sp[u0 + k, s])
            if t < n:                               # segments starting at t follow one ending at t
                cand = best[t][:, None] + log_trans  # (prev, next)
                p = np.argmax(cand, 0)
                sv[t] = cand[p, np.arange(S)] - C_[t]
                sp[t] = p
        t, s = n, int(np.argmax(best[n]))
        if best[n, s] <= NEG / 2:                 # video shorter than every min length
            return [st[int(np.argmax(logp[i]))][2] for i in range(n)]
        out = [""] * n
        while t > 0:
            u, p = back[t, s]
            out[u:t] = [st[s][2]] * (t - u)
            t, s = u, p
            if s < 0:
                break
        return out


def fences(s: Scan, model: Model) -> tuple[int, np.ndarray | None, str]:
    """(number of phases K, allowed states (n, T) or None, note) from the boss phase dots and the
    stage counter."""
    K, allow, note = dot_fences(s, model)
    return stage_fences(s, model, K, allow, note)


def stage_fences(s: Scan, model: Model, K: int, allow: np.ndarray | None, note: str
                 ) -> tuple[int, np.ndarray | None, str]:
    """Stage counter: up to the last earlier-stage reading only Mobs; from the first last-stage reading
    on never Mobs; a 1-stage fight has no Mobs at all."""
    mob = next((i for i, c in enumerate(model.classes) if MOBS_RE.match(c)), None)
    stages, last_early, first_last = stage_info(s.stage)
    if stages is None or mob is None:
        return K, allow, note
    st, _, _ = model.states(K)
    if allow is None:
        allow = np.ones((s.n, len(st)), bool)
    is_mob = np.array([i == mob for i, _, _ in st])
    if stages == 1:
        allow[:, is_mob] = False
        return K, allow, f"{note} Stage counter 1/1: no mobs.".strip()
    if last_early is not None:
        allow[:last_early + 1, ~is_mob] = False
    if first_last is not None:
        allow[first_last:, is_mob] = False
    where = f" until {fmt_time(last_early / s.fps)}" if last_early is not None else ""
    return K, allow, f"{note} Stage counter: {stages} stages, mobs{where}.".strip()


def dot_fences(s: Scan, model: Model) -> tuple[int, np.ndarray | None, str]:
    """From the boss phase dots. Between two readings the phase is fenced: after a Phase-2 reading never
    Phase 1, before a Phase-2 reading never Phase 3. A Transition into k shows no dots or already those
    of k."""
    if s.dots is None:
        return model.max_phase, None, ""
    total, ph = dot_phases(s.dots)
    if total is None:
        regions, _ = hud_scores(s)
        if (regions[:, 0] > 0.5).mean() < 0.15:     # hardly any boss bar: can't tell
            return model.max_phase, None, ""
        return 1, None, "Boss shows no phase dots: 1 phase."
    n = s.n
    lo = np.maximum.accumulate(np.where(ph > 0, ph, 1)).astype(int)
    rev = np.where(ph > 0, ph, total)[::-1]
    hi = np.minimum.accumulate(rev)[::-1].astype(int)
    st, _, _ = model.states(total)
    allow = np.ones((n, len(st)), bool)
    ph_i = model.classes.index(PHASE) if PHASE in model.classes else None
    for j, (i, k, _) in enumerate(st):
        if k is None:
            continue
        if i == ph_i:
            allow[:, j] = (lo <= k) & (k <= hi)
        else:                                       # Transition into k: dots hidden or already k
            allow[:, j] = (lo <= k) & (k <= hi) & ((ph == 0) | (ph == k))
    return total, allow, f"Boss phase dots: {total} phase{'s' * (total != 1)}."


def hud_split(s: Scan, names: list[str] | None = None) -> list[Segment]:
    """No library yet: cut where the HUD comes and goes; parts showing boss phase dots are named
    "Phase N" when that name is in `names`, the others "?"."""
    _, total = hud_scores(s)
    k = max(1, int(FPS))
    sm = np.convolve(total, np.ones(2 * k + 1) / (2 * k + 1), mode="same")
    thr = 0.5 * np.median(sm[sm > np.quantile(sm, 0.5)]) if s.n > 4 else 0.2
    on = sm > thr
    segs = frames_to_segments(["hud" if x else "nohud" for x in on], s.fps, s.duration)
    # merge blips shorter than 2 s into their neighbour
    merged: list[Segment] = []
    for sg in segs:
        if merged and sg.length < 2:
            merged[-1].end = sg.end
        else:
            merged.append(sg)
    if len(merged) > 1 and merged[0].length < 2:   # a blip at the very start goes into the next part
        merged[1].start = 0.0
        merged.pop(0)
    out: list[Segment] = []
    for sg in merged:
        if out and out[-1].label == sg.label:
            out[-1].end = sg.end
        else:
            out.append(sg)
    res = [Segment(x.start, x.end, UNKNOWN) for x in out]
    mobs = next((x for x in names or [] if MOBS_RE.match(x)), None)
    stages, last_early, _ = stage_info(s.stage)
    if mobs and stages and stages > 1 and last_early is not None:
        cut = (last_early + 1) / s.fps    # everything up to the last mob-stage reading is Mobs
        split: list[Segment] = []
        for sg in res:
            if sg.end <= cut + 1:
                split.append(Segment(sg.start, sg.end, mobs))
            elif sg.start < cut:
                split += [Segment(sg.start, cut, mobs), Segment(cut, sg.end, UNKNOWN)]
            else:
                split.append(sg)
        res = split
    if s.dots is not None and names:
        total, ph = dot_phases(s.dots)
        for sg in res:
            if sg.label != UNKNOWN:
                continue
            a, b = int(sg.start * s.fps), int(sg.end * s.fps)
            seen = ph[a:b][ph[a:b] > 0]
            if len(seen) >= 2:
                vals, cnt = np.unique(seen, return_counts=True)
                lab = f"Phase {int(vals[np.argmax(cnt)])}"
                if lab in names:
                    sg.label = lab
    merged = []                     # named neighbours with the same name become one part
    for sg in res:
        if merged and sg.label != UNKNOWN and merged[-1].label == sg.label:
            merged[-1].end = sg.end
        else:
            merged.append(sg)
    return merged


def run_model(model: Model, s: Scan) -> tuple[list[Segment], np.ndarray, str]:
    """Detected segments, kind probabilities and the dot note for one scanned video."""
    P = model.frame_probs(cached_features(s))
    K, allow, note = fences(s, model)
    stages, last_early, _ = stage_info(s.stage)
    mob = next((i for i, c in enumerate(model.classes) if MOBS_RE.match(c)), None)
    free = {mob} if mob is not None and stages and stages > 1 and last_early is not None else set()
    labels = model.decode(P, K, allow, free)
    return frames_to_segments(labels, s.fps, s.duration), P, note


def leave_one_out(preset: str, order: list[str] | None = None,
                  progress: Callable[[float, str], None] | None = None) -> list[tuple[Entry, float]]:
    """For each library video: detect it from the *other* videos and compare with its labels."""
    lib = Library(preset)
    es = lib.entries()
    out = []
    for i, e in enumerate(es):
        if progress:
            progress(i / max(1, len(es)), f"Checking {Path(e.video).name}…")
        model = Model.train(lib, exclude=e.id, order=order)
        if model is None:
            continue
        s = Scan.load_npz(e.npz_path)
        segs, _, _ = run_model(model, s)
        out.append((e, agreement(e.segments, segs, s.n, s.fps)))
    return out


@dataclass
class Detection:
    segments: list[Segment]
    probs: np.ndarray | None      # (n, S) or None (no library)
    labels: list[str]
    note: str


def detect(s: Scan, preset: str, order: list[str] | None = None) -> Detection:
    """Phases of a scanned video, learned from the preset's library (the video itself is left out)."""
    lib = Library(preset)
    model = Model.train(lib, exclude=s.vid, order=order)
    if model is None:
        why = ("Only this video is in the library, and a video is never detected from itself"
               if lib.get(s.vid) else "Library empty")
        return Detection(hud_split(s, order), None, [], f"{why}: split where the HUD appears/disappears "
                         "(parts showing boss phase dots are named). Name the rest (keys 1-9), "
                         "then 💾 Save to library.")
    segs, P, note = run_model(model, s)
    return Detection(segs, P, model.labels,
                     f"Detected from {model.videos} labelled video{'s' * (model.videos != 1)}. {note}".strip())


def phases_for_video(video: str, preset: str, order: list[str] | None = None) -> list[Segment] | None:
    """Phases of a recording for the description: your saved labels if the video is in the library,
    otherwise detected from the library (scans the video the first time, ~15 s per 2-3 min).
    None if the library is empty."""
    lib = Library(preset)
    try:
        vid = video_id(video)
    except OSError:
        return None
    entry = lib.get(vid)
    if entry:
        return entry.segments
    if not lib.entries():
        return None
    d = detect(scan(video), preset, order)
    return d.segments if d.probs is not None else None


def agreement(a: list[Segment], b: list[Segment], n: int, fps: float) -> float:
    fa, fb = segments_to_frames(a, n, fps), segments_to_frames(b, n, fps)
    pairs = [(x, y) for x, y in zip(fa, fb) if x != UNKNOWN]
    return sum(x == y for x, y in pairs) / len(pairs) if pairs else 0.0
