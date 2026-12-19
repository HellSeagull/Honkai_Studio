"""Cut a character out of its background and enlarge it to 1080p / 2K / 4K.

  1. Mask (alpha):  an AI model (any background), or a colour key (plain background), or the picture's own
                    transparency when it already has some.
  2. Edges:         specks far from the character removed, optional shrink / feather.
  3. Edge colours:  the background colour mixed into soft edges is taken out (blur-fusion foreground
                    estimation; exact unmixing for a plain colour), and the colours are carried past the edge so
                    the upscaler never sees the old background.
  4. Crop + size:   cropped to the character (optional), then fitted inside the chosen frame
                    (1920x1080, 2560x1440, 3840x2160): AI upscale of colours and mask, Lanczos to the exact size.
  5. PNG with transparency.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from studio.i18n import _, N_

from . import upscale as up

APP_DIR = Path(__file__).resolve().parent.parent
os.environ.setdefault("REMBG_HOME", str(APP_DIR / "models"))   # models live next to the app

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

TARGETS = {          # key: (label, size)
    "orig": (N_("Original"), None),
    "1080p": ("1080p", (1920, 1080)),
    "2k": ("2K", (2560, 1440)),
    "4k": ("4K", (3840, 2160)),
}

AI_MODELS = {        # key: (label, rembg model, about)
    # BEN3 won the test on busy game art (2026-12-11): no logo, frame or haze left. It doesn't run on
    # DirectML, so it works on the processor (~6 s a picture).
    # BEN3 sometimes keeps the scenery around the character (a wooden frame, a smear of branches): BiRefNet HRSOD
    # drops it, but thins details (a fan, accessories). "a+b": a's mask, with the large areas b sees as background
    # that reach the picture's edge taken out (drop_scenery). Tested 2026-12-13.
    "ai": (N_("AI"), "ben3+birefnet-hrsod", N_("BEN3, with BiRefNet taking out frames and scenery around")),
    "alt": (N_("AI alt"), "birefnet-hrsod", N_("BiRefNet HRSOD: a second opinion, slower")),
    "fast": (N_("AI fast"), "isnet-anime", N_("ISNet anime: fastest, may leave bits behind")),
}


@dataclass
class Settings:
    mode: str = "ai"           # ai | alt | fast | color
    tolerance: int = 24        # colour key: how far from the background colour still counts as background
    softness: int = 12         # colour key: width of the soft edge
    holes: bool = True         # colour key: also remove the colour where it is enclosed by the character
    shrink: int = 0            # px (at the picture's own size): eats into the edge, removes a halo
    feather: int = 0           # px: softens the edge
    target: str = "4k"         # orig | 1080p | 2k | 4k
    frame: str = "fit"         # fit: the cut-out fits inside the frame | full: a frame-sized PNG, centred
    crop: bool = True          # crop to the character first
    upscaler: str = ""         # model key from upscale.find_models() ("" = the first one)
    out_dir: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        s = cls()
        for k, v in (d or {}).items():
            if hasattr(s, k) and type(v) is type(getattr(s, k)):
                setattr(s, k, v)
        return s


@dataclass
class Result:
    path: str
    size: tuple
    note: str
    seconds: float


# ------------------------------------------------------------------ loading

_loaded: dict = {}
_load_lock = threading.Lock()


def load(path: str) -> tuple[np.ndarray, np.ndarray | None]:
    """RGB uint8 and, when the picture really has transparency, its alpha (float 0..1). The last few are kept."""
    st = os.stat(path)
    k = (path, st.st_size, st.st_mtime_ns)
    with _load_lock:
        hit = _loaded.get(k)
    if hit is not None:
        return hit
    res = _load(path)
    with _load_lock:
        if len(_loaded) >= 3:
            _loaded.pop(next(iter(_loaded)))
        _loaded[k] = res
    return res


def _load(path: str) -> tuple[np.ndarray, np.ndarray | None]:
    im = Image.open(path)
    im = ImageOps.exif_transpose(im)
    has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA")
    arr = np.asarray(im)
    rgb = np.ascontiguousarray(arr[:, :, :3])
    alpha = None
    if has_alpha:
        a = arr[:, :, 3]
        if (a < 250).mean() > 0.002:      # some real transparency
            alpha = a.astype(np.float32) / 255
    return rgb, alpha


# ------------------------------------------------------------------ AI mask

class Masker:
    """Keeps the AI models loaded (GPU through DirectML when available) and the masks already computed."""

    def __init__(self):
        self.sessions: dict = {}
        self.on: dict = {}           # model -> "GPU" | "CPU" (where its session really runs)
        self.cache: dict = {}
        self.lock = threading.Lock()
        self.device = ""
        self.cpu_note = ""
        self.gpu_failed = False      # after one GPU failure the GPU is not tried again in this session

    def session(self, model: str, cpu=False):
        cpu = cpu or self.gpu_failed
        if model in self.sessions and (not cpu or self.on[model] == "CPU"):
            self.device = self.on[model]
            return self.sessions[model]
        import gc
        import onnxruntime as ort
        from rembg import new_session
        prov = [] if cpu else [p for p in ("DmlExecutionProvider", "CUDAExecutionProvider")
                               if p in ort.get_available_providers()]
        # one model in video memory at a time; on the processor two stay loaded ("AI" uses two)
        if prov or "GPU" in self.on.values() or len(self.sessions) >= 2:
            self.sessions.clear()
            self.on.clear()
            gc.collect()
        try:
            sess = new_session(model, providers=prov + ["CPUExecutionProvider"])
        except Exception:
            if not prov:
                raise
            sess = new_session(model, providers=["CPUExecutionProvider"])
        try:                               # (a model DirectML can't run falls back to the processor by itself)
            used = sess.inner_session.get_providers()
        except Exception:
            used = prov
        self.sessions[model] = sess
        self.on[model] = self.device = "GPU" if any(p != "CPUExecutionProvider" for p in used) else "CPU"
        return sess

    def predict(self, model: str, img: Image.Image) -> Image.Image:
        try:
            return self.session(model).predict(img)[0]
        except Exception:
            if self.device == "CPU":
                raise
            # usually "not enough memory" on the GPU (games / other apps hold video memory): use the processor
            self.gpu_failed = True
            self.cpu_note = _("Video memory is full (another app is using it): working on the processor, slower.")
            return self.session(model, cpu=True).predict(img)[0]

    def model_ready(self, model: str) -> bool:
        from rembg.sessions import sessions_class
        for m in model.split("+"):
            sc = next((c for c in sessions_class if c.name() == m), None)
            if not (sc and sc.resolve_existing(f"{m}.onnx")):
                return False
        return True

    def mask(self, key, rgb: np.ndarray, model: str) -> np.ndarray:
        ck = (key, model)
        with self.lock:
            hit = self.cache.get(ck)
            if hit is not None:
                return hit
            m = self.predict(model, Image.fromarray(rgb))
            a = np.asarray(m, dtype=np.float32) / 255
            if len(self.cache) > 24:
                self.cache.pop(next(iter(self.cache)))
            self.cache[ck] = a
            return a


def drop_scenery(alpha: np.ndarray, helper: np.ndarray) -> np.ndarray:
    """alpha without the scenery a second model (helper) sees as background: only large areas that reach the
    picture's edge (a frame, branches, a smear) and where alpha is not already clear. Thin or enclosed
    disagreements (edges, a fan, accessories) keep alpha as it is."""
    H, W = alpha.shape
    r = max(3, int(max(H, W) * 0.006))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    loose = ((alpha > 0.04) & (helper < 0.3)).astype(np.uint8)
    core = cv2.morphologyEx(loose, cv2.MORPH_OPEN, k)        # the thin bits (edges, fine detail) dropped
    n, lab, stats, _ = cv2.connectedComponentsWithStats(core, connectivity=8)
    if n <= 1:
        return alpha
    edge = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    keep = np.zeros(n, bool)
    keep[edge] = True
    keep[0] = False
    keep &= stats[:, cv2.CC_STAT_AREA] > H * W * 0.002
    if not keep.any():
        return alpha
    rm = cv2.dilate(keep[lab].astype(np.uint8), k, iterations=2) & loose     # out to its soft edges
    rm = cv2.GaussianBlur(rm.astype(np.float32), (0, 0), 2)
    return (alpha * (1 - rm) + np.minimum(alpha, helper) * rm).astype(np.float32)


# ------------------------------------------------------------------ colour key

def border_color(rgb: np.ndarray) -> tuple[int, int, int]:
    """The background colour: the most common colour of a thin strip along the four sides."""
    h, w = rgb.shape[:2]
    t = max(2, min(h, w) // 100)
    strip = np.concatenate([rgb[:t].reshape(-1, 3), rgb[-t:].reshape(-1, 3),
                            rgb[:, :t].reshape(-1, 3), rgb[:, -t:].reshape(-1, 3)])
    q = (strip // 16).astype(np.int32)
    code = q[:, 0] * 256 + q[:, 1] * 16 + q[:, 2]
    best = np.bincount(code).argmax()
    return tuple(int(v) for v in np.median(strip[code == best], axis=0))


def _lab(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB).astype(np.float32)


def color_distance(rgb: np.ndarray, key: tuple) -> np.ndarray:
    """Distance to the key colour in Lab, lightness counted half (shading of the backdrop stays background)."""
    lab = _lab(rgb)
    k = _lab(np.array([[key]], dtype=np.uint8))[0, 0]
    d = lab - k
    return np.sqrt((d[..., 0] * 0.5) ** 2 + d[..., 1] ** 2 + d[..., 2] ** 2)


def key_mask(rgb: np.ndarray, key: tuple, s: Settings) -> np.ndarray:
    d = color_distance(rgb, key)
    t = s.tolerance * 1.2
    w = 1.0 + s.softness * 0.8
    alpha = np.clip((d - t) / w, 0, 1).astype(np.float32)
    if not s.holes:
        bg = (d < t + w * 0.5).astype(np.uint8)
        n, lab = cv2.connectedComponents(bg, connectivity=8)
        edge = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
        outside = np.isin(lab, edge[edge > 0])
        inside = (bg > 0) & ~outside
        if inside.any():
            inside = cv2.dilate(inside.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
            alpha[inside & ~outside] = 1.0
    return alpha


# ------------------------------------------------------------------ edges

def clean_specks(alpha: np.ndarray) -> np.ndarray:
    """Drop small blobs far from the character and the faint haze around them."""
    hard = (alpha > 0.5).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(hard, connectivity=8)
    if n <= 1:
        return alpha
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep_min = max(64, int(areas.max() * 0.002))
    keep = np.zeros(n, bool)
    keep[1:] = areas >= keep_min
    kept = keep[lab].astype(np.uint8)
    r = max(3, int(max(alpha.shape) * 0.008))
    near = cv2.dilate(kept, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
    near = cv2.GaussianBlur(near.astype(np.float32), (0, 0), r / 2)
    return alpha * np.clip(near * 1.5, 0, 1)


def refine(alpha: np.ndarray, shrink: int, feather: int) -> np.ndarray:
    if shrink > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * shrink + 1, 2 * shrink + 1))
        alpha = cv2.erode(alpha, k)
    if feather > 0:
        alpha = cv2.GaussianBlur(alpha, (0, 0), feather * 0.7)
    return np.clip(alpha, 0, 1).astype(np.float32)


def _box(x, r):
    y = cv2.blur(np.ascontiguousarray(x, dtype=np.float32), (2 * r + 1, 2 * r + 1), borderType=cv2.BORDER_REFLECT)
    return y.reshape(x.shape)          # OpenCV drops a single channel axis


def foreground(rgb: np.ndarray, alpha: np.ndarray, key: tuple | None = None) -> np.ndarray:
    """The character's own colours at soft edges, without the background mixed in, carried smoothly past the edge
    (blur-fusion foreground estimation, Germer et al. 2021). With a plain background colour (key) it is known."""
    I = rgb.astype(np.float32) / 255
    a = alpha[..., None]
    big = max(alpha.shape)
    r1, r2 = int(np.clip(big * 0.045, 8, 90)), int(np.clip(big * 0.004, 2, 6))
    eps = 1e-5
    if key is not None:
        B = np.broadcast_to(np.array(key, np.float32) / 255, I.shape)
        bb = lambda B_, r: B_
    else:
        B = None
        bb = lambda B_, r: _box(I * (1 - a), r) / (_box(1 - a, r) + eps) if B_ is None \
            else _box(B_ * (1 - a), r) / (_box(1 - a, r) + eps)
    # pass 1 (wide), pass 2 (narrow, using pass 1)
    Fb = _box(I * a, r1) / (_box(a, r1) + eps)
    Bb = bb(B, r1)
    F = np.clip(Fb + a * (I - a * Fb - (1 - a) * Bb), 0, 1)
    Bk = B if key is not None else np.clip(Bb + (1 - a) * (I - a * F - (1 - a) * Bb), 0, 1)
    Fb = _box(F * a, r2) / (_box(a, r2) + eps)
    Bb = bb(Bk, r2) if key is None else Bk
    F = np.clip(Fb + a * (I - a * Fb - (1 - a) * Bb), 0, 1)
    # fully opaque pixels keep their exact colour; nearly opaque ones blend toward it
    w = np.clip((alpha - 0.9) / 0.1, 0, 1)[..., None]
    F = F * (1 - w) + I * w
    F = (F * 255 + 0.5).astype(np.uint8)
    return despill(F, alpha, key) if key is not None else F


def despill(F: np.ndarray, alpha: np.ndarray, key: tuple) -> np.ndarray:
    """Plain backgrounds tint the character's outline (light bounce, JPEG colour blur): along the edge, take the
    background's hue out of the colours (only the part pointing toward the key colour)."""
    k = _lab(np.array([[key]], dtype=np.uint8))[0, 0]
    kc = k[1:] - 128
    n = float(np.hypot(*kc))
    if n < 8:                         # white / grey / black background: no tint to remove
        return F
    r = float(np.clip(max(alpha.shape) * 0.006, 2, 12))
    solid = (alpha >= 0.98).astype(np.uint8)
    dist = cv2.distanceTransform(solid, cv2.DIST_L2, 3)        # inside: distance to the edge
    wgt = np.clip(1.25 - dist / r, 0, 1)
    if not wgt.any():
        return F
    lab = cv2.cvtColor(F, cv2.COLOR_RGB2LAB).astype(np.float32)
    u = kc / n
    c = lab[..., 1:] - 128
    proj = np.maximum((c * u).sum(-1), 0) * wgt
    lab[..., 1:] -= proj[..., None] * u
    return cv2.cvtColor(np.clip(lab, 0, 255).astype(np.uint8), cv2.COLOR_LAB2RGB)


