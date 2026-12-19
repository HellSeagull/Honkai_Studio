"""Rendering engine: cuts every clip by rule, normalises it, joins everything and lays music on top."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field, fields, asdict
from pathlib import Path
from typing import Callable

import math

from .rules import MUSIC_DURING, SECTIONS, Cut, PresetBook, RuleSet, during_sections, parse_repeat

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:  # pragma: no cover
        raise RuntimeError("ffmpeg not found. Install it or run: pip install imageio-ffmpeg") from e


FFMPEG = find_ffmpeg()


@dataclass
class MediaInfo:
    duration: float | None
    has_video: bool
    has_audio: bool
    is_image: bool = False


_probe_cache: dict[tuple[str, float], MediaInfo] = {}


def probe(path: str) -> MediaInfo:
    p = Path(path)
    key = (str(p), p.stat().st_mtime if p.exists() else 0)
    if key in _probe_cache:
        return _probe_cache[key]
    if p.suffix.lower() in IMAGE_EXT:
        info = MediaInfo(None, True, False, True)
    else:
        r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(p)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        err = r.stderr
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
        dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None
        info = MediaInfo(dur, bool(re.search(r"Stream #.*Video:", err)) and "attached pic" not in err,
                         bool(re.search(r"Stream #.*Audio:", err)))
    _probe_cache[key] = info
    return info


DEFAULT_SETTINGS = {
    "width": 2560,
    "height": 1440,
    "fps": 60,
    "crf": 23,
    "codec": "av1-gpu",     # av1-gpu = NVIDIA AV1, ~half the size of x264 at the same quality and speed (falls back to x264
                            # without an RTX 40+ GPU); x264 = plays everywhere; x265 = ~15-20% smaller than x264, ~8x slower
    "preset": "veryfast",   # x264 speed preset
    "x265_preset": "medium",
    "fade": 0.3,            # fade from/to black at each clip boundary (s), 0 = hard cut
    "image_duration": 4.0,  # length of still images used as intro/outro
    "fill": True,           # video clips of another shape: scaled up to cover the frame, the overflow cut off evenly
                            # (False: fitted inside, black bars); still pictures are always fitted whole
    "music_volume": 0.8,
    "clip_volume": 1.0,     # volume of the clips' own sound
    "music_fade_in": 1.0,
    "music_fade_out": 3.0,
    "music_during": "all",  # all, or sections joined by "+": intro+card, card+content, content+outro...
    "music_loop": True,
    "music_per_clip": False,   # content music: one track per content clip (in order, then from the first again),
                               # fading in at the clip's start and out at its end; Loop = a shorter track starts again
    "duck": True,           # sidechain: music dips while the clips have sound
    "duck_threshold_db": -30,
    "duck_ratio": 6,
    "duck_attack_ms": 20,
    "duck_release_ms": 600,
    "loudness_lufs": -14,   # final loudness target, 0 = off
    "output": "",
}


@dataclass
class Project:
    intro: list[str] = field(default_factory=list)
    card: list[str] = field(default_factory=list)      # still image(s) between intro and content
    content: list[str] = field(default_factory=list)
    characters: list[str] = field(default_factory=list)  # character card images after the content, before the outro
    outro: list[str] = field(default_factory=list)
    music: list[str] = field(default_factory=list)
    music_repeat: dict = field(default_factory=dict)   # path -> 1, 2, ... or "fill" (overrides the rules)
    rules_file: str = ""
    preset: str = ""
    settings: dict = field(default_factory=lambda: dict(DEFAULT_SETTINGS))
    thumbnail: str = ""                                 # the YouTube thumbnail (Card step); empty: the card is used

    def save(self, path: str | Path):
        Path(path).write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "Project":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        settings = dict(DEFAULT_SETTINGS)
        settings.update(data.get("settings", {}))
        data["settings"] = settings
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})     # keys of newer versions are skipped

    def cover(self) -> str:
        """The picture that stands for the video: its thumbnail, else its card."""
        if self.thumbnail and Path(self.thumbnail).exists():
            return self.thumbnail
        return self.card[0] if self.card else ""

    def segments(self) -> list[tuple[str, str]]:
        return [(sec, f) for sec in SECTIONS for f in getattr(self, sec)]


@dataclass
class PlannedClip:
    section: str
    path: str
    cut: Cut
    info: MediaInfo
    start: float
    src_len: float | None   # seconds read from the source
    out_len: float          # seconds in the final video


def plan(project: Project, rules: RuleSet) -> list[PlannedClip]:
    out = []
    img_dur = float(project.settings["image_duration"])
    cuts = {sec: iter(rules.section_cuts(getattr(project, sec), sec)) for sec in SECTIONS}
    for section, path in project.segments():
        info = probe(path)
        cut = next(cuts[section])
        if info.is_image:
            length = cut.duration or img_dur
            out.append(PlannedClip(section, path, cut, info, 0, length, length))
            continue
        start, src_len = cut.window(info.duration)
        if src_len is None:
            raise RuntimeError(f"Cannot read the length of {path}")
        out.append(PlannedClip(section, path, cut, info, start, src_len, src_len / cut.speed))
    return out


def plan_music(project: Project, rules: RuleSet) -> list[PlannedClip]:
    out = []
    for path in project.music:
        info = probe(path)
        for cut in rules.music_cuts(path):
            if project.music_repeat.get(path) not in (None, ""):
                cut.repeat = parse_repeat(project.music_repeat[path])
            start, length = cut.window(info.duration)
            if length is None:
                raise RuntimeError(f"Cannot read the length of {path}")
            out.append(PlannedClip("music", path, cut, info, start, length, length))
    return out


def music_groups(tracks: list[PlannedClip], default_during: str) -> dict[str, list[PlannedClip]]:
    """Tracks grouped by the part of the video they play over (in list order inside a group)."""
    groups: dict[str, list[PlannedClip]] = {}
    for t in tracks:
        groups.setdefault(t.cut.during or default_during, []).append(t)
    return groups


def loops_in(during: str, main: str) -> bool:
    """Loop the music applies to the main music only (the part chosen in Plays during), not to a piece a rule
    puts in another part (an intro / outro sting)."""
    return during == main


def music_range(clips: list[PlannedClip], during: str) -> tuple[float, float] | None:
    """(start, end) in the final video where the music plays; None if that part is empty."""
    try:
        wanted = during_sections(during)
    except ValueError as e:
        raise RuntimeError(f"music {e}") from None
    t, start, end = 0.0, None, None
    for c in clips:
        if c.section in wanted:
            start = t if start is None else start
            end = t + c.out_len
        t += c.out_len
    return None if start is None else (start, end)


def per_clip_slots(parts: list[tuple[str, float]], during: str, n_tracks: int) -> list[tuple[float, float, int]] | None:
    """"One track per clip": (start, end, track index) for each content clip, tracks taken in order and again from
    the first when there are more clips. parts = (section, length) of every clip of the video, in order.
    None when it doesn't apply: music that plays over more than the content, or no track."""
    try:
        if during_sections(during) != {"content"} or not n_tracks:
            return None
    except ValueError:
        return None
    out, t = [], 0.0
    for sec, k in parts:
        if sec == "content":
            out.append((t, t + k, len(out) % n_tracks))
        t += k
    return out


