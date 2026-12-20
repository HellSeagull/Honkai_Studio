"""Capture engine: one always-running FFmpeg process writes short MPEG-TS segments.

  * Instant replay = keep the last N seconds of segments, concatenate them on demand.
  * Manual recording = stop deleting segments from the moment recording started.

Both features share the same single encode, exactly like ShadowPlay, so there is no
extra GPU cost when you start recording while instant replay is running.

Video path (default): ddagrab (Desktop Duplication, frames stay in GPU memory) -> NVENC.
"""
import ctypes
import json
import glob
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import deque
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from audio import CUSHION_S, AudioCapture, AudioFeeder, clock_anchor
import detect
from config import APP_DIR
from lang import _

log = logging.getLogger("recorder")
CREATE_NO_WINDOW = 0x08000000
SEG_RE = re.compile(r"seg_(\d{8})\.ts$")
# How late the sound sits in the buffer segments (stamped when fed, not when heard: see _build_cmd). _export takes
# it back. Segments never outlive the process, so a change here can't mix old and new ones.
AUDIO_LATE_S = CUSHION_S
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


# ----------------------------------------------------------------------------- helpers
GAMES = {"bh3": "HI3", "starrail": "HSR"}   # game exe -> game, written in each clip's .json


def find_ffmpeg(cfg: dict) -> str | None:
    candidates = [cfg.get("ffmpeg_path") or "",
                  str(APP_DIR / "ffmpeg" / "bin" / "ffmpeg.exe"),
                  str(APP_DIR / "ffmpeg.exe"),
                  shutil.which("ffmpeg") or ""]
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        candidates.append(os.path.join(local, "Microsoft", "WinGet", "Links", "ffmpeg.exe"))
        candidates += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages",
                                             "Gyan.FFmpeg*", "**", "bin", "ffmpeg.exe"), recursive=True)
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def list_encoders(ffmpeg: str) -> str:
    try:
        return subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True,
                              creationflags=CREATE_NO_WINDOW, timeout=15).stdout
    except Exception:
        return ""


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


try:  # physical pixels everywhere (window and monitor coordinates must match the captured frame)
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass


def monitor_rects() -> list[tuple[int, int, int, int]]:
    """(left, top, width, height) of each monitor in physical pixels, primary first
    (matches DXGI output order in practice)."""
    mons = []

    def cb(hmon, hdc, rect, data):
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        r = mi.rcMonitor
        mons.append((bool(mi.dwFlags & 1), (r.left, r.top, r.right - r.left, r.bottom - r.top)))
        return True

    proto = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                               ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)
    ctypes.windll.user32.EnumDisplayMonitors(None, None, proto(cb), 0)
    mons.sort(key=lambda m: not m[0])
    return [r for _, r in mons]


def monitor_sizes() -> list[tuple[int, int]]:
    return [(w, h) for _, _, w, h in monitor_rects()]


def window_client_rect(hwnd) -> tuple[int, int, int, int] | None:
    """Inner (client) area of a window in screen coordinates: no title bar, no borders."""
    user32 = ctypes.windll.user32
    if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None
    rc = wintypes.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
        return None
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, rc.right - rc.left, rc.bottom - rc.top


def find_game_window(cfg: dict, monitor: tuple[int, int, int, int]) -> tuple[str, tuple] | None:
    """Foreground window whose client area is output_width x output_height and lies on the
    captured monitor. Returns (exe name, (w, h, x, y) relative to the monitor)."""
    hwnd = ctypes.windll.user32.GetForegroundWindow()
    r = window_client_rect(hwnd)
    if not r:
        return None
    x, y, w, h = r
    name = process_name(hwnd)
    want = cfg.get("game_process") or []
    if isinstance(want, str):                       # "StarRail, GenshinImpact" also accepted
        want = want.split(",")
    want = {w.strip().lower().removesuffix(".exe") for w in want if w.strip()}
    if want:
        if name.lower() not in want:
            return None
    elif (w, h) != (int(cfg["output_width"]), int(cfg["output_height"])):
        return None
    mx, my, mw, mh = monitor
    rx, ry = x - mx, y - my
    # clip to the monitor (a window pushed slightly off-screen) and keep sizes even
    cx, cy = max(0, rx), max(0, ry)
    cw = min(rx + w, mw) - cx
    ch = min(ry + h, mh) - cy
    cw, ch = cw - cw % 2, ch - ch % 2
    if cw < 64 or ch < 64:
        return None
    return name, (cw, ch, cx, cy)


def process_name(hwnd) -> str:
    try:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        kernel32.CloseHandle(h)
        return Path(buf.value).stem if ok else ""
    except Exception:
        return ""


def foreground_app_name() -> str:
    try:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return "Desktop"
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        kernel32.CloseHandle(h)
        name = Path(buf.value).stem if ok else "Desktop"
        if name.lower() in ("explorer", "python", "pythonw", ""):
            return "Desktop"
        return re.sub(r'[<>:"/\\|?*]', "_", name)
    except Exception:
        return "Desktop"