# ------------------------------------------------------------------ the cut-out

@dataclass
class Cut:
    """A picture's cut-out at its own size."""
    rgb: np.ndarray            # foreground colours (carried past the edge)
    alpha: np.ndarray          # 0..1
    how: str                   # what made the mask
    key: tuple | None = None   # colour key used
    original: np.ndarray | None = field(default=None, repr=False)


def cut(path: str, s: Settings, masker: Masker, key_override: tuple | None = None, max_side: int = 0) -> Cut:
    """The mask and clean colours of one picture. max_side > 0 works on a smaller copy (preview)."""
    rgb, src_alpha = load(path)
    st = os.stat(path)
    file_key = (path, st.st_size, st.st_mtime_ns)
    key = None
    if src_alpha is not None:
        alpha_full, how = src_alpha, _("its own transparency")
    elif s.mode == "color":
        alpha_full, how = None, _("colour key")
    else:
        label, model, _about = AI_MODELS.get(s.mode, AI_MODELS["ai"])
        main, *helpers = model.split("+")
        alpha_full = masker.mask(file_key, rgb, main)
        for hm in helpers:
            alpha_full = drop_scenery(alpha_full, masker.mask(file_key, rgb, hm))
        alpha_full = clean_specks(alpha_full)
        how = f"{_(label)} ({model.replace('+', ' + ')})"
    if max_side and max(rgb.shape[:2]) > max_side:
        f = max_side / max(rgb.shape[:2])
        size = (max(1, round(rgb.shape[1] * f)), max(1, round(rgb.shape[0] * f)))
        rgb = cv2.resize(rgb, size, interpolation=cv2.INTER_AREA)
        if alpha_full is not None:
            alpha_full = cv2.resize(alpha_full, size, interpolation=cv2.INTER_AREA)
        scale = f
    else:
        scale = 1.0
    if alpha_full is None:
        key = tuple(key_override) if key_override else border_color(rgb)
        alpha_full = key_mask(rgb, key, s)
        how = _("colour key #{color}").format(color=f"{key[0]:02x}{key[1]:02x}{key[2]:02x}")
    alpha = refine(alpha_full, round(s.shrink * scale), round(s.feather * scale)) if (s.shrink or s.feather) \
        else alpha_full.astype(np.float32)
    fg = foreground(rgb, alpha, key)
    return Cut(fg, alpha, how, key, rgb)