CODECS = ["av1-gpu", "x264", "x265"]

# NVENC's AV1 quality scale is not the same as x264's CRF. On 1440p60 gameplay, cq = CRF + 17 gives the
# same or better quality (VMAF 86.6 vs 84.9 at CRF 23) at about half the size, in about the same time.
AV1_CQ_OFFSET = 17
_gpu_av1: bool | None = None


def gpu_av1_available() -> bool:
    """True if ffmpeg can encode AV1 on this machine's NVIDIA GPU (RTX 40 series or newer)."""
    global _gpu_av1
    if _gpu_av1 is None:
        try:
            r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "color=black:s=256x256:d=0.1", "-c:v", "av1_nvenc", "-f", "null", "-"],
                               capture_output=True, timeout=30, creationflags=NO_WINDOW)
            _gpu_av1 = r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            _gpu_av1 = False
    return _gpu_av1


def video_codec_args(s: dict) -> list[str]:
    """Encoder options for each clip. The CRF field is one quality level, translated for each codec."""
    if s.get("codec") == "av1-gpu":
        cq = max(1, min(63, int(round(float(s["crf"]))) + AV1_CQ_OFFSET))
        return ["-c:v", "av1_nvenc", "-preset", "p1", "-tune", "hq", "-rc", "vbr", "-cq", str(cq), "-b:v", "0"]
    if s.get("codec") == "x265":
        return ["-c:v", "libx265", "-preset", str(s.get("x265_preset", "medium")), "-crf", str(s["crf"]),
                "-x265-params", "log-level=error", "-tag:v", "hvc1"]
    return ["-c:v", "libx264", "-preset", str(s["preset"]), "-crf", str(s["crf"])]


