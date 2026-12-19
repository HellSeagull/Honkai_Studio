"""Make the music video: each planned piece is read from its video (exact frames, scaled and cropped to the
output size), the overlay is drawn on every frame, and the frames go to the encoder with the song.

The next pieces' readers are started ahead, so their seek is done by the time they are needed.
"""
from __future__ import annotations

import os
import queue
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import numpy as np

from studio.i18n import _

from . import asslyrics, audio
from .audio import NO_WINDOW, Song, ffmpeg
from .lyrics import Line
from .overlay import Overlay
from .plan import Piece


AHEAD = 3                        # pieces opened ahead


class Cancelled(Exception):
    pass


def encoder_args(quality: int) -> list[str]:
    """GPU when there is one (AV1 on RTX 40+, else HEVC), else x264."""
    from videomaker.engine import gpu_av1_available
    q = str(max(1, min(51, int(quality))))
    if gpu_av1_available():
        return ["-c:v", "av1_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(int(quality) + 10),
                "-b:v", "0"]
    if _has_nvenc("hevc_nvenc"):
        return ["-c:v", "hevc_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", q, "-b:v", "0", "-tag:v", "hvc1"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", q]


_nvenc: dict = {}


def _has_nvenc(codec: str) -> bool:
    if codec not in _nvenc:
        try:
            r = subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "color=black:s=256x256:d=0.1", "-c:v", codec, "-f", "null", "-"],
                               capture_output=True, timeout=30, creationflags=NO_WINDOW)
            _nvenc[codec] = r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            _nvenc[codec] = False
    return _nvenc[codec]


_libass: list = []


