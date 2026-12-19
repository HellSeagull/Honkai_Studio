"""AI upscaling with the Real-ESRGAN / Upscayl command-line programs already on this PC (ncnn + Vulkan: runs on the GPU).

Looked for, in this order:
  BG_Remover\\tools\\realesrgan\\           (put your own copy here: realesrgan-ncnn-vulkan.exe + models\\)
  C:\\Program Files\\Upscayl\\resources\\        (upscayl-bin.exe + models\\: digital-art, ultrasharp, remacri…)
  Template_Generator\\tools\\realesrgan\\ (realesrgan-ncnn-vulkan.exe: x4plus-anime, x4plus…)
Without any of them, pictures are enlarged with Lanczos (no AI).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from studio.i18n import _, N_

APP_DIR = Path(__file__).resolve().parent.parent
LANCZOS_KEY = "lanczos"

# (folder, exe name)
ENGINES = [
    (APP_DIR / "tools" / "realesrgan", "realesrgan-ncnn-vulkan.exe"),
    (Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Upscayl" / "resources", "bin/upscayl-bin.exe"),
    (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Upscayl" / "resources", "bin/upscayl-bin.exe"),
    (APP_DIR.parent / "Template_Generator" / "tools" / "realesrgan", "realesrgan-ncnn-vulkan.exe"),
]

# model file name -> label shown in the window (others are shown by their file name). First found = default.
LABELS = {
    "realesrgan-x4plus-anime": N_("Anime art (Real-ESRGAN)"),
    "digital-art-4x": N_("Anime art (Real-ESRGAN)"),
    "ultrasharp-4x": "UltraSharp",
    "remacri-4x": N_("Remacri (soft, natural)"),
    "high-fidelity-4x": N_("High fidelity"),
    "ultramix-balanced-4x": N_("UltraMix balanced"),
    "upscayl-standard-4x": N_("Upscayl standard"),
    "realesrgan-x4plus": N_("Photo (Real-ESRGAN)"),
    "upscayl-lite-4x": N_("Upscayl lite (fast)"),
}
SKIP = ("realesr-animevideov3",)   # video models: weaker on still pictures


@dataclass
class Model:
    key: str          # unique: the model name
    label: str
    exe: str = ""
    models_dir: str = ""
    scale: int = 4


def find_models() -> list[Model]:
    found: dict[str, Model] = {}
    for folder, exe in ENGINES:
        exe_path = folder / exe
        mdir = folder / "models"
        if not exe_path.exists() or not mdir.is_dir():
            continue
        for param in sorted(mdir.glob("*.param")):
            name = param.stem
            if name in found or name.startswith(SKIP) or not param.with_suffix(".bin").exists():
                continue
            label = LABELS.get(name, name)
            if any(m.label == label for m in found.values()):     # same network under two names
                continue
            scale = 2 if name.endswith(("x2", "-2x")) else 3 if name.endswith(("x3", "-3x")) else 4
            found[name] = Model(name, label, str(exe_path), str(mdir), scale)
    order = list(LABELS)
    out = sorted(found.values(), key=lambda m: order.index(m.key) if m.key in order else 99)
    return out + [Model(LANCZOS_KEY, N_("Lanczos (no AI)"))]


def _run(model: Model, files: list[Path], out_dir: Path, cancel=None):
    """Upscale every file in one call (the model is loaded once)."""
    in_dir = files[0].parent
    cmd = [model.exe, "-i", str(in_dir), "-o", str(out_dir), "-n", model.key, "-m", model.models_dir,
           "-s", str(model.scale), "-f", "png"]
    if "upscayl" in Path(model.exe).name.lower():
        cmd += ["-z", str(model.scale)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags,
                            cwd=str(Path(model.exe).parent))
    while True:
        try:
            out, _err = proc.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel():
                proc.kill()
                proc.communicate()
                raise InterruptedError
    missing = [f for f in files if not (out_dir / f.name).exists()]
    if proc.returncode != 0 or missing:
        tail = out.decode("utf-8", "replace").strip().splitlines()[-3:] if out else []
        raise RuntimeError(f"{Path(model.exe).name} failed ({proc.returncode}): " + " | ".join(tail))


def upscale(images: list[Image.Image], size: tuple[int, int], model: Model | None, cancel=None,
            say=lambda m: None) -> tuple[list[Image.Image], str]:
    """Enlarge every picture to `size` (all the same size). AI 4x (twice if more than 4x is needed), then
    Lanczos to the exact size. Returns the pictures and a note of what was used."""
    w0, h0 = images[0].size
    factor = max(size[0] / w0, size[1] / h0)
    if model is None or model.key == LANCZOS_KEY or factor <= 1.05 or not model.exe:
        return [im.resize(size, Image.LANCZOS) for im in images], "Lanczos"
    passes = 1 if factor <= model.scale * 1.6 else 2
    cur = images
    if 1 < factor / model.scale <= 1.6:    # a bit more than 4x: Lanczos the small rest first, then one AI pass
        pre = (max(1, round(size[0] / model.scale)), max(1, round(size[1] / model.scale)))
        cur = [im.resize(pre, Image.LANCZOS) for im in images]
    tmp = Path(tempfile.mkdtemp(prefix="bgr_up_"))
    try:
        for i in range(passes):
            src, dst = tmp / f"in{i}", tmp / f"out{i}"
            src.mkdir()
            dst.mkdir()
            files = []
            for j, im in enumerate(cur):
                f = src / f"{j}.png"
                im.convert("RGB").save(f, compress_level=1)
                files.append(f)
            say(_("AI upscale {scale}x (pass {i}/{n})…").format(scale=model.scale, i=i + 1, n=passes) if passes > 1
                else _("AI upscale {scale}x…").format(scale=model.scale))
            _run(model, files, dst, cancel)
            cur = [Image.open(dst / f.name).convert("RGB") for f in files]
            for im in cur:
                im.load()
        note = f"{model.label} {model.scale ** passes}x"
        return [im.resize(size, Image.LANCZOS) for im in cur], note
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