def tag_args(s: dict) -> list[str]:
    """When copying HEVC into the final MP4: hvc1 so Windows/Apple players open it too."""
    return ["-tag:v", "hvc1"] if s.get("codec") == "x265" else []


class Cancelled(Exception):
    pass


ProgressFn = Callable[[float, str], None]


class Renderer:
    def __init__(self, project: Project, rules: RuleSet, progress: ProgressFn | None = None):
        self.project = project
        self.rules = rules
        self.progress = progress or (lambda f, m: None)
        self._proc: subprocess.Popen | None = None
        self._cancel = threading.Event()
        self.log: list[str] = []

    def cancel(self):
        self._cancel.set()
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    # ---------------------------------------------------------------- ffmpeg
    def _run(self, args: list[str], expected: float | None, lo: float, hi: float, msg: str):
        if self._cancel.is_set():
            raise Cancelled()
        cmd = [FFMPEG, "-hide_banner", "-y", "-nostats", "-progress", "pipe:1", *args]
        self.log.append(subprocess.list2cmdline(cmd))
        self.progress(lo, msg)
        self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                      encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        err_lines: list[str] = []
        t = threading.Thread(target=lambda: err_lines.extend(self._proc.stderr), daemon=True)
        t.start()
        for line in self._proc.stdout:
            if expected and line.startswith("out_time_us="):
                try:
                    done = int(line.split("=")[1]) / 1e6
                    self.progress(lo + (hi - lo) * min(1.0, done / expected), msg)
                except ValueError:
                    pass
        self._proc.wait()
        t.join(2)
        if self._cancel.is_set():
            raise Cancelled()
        if self._proc.returncode != 0:
            tail = "".join(err_lines[-15:])
            raise RuntimeError(f"ffmpeg failed while: {msg}\n\n{tail}")
        self.progress(hi, msg)

    # --------------------------------------------------------------- render
    def render(self, output: str) -> str:
        s = self.settings = dict(self.project.settings)
        if s.get("codec") == "av1-gpu" and not gpu_av1_available():
            s["codec"] = "x264"
            self.log.append("No NVIDIA AV1 encoder found: using x264 instead.")
            self.progress(0.0, "No NVIDIA AV1 encoder found: using x264 instead")
        clips = plan(self.project, self.rules)
        if not clips:
            raise RuntimeError("Nothing to render: add at least one video.")
        total = sum(c.out_len for c in clips)
        Path(output).parent.mkdir(parents=True, exist_ok=True)      # a new render folder may not exist yet
        tmp = Path(tempfile.mkdtemp(prefix="videomaker_"))
        try:
            has_music = bool(self.project.music)
            seg_share = 0.85 if (has_music or s.get("loudness_lufs")) else 0.97
            seg_files = []
            done = 0.0
            for i, c in enumerate(clips):
                f = tmp / f"seg_{i:03d}.mp4"
                lo = seg_share * done / total
                done += c.out_len
                hi = seg_share * done / total
                self._segment(c, f, lo, hi, f"[{i + 1}/{len(clips)}] {c.section}: {Path(c.path).name}")
                seg_files.append(f)

            lst = tmp / "list.txt"
            lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in seg_files), encoding="utf-8")
            joined = tmp / "joined.mp4"
            self._run(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", *tag_args(s), str(joined)],
                      None, seg_share, seg_share + 0.02, "Joining clips")

            Path(output).parent.mkdir(parents=True, exist_ok=True)
            lufs = float(s.get("loudness_lufs") or 0)
            if not has_music and not lufs:
                self._run(["-i", str(joined), "-c", "copy", *tag_args(s), "-movflags", "+faststart", output],
                          None, 0.99, 1.0, "Writing output")
            else:
                args = ["-i", str(joined)]
                fc = f"[0:a]volume={float(s['clip_volume'])}"
                beds = []
                if has_music:
                    groups = music_groups(plan_music(self.project, self.rules), s.get("music_during", "all"))
                    for g, (during, tracks) in enumerate(groups.items()):
                        slots = per_clip_slots([(c.section, c.out_len) for c in clips], during, len(tracks)) \
                            if s.get("music_per_clip") else None
                        if slots:
                            for j, (m0, m1, k) in enumerate(slots):
                                beds += self._clip_beds(args, len(beds) + 1, tracks[k], m0, m1,
                                                        j == 0, j == len(slots) - 1)
                            continue
                        rng = music_range(clips, during)
                        if rng is None:      # e.g. outro music but no outro clip
                            continue
                        m0, m1 = rng
                        music, filled, length = self._music_playlist(tmp, tracks, f"music_{g}.wav", m1 - m0)
                        # Loop is for the main music (Plays during): a piece a rule puts in another part (an
                        # intro / outro sting) plays once
                        loop = s.get("music_loop", True) and not filled and loops_in(during, s.get("music_during", "all"))
                        if loop:
                            args += ["-stream_loop", "-1"]
                        args += ["-i", str(music)]
                        span = m1 - m0
                        # the music ends at the span's end, or earlier when it is shorter and doesn't loop: it fades
                        # out there (a fade over the silence after it would leave a hard cut)
                        end = span if loop or not length else min(span, length)
                        fi = min(float(s["music_fade_in"]), end / 3)
                        fo = min(float(s["music_fade_out"]), end / 3)
                        # one bed per group: level, cut to the span it covers, fades, shifted to its start
                        beds.append(f"[{len(beds) + 1}:a]volume={float(s['music_volume'])},apad,atrim=0:{span:.3f},"
                                    f"asetpts=PTS-STARTPTS,afade=t=in:d={fi:.3f},"
                                    f"afade=t=out:st={end - fo:.3f}:d={fo:.3f},"
                                    f"adelay={int(m0 * 1000)}:all=1,apad")
                    has_music = bool(beds)
                if has_music:
                    if len(beds) == 1:
                        m = beds[0]
                    else:
                        m = (";".join(f"{b}[b{i}]" for i, b in enumerate(beds)) + ";"
                             + "".join(f"[b{i}]" for i in range(len(beds)))
                             + f"amix=inputs={len(beds)}:normalize=0:duration=longest")
                    if s.get("duck", True):
                        # sidechain: the clips' sound pushes the music down
                        thr = 10 ** (float(s["duck_threshold_db"]) / 20)
                        fc += (f",asplit=2[o][key];{m}[m0];[m0][key]sidechaincompress="
                               f"threshold={thr:.5f}:ratio={float(s['duck_ratio'])}:"
                               f"attack={float(s['duck_attack_ms'])}:release={float(s['duck_release_ms'])}[m];")
                    else:
                        fc += f"[o];{m}[m];"
                    fc += "[o][m]amix=inputs=2:duration=first:normalize=0"
                if lufs:
                    fc += f",loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample=48000"
                fc += ",alimiter=limit=0.89:level=false[a]"  # never above -1 dB
                self._run([*args, "-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy", *tag_args(s),
                           "-c:a", "aac", "-b:a", "192k", "-t", f"{total:.3f}",
                           "-movflags", "+faststart", output],
                          total, 0.89, 1.0, "Mixing sound" + (" and music" if has_music else ""))
            self.progress(1.0, f"Done: {output}  ({total:.1f}s)")
            return output
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _segment(self, c: PlannedClip, out: Path, lo: float, hi: float, msg: str):
        s = self.settings
        W, H, fps = int(s["width"]), int(s["height"]), s["fps"]
        fade = min(float(s["fade"]), c.out_len / 3)
        L = c.out_len
        args: list[str] = []
        if c.info.is_image:
            args += ["-loop", "1", "-framerate", str(fps), "-t", f"{L:.3f}", "-i", c.path]
        else:
            args += ["-ss", f"{c.start:.3f}", "-t", f"{c.src_len:.3f}", "-i", c.path]
        use_audio = c.info.has_audio and not c.cut.mute and not c.info.is_image
        if not use_audio:
            args += ["-f", "lavfi", "-t", f"{L:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]

        crop = ""
        if c.section == "content" and not c.info.is_image:
            # a windowed recording (the game smaller than the capture, in a black border): the game picture only,
            # so it fills the frame instead of keeping the recording's black bars
            from .identify import picture_box
            if (b := picture_box(c.path)):
                crop = (f"crop=iw*{b[2] - b[0]:.4f}:ih*{b[3] - b[1]:.4f}:iw*{b[0]:.4f}:ih*{b[1]:.4f},")
        if s.get("fill", True) and not c.info.is_image:     # cover the frame, the overflow cut off evenly
            size = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}"
        else:                                               # fitted whole, black bars where it doesn't fill
            size = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black"
        v = (f"[0:v]setpts=(PTS-STARTPTS)/{c.cut.speed},{crop}"
             f"{size},setsar=1,fps={fps},format=yuv420p")
        if fade > 0:
            v += f",fade=t=in:st=0:d={fade:.3f},fade=t=out:st={L - fade:.3f}:d={fade:.3f}"
        a = "[0:a]asetpts=PTS-STARTPTS" if use_audio else "[1:a]anull"
        if use_audio and c.cut.speed != 1:
            a += f",atempo={c.cut.speed}"
        if use_audio and c.cut.volume != 1:
            a += f",volume={c.cut.volume}"
        a += ",aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
        if fade > 0:
            a += f",afade=t=in:st=0:d={fade:.3f},afade=t=out:st={L - fade:.3f}:d={fade:.3f}"
        a += f",apad,atrim=0:{L:.3f}"
        args += ["-filter_complex", f"{v}[v];{a}[a]", "-map", "[v]", "-map", "[a]",
                 "-t", f"{L:.3f}", *video_codec_args(s), "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", str(out)]
        self._run(args, L, lo, hi, msg)

    def _clip_beds(self, args: list, n: int, c: PlannedClip, m0: float, m1: float, first: bool, last: bool) -> list[str]:
        """"One track per clip": track c over [m0, m1] of the video. Between two content clips the tracks crossfade
        across the cut (this one fades out over the next clip's start while the next fades in), so the music never
        drops to silence there; the first fades in, the last fades out. A track shorter than its clip starts again
        when Loop is on, crossfaded with itself. Adds the inputs to args (from index n); returns the beds' filters."""
        s = self.settings
        x = max(0.5, float(s["music_fade_out"]))                 # crossfade length
        a = m0 - (0 if first else x / 2)
        b = m1 + (0 if last else x / 2)
        pieces = []                                              # (start in the video, length)
        t = a
        while t < b - 0.05:
            n_len = min(c.src_len, b - t)
            pieces.append((t, n_len))
            if not s.get("music_loop", True) or t + c.src_len >= b:
                break
            t += c.src_len - x                                   # the next round starts under this one's fade out
        out = []
        for i, (t, L) in enumerate(pieces):
            args += ["-ss", f"{c.start:.3f}", "-t", f"{L:.3f}", "-i", c.path]
            fi = min(float(s["music_fade_in"]) if (first and i == 0) else x, L / 3)
            ends_clip = i == len(pieces) - 1
            fo = min(float(s["music_fade_out"]) if (last and ends_clip) else x, L / 3)
            out.append(f"[{n + i}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                       f"volume={float(s['music_volume']) * c.cut.volume},atrim=0:{L:.3f},asetpts=PTS-STARTPTS,"
                       f"afade=t=in:d={fi:.3f},afade=t=out:st={L - fo:.3f}:d={fo:.3f},"
                       f"adelay={int(max(0.0, t) * 1000)}:all=1,apad")
        return out

    def _music_playlist(self, tmp: Path, tracks: list[PlannedClip], name: str,
                        span: float) -> tuple[Path, bool, float]:
        """Cut each track by its music rule, set its volume, repeat it, and chain them into one WAV.
        Tracks with repeat "fill" share the time the other tracks leave in `span`.
        Returns (wav, True if a fill track makes the playlist exactly `span` long, its length in s)."""
        out = tmp / name
        fixed = sum(c.src_len * (c.cut.repeat if isinstance(c.cut.repeat, int) else 1)
                    for c in tracks if c.cut.repeat != "fill")
        fills = [c for c in tracks if c.cut.repeat == "fill"]
        slot = max(0.0, span - fixed) / len(fills) if fills else 0.0
        args: list[str] = []
        parts, labels, expected = "", [], 0.0
        for i, c in enumerate(tracks):
            if c.cut.repeat == "fill":
                length = slot
                if length < 0.05:        # the other tracks already cover the whole span
                    continue
            else:
                length = c.src_len * (c.cut.repeat if isinstance(c.cut.repeat, int) else 1)
            loops = max(0, math.ceil(length / c.src_len - 1e-6) - 1)
            args += ["-ss", f"{c.start:.3f}", "-t", f"{c.src_len:.3f}", "-i", c.path]
            n = len(labels)
            f = (f"[{n}:a]asetpts=PTS-STARTPTS,aresample=48000,"
                 f"aformat=sample_fmts=fltp:channel_layouts=stereo,volume={c.cut.volume}")
            if loops:
                f += f",aloop=loop={loops}:size={int(c.src_len * 48000) + 1},asetpts=N/SR/TB"
            parts += f + f",atrim=0:{length:.3f}[m{n}];"
            labels.append(f"[m{n}]")
            expected += length
        if not labels:
            raise RuntimeError("No music left to play (check the repeat settings).")
        parts += "".join(labels) + f"concat=n={len(labels)}:v=0:a=1[m]"
        length = expected
        expected = expected or None
        self._run([*args, "-filter_complex", parts, "-map", "[m]", "-vn", str(out)],
                  expected, 0.85, 0.89, "Preparing music")
        return out, bool(fills), length


