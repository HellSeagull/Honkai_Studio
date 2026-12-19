"""The song: beats, bars, how loud each moment is, and the spectrum the visualizer draws.

Decoded with ffmpeg (any format it reads), analysed with librosa. The result is cached by file + date + size.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from studio.i18n import _

from . import CACHE

SR = 22050
HOP = 512
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def ffmpeg() -> str:
    from videomaker.engine import FFMPEG
    return FFMPEG


def file_key(path: str | Path, extra: str = "") -> str:
    p = Path(path)
    try:
        st = p.stat()
        stamp = f"{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        stamp = "0"
    return hashlib.sha1(f"{os.path.normcase(str(p))}|{stamp}|{extra}".encode("utf-8")).hexdigest()[:20]


def decode(path: str | Path, sr: int = SR) -> np.ndarray:
    """The song as mono float32 samples at sr."""
    r = subprocess.run([ffmpeg(), "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True, creationflags=NO_WINDOW)
    if r.returncode != 0 or not r.stdout:
        raise RuntimeError(f"Can't read {Path(path).name}: {r.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


@dataclass
class Song:
    path: str
    duration: float
    tempo: float
    beats: list[float]                       # seconds
    downbeats: list[float]                   # the first beat of each bar (every 4th beat)
    energy: list[float]                      # loudness 0..1, one value per STEP seconds (smoothed)
    vocals: list[float] = field(default_factory=list)   # (unused: kept so older caches still load)
    STEP = 0.1

    def energy_at(self, t: float) -> float:
        if not self.energy:
            return 0.5
        i = int(t / self.STEP)
        return float(self.energy[max(0, min(len(self.energy) - 1, i))])

    def mean_energy(self, t0: float, t1: float) -> float:
        if not self.energy:
            return 0.5
        a, b = int(t0 / self.STEP), max(int(t0 / self.STEP) + 1, int(t1 / self.STEP))
        seg = self.energy[max(0, a):min(len(self.energy), b)]
        return float(np.mean(seg)) if seg else self.energy_at(t0)


def _smooth(x: np.ndarray, n: int) -> np.ndarray:
    if n <= 1 or len(x) < n:
        return x
    k = np.hanning(n)
    k /= k.sum()
    return np.convolve(x, k, mode="same")


def _norm(x: np.ndarray, lo_q=5, hi_q=97) -> np.ndarray:
    lo, hi = np.percentile(x, lo_q), np.percentile(x, hi_q)
    return np.clip((x - lo) / max(1e-9, hi - lo), 0, 1)


def analyze(path: str | Path, progress=None) -> Song:
    """Beats, bars, loudness and singing of the song (cached)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / f"song_{file_key(path, 'v2')}.json"
    if cache.exists():
        try:
            d = json.loads(cache.read_text(encoding="utf-8"))
            d["path"] = str(path)                      # as asked now (the cache may hold another spelling)
            return Song(**d)
        except (OSError, ValueError, TypeError):
            pass
    import librosa
    if progress:
        progress(_("Reading the song…"))
    y = decode(path)
    duration = len(y) / SR
    if progress:
        progress(_("Finding the beats…"))
    onset = librosa.onset.onset_strength(y=y, sr=SR, hop_length=HOP)
    tempo, frames = librosa.beat.beat_track(onset_envelope=onset, sr=SR, hop_length=HOP, trim=False)
    tempo = float(np.atleast_1d(tempo)[0])
    beats = librosa.frames_to_time(frames, sr=SR, hop_length=HOP)
    # bars: the phase (0-3) whose beats hit hardest
    if len(frames) >= 8:
        strength = onset[np.clip(frames, 0, len(onset) - 1)]
        phase = int(np.argmax([strength[p::4].mean() for p in range(4)]))
        downbeats = beats[phase::4]
    else:
        downbeats = beats
    if progress:
        progress(_("Measuring loudness…"))
    step = int(SR * Song.STEP)
    n = len(y) // step
    frames_y = y[:n * step].reshape(n, step)
    rms = np.sqrt((frames_y ** 2).mean(axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-9)
    energy = _norm(_smooth(db, 15))                       # ~1.5 s window: sections, not single hits
    song = Song(str(path), round(duration, 3), round(tempo, 2), [round(float(b), 4) for b in beats],
                [round(float(b), 4) for b in downbeats], [round(float(v), 3) for v in energy])
    try:
        cache.write_text(json.dumps(asdict(song)), encoding="utf-8")
    except OSError:
        pass
    return song


def spectrum(path: str | Path, fps: float, bands: int, duration: float | None = None) -> np.ndarray:
    """(frames, bands) 0..1: the loudness of `bands` log-spaced bands (40 Hz - 12 kHz) at each video frame,
    with a quick rise and a slower fall, like a meter. Cached."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cache = CACHE / f"spec_{file_key(path, f'v1|{fps}|{bands}')}.npy"
    if cache.exists():
        try:
            return np.load(cache)
        except (OSError, ValueError):
            pass
    import librosa
    sr = 44100
    y = decode(path, sr)
    hop = sr / fps
    n_frames = int(len(y) / hop) + 1
    n_fft = 4096
    pad = np.pad(y, (n_fft // 2, n_fft // 2))
    win = np.hanning(n_fft).astype(np.float32)
    freqs = np.fft.rfftfreq(n_fft, 1 / sr)
    edges = np.geomspace(40, 12000, bands + 1)
    idx = [np.where((freqs >= edges[i]) & (freqs < max(edges[i + 1], edges[i] + sr / n_fft)))[0] for i in range(bands)]
    idx = [ix if len(ix) else np.array([int(np.argmin(abs(freqs - edges[i])))]) for i, ix in enumerate(idx)]
    M = np.zeros((len(freqs), bands), np.float32)       # bins -> band averages
    for i, ix in enumerate(idx):
        M[ix, i] = 1.0 / len(ix)
    pad = np.pad(pad, (0, n_fft))
    out = np.zeros((n_frames, bands), np.float32)
    for c0 in range(0, n_frames, 512):
        fs = np.arange(c0, min(n_frames, c0 + 512))
        segs = np.stack([pad[int(f * hop):int(f * hop) + n_fft] for f in fs])
        out[fs] = np.abs(np.fft.rfft(segs * win, axis=1)).astype(np.float32) @ M
    db = librosa.amplitude_to_db(out + 1e-9, ref=np.max)
    level = np.clip((db + 60) / 60, 0, 1)                 # -60 dB .. 0 dB
    level *= np.linspace(0.85, 1.25, bands)               # highs are quieter: lift them a little
    level = np.clip(level, 0, 1)
    sm = np.empty_like(level)                             # quick rise, slow fall
    cur = np.zeros(bands, np.float32)
    for f in range(n_frames):
        cur = np.where(level[f] > cur, level[f], cur * 0.86 + level[f] * 0.14)
        sm[f] = cur
    try:
        np.save(cache, sm)
    except OSError:
        pass
    return sm