def crop_box(alpha: np.ndarray, pad_frac=0.02) -> tuple[int, int, int, int]:
    ys, xs = np.nonzero(alpha > 0.03)
    h, w = alpha.shape
    if not len(xs):
        return 0, 0, w, h
    pad = max(4, int(max(h, w) * pad_frac))
    return (max(0, xs.min() - pad), max(0, ys.min() - pad), min(w, xs.max() + 1 + pad), min(h, ys.max() + 1 + pad))


def out_size(cw: int, ch: int, s: Settings) -> tuple[tuple[int, int], tuple[int, int] | None]:
    """(cut-out size, frame size or None)."""
    frame = TARGETS.get(s.target, TARGETS["4k"])[1]
    if frame is None:
        return (cw, ch), None
    f = min(frame[0] / cw, frame[1] / ch)
    size = (max(1, round(cw * f)), max(1, round(ch * f)))
    return size, frame if s.frame == "full" else None


def output_path(path: str, s: Settings) -> Path:
    out = Path(s.out_dir) if s.out_dir else APP_DIR / "output"
    out.mkdir(parents=True, exist_ok=True)
    return out / f"{Path(path).stem}_cutout_{TARGETS.get(s.target, TARGETS['4k'])[0]}.png"


def process(path: str, s: Settings, masker: Masker, models: list, key_override=None,
            say=lambda m: None, cancel=None) -> Result:
    t0 = time.time()
    say(_("Cutting out…"))
    c = cut(path, s, masker, key_override)
    x0, y0, x1, y1 = crop_box(c.alpha) if s.crop else (0, 0, c.alpha.shape[1], c.alpha.shape[0])
    rgb = c.rgb[y0:y1, x0:x1]
    a8 = (c.alpha[y0:y1, x0:x1] * 255 + 0.5).astype(np.uint8)
    size, frame = out_size(x1 - x0, y1 - y0, s)
    if cancel and cancel():
        raise InterruptedError
    model = next((m for m in models if m.key == s.upscaler), models[0] if models else None)
    note = "no resize"
    if size != (x1 - x0, y1 - y0):
        if size[0] > x1 - x0:
            try:
                (big, abig), note = up.upscale([Image.fromarray(rgb), Image.fromarray(a8).convert("RGB")], size,
                                               model, cancel, say)
            except InterruptedError:
                raise
            except Exception as e:     # GPU program missing / failed: still give a result
                say(_("AI upscale failed, using Lanczos ({error})").format(error=e))
                (big, abig), note = up.upscale([Image.fromarray(rgb), Image.fromarray(a8).convert("RGB")], size,
                                               None), "Lanczos (AI failed)"
            alpha_img = abig.getchannel("R")
        else:
            big = Image.fromarray(rgb).resize(size, Image.LANCZOS)
            alpha_img = Image.fromarray(a8).resize(size, Image.LANCZOS)
            note = "Lanczos (smaller)"
        rgb_img = big
    else:
        rgb_img, alpha_img = Image.fromarray(rgb), Image.fromarray(a8)
    if cancel and cancel():
        raise InterruptedError
    say(_("Saving…"))
    a = np.asarray(alpha_img).copy()
    a[a < 3] = 0                                   # upscaler noise in the empty area
    rgba = Image.fromarray(np.dstack([np.asarray(rgb_img.convert("RGB")), a]), "RGBA")
    if frame:
        canvas = Image.new("RGBA", frame, (0, 0, 0, 0))
        canvas.paste(rgba, ((frame[0] - size[0]) // 2, (frame[1] - size[1]) // 2))
        rgba = canvas
    out = output_path(path, s)
    rgba.save(out, compress_level=4)
    return Result(str(out), rgba.size, f"{c.how} · {note}", time.time() - t0)