def N_(text: str) -> str:                       # marks a text for studio/i18n (the engine and the CLI say English)
    return text


_MESSAGES = [
    (r"\[(?P<i>\d+)/(?P<n>\d+)\] (?P<section>\w+): (?P<name>.+)", N_("[{i}/{n}] {section}: {name}")),
    (r"Joining clips", N_("Joining clips")),
    (r"Writing output", N_("Writing output")),
    (r"Preparing music", N_("Preparing music")),
    (r"Mixing sound", N_("Mixing sound")),
    (r"Mixing sound and music", N_("Mixing sound and music")),
    (r"No NVIDIA AV1 encoder found: using x264 instead\.?", N_("No NVIDIA AV1 encoder found: using x264 instead")),
    (r"Done: (?P<out>.+)  \((?P<s>[\d.]+)s\)", N_("Done: {out}  ({s}s)")),
    (r"Nothing to render: add at least one video\.", N_("Nothing to render: add at least one video.")),
    (r"No music left to play \(check the repeat settings\)\.", N_("No music left to play (check the repeat settings).")),
    (r"ffmpeg not found\. Install it or run: pip install imageio-ffmpeg",
     N_("ffmpeg not found. Install it or run: pip install imageio-ffmpeg")),
    (r"Cannot read the length of (?P<path>.+)", N_("Cannot read the length of {path}")),
]