def _even(v: float) -> int:
    return max(2, int(round(v / 2)) * 2)


def plan_geometry(cfg: dict, sw: int, sh: int, window_crop: tuple | None = None) -> dict:
    """Returns {'crop': (w,h,x,y) or None, 'scale': None | ('fit'|'stretch'|'exact', w, h), 'size': (w,h)}."""
    mode = cfg["aspect_mode"]
    ow, oh = int(cfg["output_width"]), int(cfg["output_height"])
    if mode == "window":
        if window_crop:
            cw, ch, wx, wy = window_crop
            ar = ow / oh
            if abs(cw / ch - ar) > 0.01:
                # a window of another shape (fullscreen on a 16:10 screen: the game draws its 16:9 picture in the
                # middle, black above and below): its middle at the output's shape, not the whole window fitted
                # (that added black bars at the sides too)
                nw, nh = (cw, _even(cw / ar)) if cw / ch < ar else (_even(ch * ar), ch)
                oy = (ch - nh) // 2
                if cfg.get("crop_offset_y", -1) >= 0 and (cw, ch) == (sw, sh):
                    oy = max(0, min(cfg["crop_offset_y"], ch - nh))
                cw, ch, wx, wy = nw, nh, wx + (window_crop[0] - nw) // 2, wy + oy
                window_crop = (cw, ch, wx, wy)
            crop = None if (cw, ch) == (sw, sh) else window_crop
            scale = None if (cw, ch) == (ow, oh) else ("fit", ow, oh)
            return {"crop": crop, "scale": scale, "size": (ow, oh) if scale else (cw, ch)}
        mode = "crop"  # no game window seen yet
    if mode == "native":
        return {"crop": None, "scale": None, "size": (sw, sh)}
    if mode == "crop":
        ar = ow / oh
        if sw / sh < ar:            # screen taller than target (16:10 -> 16:9): cut top/bottom
            cw, ch = sw, _even(sw / ar)
        else:                       # screen wider (ultrawide): cut sides
            cw, ch = _even(sh * ar), sh
        ox = (sw - cw) // 2
        oy = cfg["crop_offset_y"] if cfg["crop_offset_y"] >= 0 else (sh - ch) // 2
        oy = max(0, min(oy, sh - ch))
        scale = None if (cw, ch) == (ow, oh) else ("exact", ow, oh)
        crop = None if (cw, ch) == (sw, sh) else (cw, ch, ox, oy)
        return {"crop": crop, "scale": scale, "size": (ow, oh) if scale else (cw, ch)}
    if (sw, sh) == (ow, oh):
        return {"crop": None, "scale": None, "size": (sw, sh)}
    return {"crop": None, "scale": (mode, ow, oh), "size": (ow, oh)}


def _repeat_runs(new) -> tuple[int, int]:
    """(new frames, repeated frames) from a list of 'this frame differs from the previous one' flags. Only short
    runs of repeats (up to 3) count: those are a lower frame rate. Longer ones are a still picture (menu, pause)."""
    n_new = repeated = run = 0
    for v in list(new) + [True]:
        if v:
            n_new += 1
            repeated += run if run <= 3 else 0
            run = 0
        else:
            run += 1
    return n_new - 1, repeated