def has_libass() -> bool:
    """ffmpeg can draw ASS subtitles (the animated lyric styles); else the lyrics are drawn the plain way."""
    if not _libass:
        try:
            r = subprocess.run([ffmpeg(), "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30,
                               creationflags=NO_WINDOW)
            _libass.append(any(ln.split()[1:2] == ["ass"] for ln in r.stdout.splitlines()))
        except (OSError, subprocess.TimeoutExpired, IndexError):
            _libass.append(False)
    return _libass[0]


def animated_lyrics(style: dict, lines: list[Line]) -> bool:
    ly = style.get("lyrics", {})
    return bool(lines) and ly.get("on", True) and ly.get("style", "classic") != "classic" and has_libass()


def ass_setup(style: dict, song: Song, lines: list[Line], ov: Overlay, t_lo=0.0, t_hi=1e9):
    """(work folder, filter) when the lyrics are animated (ffmpeg draws them, run in that folder), else (None, "")."""
    if not animated_lyrics(style, lines):
        return None, ""
    ov.ly_ass = True
    ly = style.get("lyrics", {})
    ov.ly_space = round(1 + 1.6 * float(ly.get("pop", 0)) + 2 * float(ly.get("bump", 0)), 3)
    work = Path(tempfile.mkdtemp(prefix="mv_lyrics_"))
    return work, asslyrics.write(work, ov, song, lines, style.get("lyrics", {}), t_lo, t_hi)


def apply_ass(frame: np.ndarray, t: float, work: Path, flt: str) -> np.ndarray:
    """One frame with the animated lyrics of song time t drawn by ffmpeg."""
    H, W = frame.shape[:2]
    r = subprocess.run([ffmpeg(), "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "1000",
                        "-i", "-", "-vf", f"setpts=PTS+{t:.4f}/TB,{flt}", "-frames:v", "1", "-pix_fmt", "rgb24",
                        "-f", "rawvideo", "-"], input=frame.tobytes(), capture_output=True, cwd=str(work),
                       creationflags=NO_WINDOW, timeout=60)
    if r.returncode != 0 or len(r.stdout) != W * H * 3:
        raise RuntimeError("ffmpeg could not draw the lyrics: " + r.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(r.stdout, np.uint8).reshape(H, W, 3).copy()


CROPS: dict[str, list[float]] = {}     # video (normcase) -> the picture inside its black bars (from the studies)


def set_crop(video: str, crop: list[float]):
    CROPS[os.path.normcase(os.path.abspath(video))] = crop


def _vf(W: int, H: int, fps: float, video: str = "") -> str:
    c = CROPS.get(os.path.normcase(os.path.abspath(video))) if video else None
    pre = ""
    if c and c != [0.0, 0.0, 1.0, 1.0]:
        x0, y0, x1, y1 = c
        pre = f"crop=iw*{x1 - x0:.4f}:ih*{y1 - y0:.4f}:iw*{x0:.4f}:ih*{y0:.4f},"
    return f"{pre}fps={fps},scale={W}:{H}:force_original_aspect_ratio=increase:flags=bicubic,crop={W}:{H}"


def open_piece(video: str, src: float, n: int, W: int, H: int, fps: float):
    """An ffmpeg that writes n frames of video from src (it seeks at once; the frames wait in its pipe)."""
    if not video or n <= 0:
        return None
    return subprocess.Popen([ffmpeg(), "-v", "error", "-ss", f"{max(0.0, src):.4f}", "-i", str(video), "-an",
                             "-frames:v", str(n), "-vf", _vf(W, H, fps, video), "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW,
                            bufsize=W * H * 3)


def piece_frames(proc, n: int, W: int, H: int):
    """The n frames of an open_piece, one at a time (writable arrays). Short reads repeat the last frame; no
    video gives black."""
    size = W * H * 3
    last = None
    for _i in range(n):
        buf = proc.stdout.read(size) if proc is not None else b""
        if len(buf) == size:
            last = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
            yield last.copy()
        else:
            yield last.copy() if last is not None else np.zeros((H, W, 3), np.uint8)
    if proc is not None:
        try:
            proc.stdout.close()
        except OSError:
            pass
        proc.kill() if proc.poll() is None else None
        proc.wait()


def read_piece(video: str, src: float, n: int, W: int, H: int, fps: float) -> np.ndarray:
    """n frames at once (stills and short previews)."""
    return np.stack(list(piece_frames(open_piece(video, src, n, W, H, fps), n, W, H)))


def frame_numbers(pieces: list[Piece], fps: float) -> list[tuple[int, int]]:
    """(first frame, frame count) of each piece: frames are counted from the song's start, so cuts land on
    the frame of their beat and the pieces add up to the song exactly."""
    out = []
    for p in pieces:
        a, b = round(p.t0 * fps), round(p.t1 * fps)
        out.append((a, max(0, b - a)))
    return out


def make_overlay(style: dict, song: Song, lines: list[Line], W: int, H: int, fps: float) -> Overlay:
    v = style.get("visualizer", {})
    bands = max(6, int(v.get("bars", 96)) // 2)
    spec = audio.spectrum(song.path, fps, bands) if v.get("on", True) else None
    return Overlay(style, song.beats, song.downbeats, song.energy_at, spec, lines, W, H, fps)


def still(style: dict, song: Song, pieces: list[Piece], lines: list[Line], t: float, W: int, H: int,
          overlay: Overlay | None = None):
    """One finished frame at song time t (for the Look page). Returns (PIL image, overlay to reuse)."""
    from PIL import Image
    fps = float(style.get("video", {}).get("fps", 60))
    ov = overlay or make_overlay(style, song, lines, W, H, fps)
    p = next((q for q in pieces if q.t0 <= t < q.t1), pieces[-1] if pieces else None)
    frame = read_piece(p.video, p.src + (t - p.t0), 1, W, H, fps)[0] if p else np.zeros((H, W, 3), np.uint8)
    ov.ly_ass, ov.ly_space = False, 1.0
    work, flt = ass_setup(style, song, lines, ov, t - 0.5, t + 0.5)
    ov.draw(frame, int(round(t * fps)))
    if work:
        try:
            frame = apply_ass(frame, t, work, flt)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    return Image.fromarray(frame), ov


def render(style: dict, song: Song, pieces: list[Piece], lines: list[Line], out: str | Path,
           progress=None, cancelled=lambda: False, t_from: float = 0.0, t_to: float | None = None,
           scale: float = 1.0) -> Path:
    """Write the video. t_from / t_to / scale: a quick preview of part of it."""
    vs = style.get("video", {})
    W = int(vs.get("width", 1920) * scale) // 2 * 2
    H = int(vs.get("height", 1080) * scale) // 2 * 2
    fps = float(vs.get("fps", 60))
    t_to = song.duration if t_to is None else min(song.duration, t_to)
    if progress:
        progress(0.0, _("Measuring the spectrum…"))
    ov = make_overlay(style, song, lines, W, H, fps)
    work, flt = ass_setup(style, song, lines, ov, t_from, t_to)
    vf = ["-vf", f"setpts=PTS+{t_from:.4f}/TB,{flt},setpts=PTS-STARTPTS"] if work else []
    nums = frame_numbers(pieces, fps)
    f_from, f_to = round(t_from * fps), round(t_to * fps)
    jobs = []                                      # (piece, first frame to read, count, where it lands)
    for p, (a, n) in zip(pieces, nums):
        a0, a1 = max(a, f_from), min(a + n, f_to)
        if a1 > a0:
            jobs.append((p, p.src + (a0 - a) / fps, a1 - a0, a0))
    total = max(1, f_to - f_from)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".part" + out.suffix)
    preview = scale < 1 or t_from > 0 or t_to < song.duration
    venc = (["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"] if preview
            else encoder_args(int(vs.get("quality", 21))))
    cmd = [ffmpeg(), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", f"{fps}",
           "-i", "-", "-ss", f"{t_from:.4f}", "-t", f"{(t_to - t_from):.4f}", "-i", str(Path(song.path).resolve()),
           "-map", "0:v", "-map", "1:a", *vf, *venc, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k",
           "-movflags", "+faststart", "-shortest", str(tmp.resolve())]
    enc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW,
                           cwd=str(work) if work else None)
    err: list[bytes] = []
    threading.Thread(target=lambda: err.append(enc.stderr.read()), daemon=True).start()
    # the next pieces' ffmpeg are started ahead: they seek while the current piece is drawn
    procs: queue.Queue = queue.Queue()
    for j in jobs[:AHEAD]:
        procs.put(open_piece(j[0].video, j[1], j[2], W, H, fps))
    nxt = AHEAD
    done = 0
    try:
        for p, src, n, at in jobs:
            proc = procs.get()
            if nxt < len(jobs):
                j = jobs[nxt]
                procs.put(open_piece(j[0].video, j[1], j[2], W, H, fps))
                nxt += 1
            for k, fr in enumerate(piece_frames(proc, n, W, H)):
                if cancelled():
                    raise Cancelled()
                ov.draw(fr, at + k)
                enc.stdin.write(fr.data)
                done += 1
                if progress and done % 30 == 0:
                    progress(done / total, _("Frame {done} of {total}").format(done=f"{done:,}", total=f"{total:,}"))
        enc.stdin.close()
        enc.wait()
        if enc.returncode != 0:
            msg = b"".join(err).decode("utf-8", "replace").strip()
            raise RuntimeError(f"The encoder stopped: {msg[-400:]}")
    except (Cancelled, BrokenPipeError, OSError) as e:
        try:
            enc.kill()
        except OSError:
            pass
        while not procs.empty():
            pr = procs.get()
            if pr is not None:
                pr.kill()
        try:
            tmp.unlink()
        except OSError:
            pass
        if isinstance(e, Cancelled):
            raise
        msg = b"".join(err).decode("utf-8", "replace").strip()
        raise RuntimeError(f"The encoder stopped: {msg[-400:] or e}") from e
    finally:
        if work:
            shutil.rmtree(work, ignore_errors=True)
    tmp.replace(out)
    if progress:
        progress(1.0, _("Done"))
    return out