def tr_message(text: str, tr) -> str:
    """A progress line or an error of the Renderer through the translator tr (studio.i18n._); the rest (ffmpeg's own
    output, a file name) stays as it is. The section word in "[3/9] content: x.mp4" is a name and stays."""
    text = str(text)
    m = re.fullmatch(r"ffmpeg failed while: (?P<what>[^\n]*)\n\n(?P<tail>.*)", text, re.S)
    if m:
        return tr(N_("ffmpeg failed while: {what}")).format(what=tr_message(m.group("what"), tr)) + "\n\n" + m.group("tail")
    for rx, tpl in _MESSAGES:
        m = re.fullmatch(rx, text)
        if m:
            return tr(tpl).format(**m.groupdict())
    return text


VIDEO_EXT = {".mkv", ".mp4", ".mov", ".avi", ".webm", ".m4v", ".ts", ".flv"}
AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"}


def folder_files(folder: str | Path) -> list[tuple[Path, str | None]]:
    """Files of a recording folder plus those of its Intro*/Outro*/Characters* subfolders,
    as (path, "intro"/"outro"/"characters"/None)."""
    folder = Path(folder)
    out = [(p, None) for p in sorted(folder.iterdir(), key=lambda p: p.name.lower()) if p.is_file()]
    for sub in sorted((d for d in folder.iterdir() if d.is_dir()), key=lambda d: d.name.lower()):
        sec = next((s for s in ("intro", "outro", "characters") if sub.name.lower().startswith(s)), None)
        if sec:
            out += [(p, sec) for p in sorted(sub.iterdir(), key=lambda p: p.name.lower()) if p.is_file()]
    return out