def frame_health(ffmpeg: str, path, fps: int, seconds: float, window: float = 4.0) -> dict | None:
    """Different frames per second of a saved clip, from three short samples (middle, two-thirds, end): each frame
    is shrunk to 160x90 grey and compared with the previous one; a repeat differs by at most a few levels (the
    encoder's noise), a new picture by much more. ~2-5 s at low priority for a 1440p clip.
    Returns {'unique_fps', 'frames', 'repeated'}, or None when the samples hold too little movement to judge."""
    import numpy as np
    w, h = 160, 90
    if seconds <= 3 * window + 2:
        spans = [(0.0, None)]
    else:
        spans = [(seconds * 0.5, window), (seconds * 0.67, window), (max(0.0, seconds - window - 1), window)]
    n_new = repeated = frames = 0
    for ss, dur in spans:
        cmd = [ffmpeg, "-hide_banner", "-v", "error", "-threads", "2", "-ss", f"{ss:.3f}"]
        cmd += (["-t", f"{dur:.3f}"] if dur else []) + ["-i", str(path), "-an", "-sn", "-vf",
                f"scale={w}:{h}:flags=area,format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-"]
        raw = subprocess.run(cmd, capture_output=True, timeout=120,
                             creationflags=CREATE_NO_WINDOW | BELOW_NORMAL_PRIORITY_CLASS).stdout
        f = np.frombuffer(raw, np.uint8)[: len(raw) // (w * h) * w * h].reshape(-1, h, w)
        if len(f) < 3:
            continue
        diff = np.abs(np.diff(f.astype(np.int16), axis=0)).max(axis=(1, 2))
        a, b = _repeat_runs(diff > 6)
        n_new, repeated, frames = n_new + a, repeated + b, frames + len(f)
    if n_new + repeated < fps * 2:          # under 2 s of moving picture in the samples
        return None
    return {"unique_fps": round(fps * n_new / (n_new + repeated), 1), "frames": frames, "repeated": repeated}


def _pid_alive(pid: int) -> bool:
    kernel32 = ctypes.windll.kernel32
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = wintypes.DWORD()
    ok = kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    kernel32.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def _remove_stale_buffers(base: Path, keep: Path):
    if not base.exists():
        return
    for d in base.iterdir():
        if not d.is_dir() or d == keep or not d.name.startswith("segments"):
            continue
        pid = d.name.partition("-")[2]
        if pid.isdigit() and _pid_alive(int(pid)):
            continue  # another instance is using it
        shutil.rmtree(d, ignore_errors=True)
        log.info("Removed leftover buffer %s", d)


# ----------------------------------------------------------------------------- engine
class CaptureEngine:
    def __init__(self, cfg: dict, ffmpeg: str, notify, on_state):
        self.cfg = cfg
        self.ffmpeg = ffmpeg
        self.notify = notify          # notify(title, message)
        self.on_state = on_state      # called after any state change
        self.on_saved = lambda: None  # set by the app (tray icon flash)
        base = Path(cfg["temp_dir"] or tempfile.gettempdir()) / "ReplayRecorder"
        # One buffer folder per process: a replay can never pick up segments left over by a
        # previous session (crash, killed process) or written by another running instance.
        self.seg_dir = base / f"segments-{os.getpid()}"
        _remove_stale_buffers(base, self.seg_dir)
        self.seg_dir.mkdir(parents=True, exist_ok=True)

        self.replay_on = False
        self.recording = False
        self.record_from = None
        self.record_started = 0.0
        self.record_app = "Desktop"
        self._started_of: dict[int, float] = {}   # first segment -> when that recording started
        self.last_folder: Path | None = None       # where the last clip was saved (tray: Open Recordings)

        self._lock = threading.RLock()
        self._pinned: set[int] = set()
        self._proc: subprocess.Popen | None = None
        self._feeder: AudioFeeder | None = None
        self._audio: AudioCapture | None = None
        self._stderr = deque(maxlen=40)
        self._stopping = False
        self._mode_ok: str | None = None   # capture mode that worked last time
        self._restarts = 0
        self._quit = threading.Event()
        self._t0: float | None = None       # wall-clock start of the current segment timeline
        self.window_crop: tuple | None = None
        self._saves: list[threading.Thread] = []   # recordings still being written to disk
        self.window_app = ""
        self._fps_warned = 0.0                      # last "couldn't keep the frame rate" warning

        self._auto_size()
        enc = list_encoders(ffmpeg)
        self.encoder = self._pick_encoder(enc)
        threading.Thread(target=self._monitor_loop, daemon=True, name="segment-monitor").start()
        if cfg["aspect_mode"] == "window":
            threading.Thread(target=self._window_loop, daemon=True, name="window-tracker").start()

    # ---------------- game window tracking
    def _window_loop(self):
        """Polls the foreground window. When a matching game window is found (or moved), the
        capture restarts cropped to it. Alt-tabbing away keeps the last known area."""
        pending, seen = None, 0
        while not self._quit.wait(0.5):
            mons = monitor_rects()
            idx = int(self.cfg["monitor_index"])
            found = find_game_window(self.cfg, mons[idx] if idx < len(mons) else mons[0])
            if not found:
                pending, seen = None, 0
                continue
            app, crop = found
            if crop == self.window_crop:
                pending, seen = None, 0
                continue
            # require the same position twice in a row so we don't restart while it's being dragged
            if crop == pending:
                seen += 1
            else:
                pending, seen = crop, 1
            if seen >= 2:
                pending, seen = None, 0
                self._apply_window(app, crop)

    def _apply_window(self, app: str, crop: tuple):
        with self._lock:
            first = self.window_crop is None
            self.window_crop, self.window_app = crop, app
            running = self._proc is not None and self._proc.poll() is None
            log.info("Game window %s: %dx%d at (%d, %d)", app, *crop)
            if running:
                self._stopping = True
                self._teardown()
                self._stopping = False
                self._start_pipeline()
        if first or running:
            self.notify(_("Game window detected") if first else _("Game window moved"),
                        _("{app}: capturing {w}x{h} at ({x}, {y})").format(app=app, w=crop[0], h=crop[1], x=crop[2],
                                                                           y=crop[3]))
        self.on_state()

    def _auto_size(self):
        """output_width / output_height 0 (config.json): from the captured screen (detect.output_size), in memory
        only: config.json keeps 0, so another screen gets its own size next start."""
        cfg = self.cfg
        if int(cfg["output_width"] or 0) > 0 and int(cfg["output_height"] or 0) > 0:
            return
        sizes = monitor_sizes() or [detect.primary_screen()]
        idx = int(cfg["monitor_index"])
        sw, sh = sizes[idx] if idx < len(sizes) else sizes[0]
        cfg["output_width"], cfg["output_height"] = detect.output_size(sw, sh)
        log.info("Output size from the screen (%dx%d): %dx%d", sw, sh, cfg["output_width"], cfg["output_height"])

    # ---------------- encoder / command line
    def _pick_encoder(self, available: str) -> str:
        codec = self.cfg["codec"]
        want = str(self.cfg["encoder"]).lower()
        if want == "auto":
            found = detect.vendors()
            name = detect.auto_encoder(codec, available, self.ffmpeg, found)
            log.info("Encoder auto: GPUs %s -> %s", ", ".join(n for _, n in detect.gpus()) or "none", name)
            return name
        if want in ("nvenc", "amf", "qsv"):
            name = f"{codec}_{want}"
            if name in available:
                return name
            log.warning("%s not available in this FFmpeg build, using CPU encoder", name)
            self.notify(_("Encoder"), _("{name} not available - falling back to CPU encoding (slower).").format(
                name=name), error=True)
        return detect.CPU[codec]

    def _hw(self) -> bool:
        return self.encoder.endswith(("_nvenc", "_amf", "_qsv"))

    def _video_filter(self, download: bool) -> tuple[str, tuple[int, int]]:
        cfg = self.cfg
        sizes = monitor_sizes()
        idx = int(cfg["monitor_index"])
        sw, sh = sizes[idx] if idx < len(sizes) else sizes[0]
        geo = plan_geometry(cfg, sw, sh, self.window_crop)
        log.info("Screen %dx%d -> geometry %s", sw, sh, geo)

        src = (f"ddagrab=output_idx={idx}:framerate={int(cfg['fps'])}"
               f":draw_mouse={1 if cfg['draw_mouse'] else 0}:dup_frames=1")
        if geo["crop"]:
            cw, ch, ox, oy = geo["crop"]
            src += f":video_size={cw}x{ch}:offset_x={ox}:offset_y={oy}"

        cpu_needed = download or geo["scale"] is not None or not self.encoder.endswith("_nvenc")
        # (AMF / Quick Sync: frames through system RAM, no zero-copy path here)
        if not cpu_needed:
            return src, geo["size"]            # zero-copy: GPU frames straight into NVENC

        chain = [src, "hwdownload", "format=bgra"]
        if geo["scale"]:
            kind, ow, oh = geo["scale"]
            opts = f"flags=lanczos:out_color_matrix=bt709:out_range=tv"
            if kind == "fit":
                chain += [f"scale={ow}:{oh}:force_original_aspect_ratio=decrease:{opts}",
                          f"pad={ow}:{oh}:-1:-1:black"]
            else:
                chain += [f"scale={ow}:{oh}:{opts}"]
            chain.append("format=nv12" if self._hw() else "format=yuv420p")
        elif not self.encoder.endswith("_nvenc"):
            chain.append("format=nv12" if self._hw() else "format=yuv420p")
        return ",".join(chain), geo["size"]

    def _video_args(self) -> list[str]:
        cfg = self.cfg
        fps, seg = int(cfg["fps"]), int(cfg["segment_seconds"])
        maxrate = f"{int(cfg['max_bitrate_mbps'])}M"
        bufsize = f"{int(cfg['max_bitrate_mbps']) * 2}M"
        q = str(int(cfg["quality"]))
        e = self.encoder
        args = ["-c:v", e]
        if e.endswith("_nvenc"):
            args += ["-preset", cfg["preset"], "-tune", "hq", "-rc", "vbr", "-cq", q, "-b:v", "0",
                     "-maxrate", maxrate, "-bufsize", bufsize, "-spatial-aq", "1"]
            if e == "h264_nvenc":
                args += ["-profile:v", "high"]
        elif e.endswith("_amf"):          # constant quality (quality: the same 16-23 scale as NVENC's cq)
            args += ["-quality", "balanced", "-rc", "cqp", "-qp_i", q, "-qp_p", q]
            if e == "h264_amf":
                args += ["-profile:v", "high"]
        elif e.endswith("_qsv"):
            args += ["-preset", "medium", "-global_quality", q]
            if e == "h264_qsv":
                args += ["-profile:v", "high"]
        elif e == "libx264":
            args += ["-preset", "veryfast", "-crf", q, "-maxrate", maxrate, "-bufsize", bufsize]
        elif e == "libx265":
            args += ["-preset", "veryfast", "-crf", q]
        else:
            args += ["-preset", "10", "-crf", q]
        # a keyframe at every segment boundary so any segment can start a clip
        args += ["-g", str(fps * seg), "-force_key_frames", f"expr:gte(t,n_forced*{seg})"]
        return args

    def _build_cmd(self, download: bool, start_number: int, audio_rate: int | None) -> list[str]:
        """Picture and sound are both stamped with real (wall-clock) time since self._t0, and FFmpeg keeps those
        stamps (-copyts), so they line up whatever the start-up delay of each input:
          * picture: ddagrab's own timestamps are capture times relative to its first frame; setpts moves them to
            the wall clock using the first frame's clock time (RTCTIME, µs). FFmpeg used to start the picture at 0
            from its first frame, which comes 0.15-0.55 s after the sound started (screen capture start-up, slower
            with a heavy game): the sound was late by that much.
          * sound: sample k is fed at anchor + k/rate (AudioFeeder) and holds sound heard CUSHION_S earlier (the
            jitter buffer is held at that level). It is stamped with the time it is fed (anchor - t0 + k/rate), NOT
            the time it was heard: FFmpeg pauses an input that runs more than 0.1 s ahead of the others (its
            scheduler), and with the sound stamped CUSHION_S back the screen grab was paused all the time; ddagrab
            then repeated its last frame for the frames it missed (28-43 % duplicate frames, ~42 real fps out of
            60, even with a 90 fps game). The segments therefore hold the sound CUSHION_S late, and _export moves it
            back by AUDIO_LATE_S (-itsoffset) when it writes the clip.
        The same clock also keeps timestamps increasing across capture restarts (window moved, crash recovery),
        so segments from different runs concatenate into one playable clip."""
        vf, size = self._video_filter(download)
        if self._t0 is None:
            self._t0 = time.time() - 1.0   # (a second of room: the sound starts slightly before "now")
        t0_us = int(self._t0 * 1_000_000)
        stamp = (f"setpts='if(eq(N,0),st(0,RTCTIME-PTS*TB*1000000));"
                 f"PTS+(ld(0)-{t0_us})/(TB*1000000)'")
        src, _, rest = vf.partition(",")   # right after ddagrab, before any copy/scale delay
        vf = ",".join(p for p in (src, stamp, rest) if p)
        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin" if audio_rate is None else "-y",
               "-copyts", "-f", "lavfi", "-i", vf]
        self._anchor = None
        if audio_rate:
            cmd += ["-f", "f32le", "-ar", str(audio_rate), "-ac", "2",
                    "-i", "pipe:0", "-map", "0:v", "-map", "1:a"]
        cmd += self._video_args()
        if audio_rate:
            # stamped by sample count (the feeder never skips a sample). Not -itsoffset + aresample=async: with
            # -copyts that filled the stream with silence from 0 (14 s of it after a restart 14 s in).
            self._anchor = clock_anchor()
            off = self._anchor[0] - self._t0 + int(self.cfg["audio_offset_ms"]) / 1000   # (+AUDIO_LATE_S)
            cmd += ["-c:a", "aac", "-b:a", f"{int(self.cfg['audio_bitrate_kbps'])}k",
                    "-af", f"asetpts=N/SR/TB+{off:.6f}/TB"]
        cmd += ["-f", "segment", "-segment_time", str(self.cfg["segment_seconds"]),
                "-segment_format", "mpegts", "-reset_timestamps", "0",
                "-segment_start_number", str(start_number),
                str(self.seg_dir / "seg_%08d.ts")]
        self.output_size = size
        return cmd

    # ---------------- segments
    def _segments(self) -> list[tuple[int, Path]]:
        out = []
        for p in self.seg_dir.iterdir():
            m = SEG_RE.search(p.name)
            if m:
                out.append((int(m.group(1)), p))
        out.sort()
        return out

    def _newest_index(self) -> int:
        segs = self._segments()
        return segs[-1][0] if segs else -1

    def _monitor_loop(self):
        while not self._quit.wait(0.5):
            with self._lock:
                proc = self._proc
                need = self.replay_on or self.recording
                if proc and proc.poll() is not None and need and not self._stopping:
                    log.error("FFmpeg exited (code %s):\n%s", proc.returncode, "\n".join(self._stderr))
                    self._teardown()
                    self._restarts += 1
                    if self._restarts <= 5:
                        self.notify(_("Capture restarted"), _("The capture process stopped and was restarted."),
                                    error=True)
                        threading.Thread(target=self._start_pipeline, daemon=True).start()
                    else:
                        self.replay_on = self.recording = False
                        self.notify(_("Capture failed"), _("FFmpeg keeps crashing - see app.log."), error=True)
                        self.on_state()
                        continue
                self._cleanup()

    def _cleanup(self):
        segs = self._segments()
        if not segs:
            return
        newest = segs[-1][0]
        keep = math.ceil(self.cfg["replay_seconds"] / self.cfg["segment_seconds"]) + 2 if self.replay_on else 1
        min_idx = newest - keep + 1
        if self.recording and self.record_from is not None:
            min_idx = min(min_idx, self.record_from)
        for idx, p in segs:
            if idx < min_idx and idx not in self._pinned:
                try:
                    p.unlink()
                except OSError:
                    pass  # still open; next pass

    # ---------------- pipeline lifecycle
    def _start_pipeline(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return True
            self._stopping = False
            start_number = self._newest_index() + 1
            modes = {"zerocopy": [False], "download": [True]}.get(self.cfg["capture_mode"], None)
            if modes is None:  # auto
                modes = [self._mode_ok == "download"] if self._mode_ok else [False, True]

            self._audio = AudioCapture(self.cfg)
            try:
                self._audio.open()
            except Exception as e:
                log.exception("Audio init failed: %s", e)
            rate = self._audio.rate if self._audio.enabled else None

            for download in modes:
                cmd = self._build_cmd(download, start_number, rate)
                log.info("Starting: %s", subprocess.list2cmdline(cmd))
                self._stderr.clear()
                self._proc = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE if rate else subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
                threading.Thread(target=self._read_stderr, args=(self._proc,), daemon=True).start()
                if rate:
                    self._feeder = AudioFeeder(self._audio, self._proc.stdin, self._anchor)
                    self._feeder.start()
                if self._wait_first_segment(start_number):
                    self._mode_ok = "download" if download else "zerocopy"
                    log.info("Capture running (%s, %s, %dx%d)", self._mode_ok, self.encoder, *self.output_size)
                    return True
                log.warning("Capture mode %s failed:\n%s", "download" if download else "zerocopy",
                            "\n".join(self._stderr))
                self._kill_proc()
            self._audio.close()
            self._audio = None
            self.notify(_("Capture failed"), _("Could not start screen capture. See app.log."), error=True)
            return False

    def _wait_first_segment(self, start_number: int) -> bool:
        deadline = time.time() + 8 + self.cfg["segment_seconds"]
        first = self.seg_dir / f"seg_{start_number:08d}.ts"
        while time.time() < deadline:
            if self._proc.poll() is not None:
                return False
            if first.exists() and first.stat().st_size > 0:
                return True
            time.sleep(0.2)
        return False

    def _read_stderr(self, proc):
        for line in iter(proc.stderr.readline, b""):
            text = line.decode(errors="replace").rstrip()
            if text:
                self._stderr.append(text)
                log.debug("ffmpeg: %s", text)

    def _kill_proc(self):
        if self._feeder:
            self._feeder.stop()
            self._feeder = None
        if self._proc:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
            except OSError:
                pass
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(5)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            self._proc = None

    def _teardown(self):
        self._kill_proc()
        if self._audio:
            self._audio.close()
            self._audio = None

    def _update_pipeline(self):
        with self._lock:
            need = self.replay_on or self.recording
            running = self._proc is not None and self._proc.poll() is None
        if need and not running:
            self._restarts = 0
            return self._start_pipeline()
        if not need and running:
            with self._lock:
                self._stopping = True
                self._teardown()
                self._t0 = None
                for _i, p in self._segments():
                    try:
                        p.unlink()
                    except OSError:
                        pass
        return True

    # ---------------- public actions
    def set_replay(self, on: bool):
        with self._lock:
            self.replay_on = on
        ok = self._update_pipeline()
        if on and not ok:
            with self._lock:
                self.replay_on = False
        elif on:
            self.notify(_("Instant Replay on"), _("Last {n} s are kept. Press {keys} to save.").format(
                n=self.cfg['replay_seconds'], keys=self.cfg['hotkeys']['save_replay'].upper()))
        else:
            self.notify(_("Instant Replay off"), "")
        self.on_state()

    def toggle_replay(self):
        self.set_replay(not self.replay_on)

    def toggle_record(self):
        if self.recording:
            self.stop_record()
        else:
            self.start_record()

    def start_record(self):
        with self._lock:
            if self.recording:
                return
            self.recording = True
            self.record_app = foreground_app_name()
        if not self._update_pipeline():
            with self._lock:
                self.recording = False
            self.on_state()
            return
        with self._lock:
            self.record_from = max(0, self._newest_index())
            self.record_started = time.time()
            log.info("Recording from segment %d (%s)", self.record_from, self.record_app)
        self.notify(_("Recording started"), _("Press {keys} to stop.").format(
            keys=self.cfg['hotkeys']['toggle_record'].upper()))
        self._beep()
        self.on_state()

    def stop_record(self):
        """Stops instantly (so the next key press starts a new recording right away); the file is
        finished and saved in the background."""
        with self._lock:
            if not self.recording:
                return
            first, app, started = self.record_from, self.record_app, self.record_started
            self._started_of[first] = started
            current = self._newest_index()
            # protect this recording's pieces (including the one being written and the next one)
            # from the buffer cleanup until the file is saved
            pin = set(range(first, current + 3))
            self._pinned.update(pin)
            self.recording = False
            self.record_from = None
            log.info("Stop after %.1f s (segments %d..%d+)", time.time() - started, first, current)
        self.on_state()
        self._beep()
        t = threading.Thread(target=self._finish_recording, args=(first, current, app, pin),
                             daemon=True, name="save-recording")
        self._saves = [s for s in self._saves if s.is_alive()] + [t]
        t.start()

    def _finish_recording(self, first: int, current: int, app: str, pin: set[int]):
        try:
            last = self._wait_segment_closed(current)
            with self._lock:
                segs = [(i, p) for i, p in self._segments() if first <= i <= last]
            self._export(segs, "Recording", app, None, started=self._started_of.pop(first, None))
        finally:
            with self._lock:
                self._pinned.difference_update(pin)
        self._update_pipeline()  # stops capture if neither replay nor a new recording needs it

    def save_replay(self):
        with self._lock:
            if not self.replay_on:
                self.notify(_("Instant Replay is off"), _("Turn it on first."), error=True)
                return
        app = foreground_app_name()
        self._beep()
        last = self._wait_segment_closed()
        # whole pieces (no -sseof cut: with stream copy it started the sound up to a piece before the first picture)
        n = math.ceil(self.cfg["replay_seconds"] / self.cfg["segment_seconds"])
        with self._lock:
            segs = [(i, p) for i, p in self._segments() if i <= last][-n:]
            self._pinned.update(i for i, _ in segs)
        self._export(segs, "Replay", app, self.cfg["replay_seconds"])

    def _wait_segment_closed(self, current: int | None = None) -> int:
        """Wait until the segment being written right now is finished, so the clip includes 'now'."""
        if current is None:
            current = self._newest_index()
        deadline = time.time() + self.cfg["segment_seconds"] + 3
        while time.time() < deadline:
            if self._newest_index() > current or self._proc is None or self._proc.poll() is not None:
                break
            time.sleep(0.1)
        newest = self._newest_index()
        return current if newest > current else newest

    def _reload_output_dir(self):
        """Honkai Studio (Settings › Folders) may have changed the save folder in config.json since start."""
        try:
            from config import CONFIG_PATH
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
            if user.get("output_dir"):
                self.cfg["output_dir"] = user["output_dir"]
            if "organize_by_app" in user:
                self.cfg["organize_by_app"] = bool(user["organize_by_app"])
        except Exception:
            pass

    def _export(self, segs: list[tuple[int, Path]], kind: str, app: str, tail_seconds: int | None,
                started: float | None = None):
        if not segs:
            self.notify(_("Nothing to save"), _("No video in the buffer yet."), error=True)
            return
        self._reload_output_dir()
        out_dir = Path(self.cfg["output_dir"])
        if self.cfg["organize_by_app"]:
            out_dir = out_dir / app
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
        out = out_dir / f"{app} {kind} {stamp}.mp4"
        n = 2
        while out.exists() or out.with_suffix(".ts.part").exists():  # two saves in the same second
            out = out_dir / f"{app} {kind} {stamp} ({n}).mp4"
            n += 1
        tmp = out.with_suffix(".ts.part")
        try:
            with open(tmp, "wb") as w:            # MPEG-TS segments can be byte-concatenated
                for _i, p in segs:
                    with open(p, "rb") as r:
                        shutil.copyfileobj(r, w, 1 << 20)
        finally:
            with self._lock:
                self._pinned.difference_update(i for i, _ in segs)

        cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        codecs = ["-c", "copy"]
        starts = self._stream_starts(tmp)
        inputs, maps = ["-i", str(tmp)], ["-map", "0"]
        if "audio" in starts:
            # the buffer holds the sound AUDIO_LATE_S late (_build_cmd): the same file read twice, sound moved back
            starts["audio"] -= AUDIO_LATE_S
            inputs = ["-i", str(tmp), "-itsoffset", f"{-AUDIO_LATE_S:.6f}", "-i", str(tmp)]
            maps = ["-map", "0:v", "-map", "1:a"]
        if "audio" in starts and "video" in starts and starts["video"] - starts["audio"] > 0.1:
            # The sound starts before the first picture (moved back by AUDIO_LATE_S, or a clip from a capture's first
            # seconds: the screen grab starts up later). Cut that sound so both start together: tools that line each
            # stream up from its own start (Video Maker) would otherwise play the sound early.
            cmd += ["-copyts"]
            codecs = ["-c:v", "copy", "-c:a", "aac", "-b:a", f"{int(self.cfg['audio_bitrate_kbps'])}k",
                      "-af", f"atrim=start={starts['video']:.6f}"]
        cmd += [*inputs, *maps, *codecs, "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart", str(out)]
        res = subprocess.run(cmd, capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
        if res.returncode == 0 and out.exists():
            tmp.unlink(missing_ok=True)
            log.info("Saved %s (%d segments %d..%d, %s)", out, len(segs), segs[0][0], segs[-1][0],
                     self._describe(out))
            seconds = self._write_sidecar(out, kind, app, len(segs), tail_seconds, started)
            threading.Thread(target=self._frame_check, args=(out, seconds), daemon=True, name="frame-check").start()
            self.last_folder = out_dir
            self.notify(_("Recording saved") if kind == "Recording" else _("Replay saved"), str(out))
            self.on_saved()
        else:
            keep = out.with_suffix(".ts")
            tmp.replace(keep)
            log.error("Remux failed: %s", res.stderr)
            self.notify(_("Recording saved as .ts") if kind == "Recording" else _("Replay saved as .ts"),
                        _("MP4 conversion failed; raw file kept: {file}").format(file=keep), error=True)

    def _write_sidecar(self, out: Path, kind: str, app: str, n_segs: int, tail_seconds: int | None,
                       started: float | None) -> float:
        """<video>.json next to the video, written once the video is complete: Video Maker's Recordings
        window reads a take only when its .json is there (so never a half-written file). Returns its length."""
        seconds = tail_seconds or n_segs * self.cfg["segment_seconds"]
        info = {
            "recorder": "Honkai Recorder", "version": 1,
            "file": out.name, "kind": kind, "app": app, "game": GAMES.get(app.lower(), ""),
            "saved": datetime.now().isoformat(timespec="seconds"),
            "started": datetime.fromtimestamp(started).isoformat(timespec="seconds") if started else None,
            "seconds": seconds,
        }
        tmp = out.with_suffix(".json.part")
        try:
            tmp.write_text(json.dumps(info, indent=1), encoding="utf-8")
            tmp.replace(out.with_suffix(".json"))
        except OSError as e:
            log.warning("Could not write %s: %s", out.with_suffix(".json"), e)
        return seconds

    def _frame_check(self, out: Path, seconds: float):
        """In the background after a save: how many different pictures per second the clip really has (a game that
        can't keep the frame rate, or a capture that misses frames, gives repeated frames: judder). Written into the
        clip's .json as "unique_fps", logged, and a warning when it is below frame_check_ratio x fps."""
        ratio = float(self.cfg.get("frame_check_ratio") or 0)
        if ratio <= 0:
            return
        fps = int(self.cfg["fps"])
        t = time.time()
        try:
            res = frame_health(self.ffmpeg, out, fps, seconds)
        except Exception as e:
            log.warning("Frame check of %s failed: %s", out.name, e)
            return
        if res is None:
            log.info("Frame check %s: too little movement to judge (%.1f s)", out.name, time.time() - t)
            return
        log.info("Frame check %s: %.1f different frames/s of %d (%d repeated of %d sampled, %.1f s)", out.name,
                 res["unique_fps"], fps, res["repeated"], res["frames"], time.time() - t)
        side = out.with_suffix(".json")
        try:
            info = json.loads(side.read_text(encoding="utf-8"))
            info["fps"], info["unique_fps"] = fps, res["unique_fps"]
            part = side.with_suffix(".json.part")
            part.write_text(json.dumps(info, indent=1), encoding="utf-8")
            part.replace(side)
        except (OSError, ValueError) as e:
            log.warning("Could not add the frame check to %s: %s", side, e)
        if res["unique_fps"] < ratio * fps and time.time() - self._fps_warned > 600:   # (once per 10 min at most)
            self._fps_warned = time.time()
            self.notify(_("Only {n} of {fps} fps").format(n=f"{res['unique_fps']:.0f}", fps=fps),
                        _("{file}: the game or the capture couldn't keep {fps} fps (judder). Check the game's "
                          "FPS limit, lower its graphics, or switch a laptop to dGPU-only / MUX mode.").format(
                            file=out.name, fps=fps), error=True)

    def _ffprobe(self) -> str:
        probe = Path(self.ffmpeg).with_name("ffprobe.exe")
        return str(probe if probe.exists() else Path(shutil.which("ffprobe") or "ffprobe"))

    def _stream_starts(self, path: Path) -> dict[str, float]:
        """{'video': first timestamp, 'audio': ...} of a file, in seconds; {} if it can't be read."""
        try:
            r = subprocess.run([self._ffprobe(), "-v", "error", "-show_entries", "stream=codec_type,start_time",
                                "-of", "csv=p=0", str(path)],
                               capture_output=True, text=True, timeout=20, creationflags=CREATE_NO_WINDOW)
            out = {}
            for line in r.stdout.split():
                kind, _sep, t = line.partition(",")
                if t and t != "N/A" and kind not in out:
                    out[kind] = float(t)
            return out
        except Exception:
            return {}

    def _describe(self, path: Path) -> str:
        """Real length of a saved file, for the log (helps diagnose short or broken clips)."""
        try:
            r = subprocess.run([self._ffprobe(), "-v", "error", "-show_entries",
                                "stream=codec_type,duration,nb_frames", "-of", "compact", str(path)],
                               capture_output=True, text=True, timeout=20, creationflags=CREATE_NO_WINDOW)
            return " | ".join(l.replace("stream|", "") for l in r.stdout.split())
        except Exception as e:
            return f"probe failed: {e}"

    def _beep(self):
        if self.cfg["sounds"]:
            try:
                import winsound
                winsound.MessageBeep(winsound.MB_OK)
            except Exception:
                pass

    def shutdown(self):
        if self.recording:
            self.stop_record()
        for t in list(self._saves):   # let pending saves finish before the buffer is deleted
            t.join(30)
        with self._lock:
            self._stopping = True
            self.replay_on = False
            self._teardown()
        self._quit.set()
        shutil.rmtree(self.seg_dir, ignore_errors=True)