def scan_folder(folder: str | Path) -> Project:
    """Sort a recording folder: intro*/outro* -> Intro/Outro, other images (and videos named card*)
    -> Card (shown between intro and content), other videos -> Content, audio -> Music.
    Videos in an Intro*/Outro* subfolder go to that section; audio there goes to Music (once per file name,
    so the same theme copied into both folders is used once)."""
    proj = Project()
    music_names = set()
    for p, sub in folder_files(folder):
        ext, low = p.suffix.lower(), p.name.lower()
        if p.stem.lower().endswith("_final"):   # our own previous output
            continue
        if ext in AUDIO_EXT:
            if low not in music_names:
                music_names.add(low)
                proj.music.append(str(p))
        elif ext in VIDEO_EXT or ext in IMAGE_EXT:
            if sub == "characters":
                proj.characters.append(str(p))
            elif sub == "intro" and ext in VIDEO_EXT:
                proj.intro.append(str(p))
            elif sub == "outro" and ext in VIDEO_EXT:
                proj.outro.append(str(p))
            elif low.startswith("intro"):
                proj.intro.append(str(p))
            elif low.startswith("outro"):
                proj.outro.append(str(p))
            elif ext in IMAGE_EXT or low.startswith("card"):
                proj.card.append(str(p))
            elif ext in VIDEO_EXT:
                proj.content.append(str(p))
    return proj


def default_rules_path() -> Path:
    return Path(__file__).resolve().parent.parent / "rules.json"


def videos_dir() -> Path:
    """The Windows Videos folder (follows a move to D: or OneDrive), else ~/Videos."""
    try:
        import ctypes
        from ctypes import wintypes
        import uuid
        guid = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("18989B1D-99B5-455B-841C-AB7C74E4DDFC").bytes_le)
        buf = ctypes.c_wchar_p()
        shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                                                 ctypes.POINTER(ctypes.c_wchar_p)]
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(buf)) == 0:
            path = Path(buf.value)
            ole32.CoTaskMemFree(buf)
            return path
    except (AttributeError, OSError, ValueError):
        pass
    return Path.home() / "Videos"


def render_dir() -> Path:
    """Where videos are rendered: Settings › Folders (user_settings.json render_folder), else Windows Videos."""
    try:
        folder = json.loads((Path(__file__).resolve().parent.parent / "user_settings.json")
                            .read_text(encoding="utf-8")).get("render_folder")
        if folder:
            return Path(folder)
    except (OSError, ValueError):
        pass
    return videos_dir()


def output_for(preset: str, fallback: str = "video_maker_output") -> str:
    """Default output: <render folder>/<preset>.mp4 (its .txt description goes next to it)."""
    return str(render_dir() / f"{preset or fallback}.mp4")


def output_default(project: Project) -> str:
    """The project's own output file if one was chosen, else the automatic one (which follows the render
    folder). Older projects saved an automatic one, <Windows Videos>/<preset>.mp4 or (older still)
    <app>/<preset>/Output/<preset>.mp4: those count as automatic."""
    out = project.settings.get("output")
    if out:
        norm = lambda p: os.path.normcase(os.path.normpath(str(p)))
        name = f"{project.preset}.mp4"
        app = Path(__file__).resolve().parent.parent
        if norm(out) not in {norm(Path(videos_dir()) / name), norm(app / project.preset / "Output" / name)}:
            return out
    return output_for(project.preset)


__all__ = ["Project", "Renderer", "RuleSet", "PresetBook", "plan", "probe", "scan_folder", "Cancelled",
           "DEFAULT_SETTINGS", "default_rules_path", "output_default", "output_for", "render_dir", "videos_dir"]
