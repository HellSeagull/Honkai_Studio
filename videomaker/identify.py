"""What is this recording? Reads a few frames with the Windows OCR (built into Windows 10/11, no download).

  fight  : the boss name above its life bar, the final score from the results screen at the end
           ("Memorial Arena / Max Combo / Time / Score 39986"), or else the HUD's "Score" counter.
  team   : the ~20 s character screen shown before each Memorial Arena fight ("Character Skills",
           "Character Stigmata"); the names read at the top left are matched with the card's
           "Team N: a, b, c" lines, which says which team it is.

The card is the Template Generator's .txt (next to its .png): its fight lines ("WoP ► Alien Guard:
Supplement ► 47904") give the bosses, and the team lines give the teams. Without a card, the boss is
matched with the Template Generator's boss list (descriptions.json).

Results are cached in study/cache/identify.json (by file, size and date).
"""
from __future__ import annotations

import asyncio
import difflib
import json
import re
import subprocess
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from .engine import FFMPEG, NO_WINDOW, probe
from studio.i18n import N_

W, H = 1280, 720                      # frames are read at this size
BOSS_BOX = (0.27, 0.0, 0.70, 0.06)    # boss name above the life bar (fractions of the frame)
SCORE_BOX = (0.0, 0.11, 0.25, 0.21)   # "Score 5400" (+ SUPERSTRING's "Bonus Pts 782") at the top left
NAME_BOX = (0.05, 0.11, 0.45, 0.24)   # character name on the team screen
RESULT_PANEL = (0.58, 0.33, 0.99, 0.66)   # results screen: Max Combo / Time / Score and their values
SCORE_ROW_Y = 443 / 720                   # the Score row of that panel
HSR_BOSS_BOX = (0.30, 0.0, 0.70, 0.058)   # Star Rail: boss / Knight name above its bar (1 or 2 lines)
POINTS_BOX = (0.84, 0.23, 1.0, 0.33)      # Star Rail: "Points 104080" (Pure Fiction, Apocalyptic Shadow)
CYCLES_BOX = (0.915, 0.30, 0.97, 0.385)   # Star Rail: the big number under "Cycles Used:" (Anomaly)
HSR_WORDS = ("your turn", "enemy's turn", "enemys turn", "total damage", "cycles used", "game progress",
             "grit value", "uid:")
SS_WORDS = ("bonus pts", "exalted", "nirvana")
TEAM_WORDS = ("character skills", "character stigmata", "appreciation mode")
RESULT_WORDS = ("max combo", "finalize", "restart challenge")
MODES = {   # results-screen title -> preset
    "memorial arena": "MEMORIAL",
    "superstring": "SUPERSTRING",
    "abyss": "SUPERSTRING",
}
# The value on the card has a fixed size (the user's rule): Memorial Arena = 5 digits, SUPERSTRING's Bonus
# Pts = 3 digits. Readings of another size are misreads (a dropped digit, Max Combo, the results' Score).
CARD_DIGITS = {"MEMORIAL": 5, "SUPERSTRING": 3}
CACHE = Path(__file__).resolve().parent.parent / "study" / "cache" / "identify.json"
VERSION = 16                          # 15: Memory of Chaos named; 16: score voted per frame, boss pass, HSR titles
CYCLE_DIR = Path(__file__).resolve().parent.parent / "study" / "cycles"   # <digit>.npy: badge templates


@dataclass
class Identity:
    path: str
    kind: str = "unknown"          # fight / team / unknown
    duration: float = 0.0
    mode: str = ""                 # results-screen title, e.g. "Memorial Arena"
    preset: str = ""               # guessed from the mode
    boss: str = ""                 # as written in the card (or the boss list)
    boss_read: str = ""            # what the OCR read
    score: int | None = None
    score_from: str = ""           # results / hud / bonus (SUPERSTRING: the card's value is Bonus Pts)
    total: int | None = None       # SUPERSTRING: the results screen's Score (the card uses Bonus Pts)
    finished: bool = False         # the results screen was seen: a run that reached the end
    game: str = ""                 # HI3 / HSR
    cycles: int | None = None      # Star Rail Anomaly: cycles used
    team: int | None = None        # Team N of the card (team clips, and the fight of that team)
    chars: list[str] = field(default_factory=list)   # names read on a team screen
    card: str = ""                 # the card .txt used
    notes: list[str] = field(default_factory=list)
    aspect: str = ""               # "21:9"…: the take isn't 16:9 (frames are read stretched to 16:9: little is found)

    def summary(self) -> str:
        if self.kind == "team":
            t = f"Team {self.team}" if self.team else "Team ?"
            return f"{t}  ({', '.join(self.chars) or 'no name read'})"
        if self.kind == "fight":
            s = f"{self.score:,}".replace(",", " ") if self.score is not None else "?"
            if self.cycles is not None:
                s = f"{self.cycles} cycle{'s' if self.cycles != 1 else ''}"
            t = f"  · Team {self.team}" if self.team else ""
            return f"{self.boss or self.boss_read or 'boss ?'}  ► {s}{t}"
        return "not recognised"


# ---------------------------------------------------------------- frames + OCR

def _grab_raw(video: str, t: float, vf: str) -> Image.Image | None:
    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", f"{max(t, 0):.2f}", "-i", video,
                        "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, creationflags=NO_WINDOW)
    if len(r.stdout) != W * H * 3:
        return None
    return Image.fromarray(np.frombuffer(r.stdout, np.uint8).reshape(H, W, 3))


_boxes: dict[str, tuple | None] = {}


def picture_box(video: str) -> tuple | None:
    """A windowed recording (the game smaller than the capture, in a black border): the game picture's
    box as fractions of the frame (x0, y0, x1, y1), else None. Every HUD box is a fraction of the game
    picture, so frames are cropped to it before they are read. Found once per video, from a few frames
    (one dark frame alone could look like a border)."""
    if video in _boxes:
        return _boxes[video]
    try:
        dur = probe(video).duration or 0
    except Exception:
        dur = 0
    lit = None
    for f in (0.2, 0.4, 0.6, 0.8):
        img = _grab_raw(video, dur * f, f"scale={W}:{H}") if dur else None
        if img is not None:
            m = np.asarray(img).max(axis=2) > 24
            lit = m if lit is None else lit | m
    box = None
    if lit is not None and lit.any():
        cols, rows = np.where(lit.any(axis=0))[0], np.where(lit.any(axis=1))[0]
        x0, x1, y0, y1 = cols[0], cols[-1] + 1, rows[0], rows[-1] + 1
        # a real border: at least 2 % on a side, the same on both sides (centred), the picture still 16:9
        bx, by = x0 / W, y0 / H
        if (bx > 0.02 or by > 0.02) and abs(x0 - (W - x1)) <= 8 and abs(y0 - (H - y1)) <= 8 \
                and abs((x1 - x0) / max(y1 - y0, 1) - 16 / 9) < 0.08:
            box = (x0 / W, y0 / H, x1 / W, y1 / H)
    _boxes[video] = box
    return box


_sizes: dict[str, tuple[int, int] | None] = {}
RATIOS = {"16:9": 16 / 9, "21:9": 64 / 27, "32:9": 32 / 9, "16:10": 16 / 10, "4:3": 4 / 3, "3:2": 3 / 2,
          "5:4": 5 / 4, "1:1": 1.0, "9:16": 9 / 16}


def frame_size(video: str) -> tuple[int, int] | None:
    """The video's frame size (width, height) as ffmpeg reports it, else None."""
    if video in _sizes:
        return _sizes[video]
    size = None
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-i", video], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=NO_WINDOW)
        m = re.search(r"Stream #.*Video:.*?\b(\d{2,5})x(\d{2,5})\b", r.stderr)
        if m:
            size = (int(m[1]), int(m[2]))
    except OSError:
        pass
    _sizes[video] = size
    return size


def aspect_problem(video: str) -> str:
    """"" for a 16:9 take (or a windowed 16:9 game in a black border, see picture_box()), else its shape: "21:9",
    "4:3"… (or "2560×1000" when it has no usual name). Only 16:9 takes are read well: the HUD boxes are fractions of
    a 16:9 picture, and other shapes are stretched to it."""
    size = frame_size(video)
    if not size or not size[1]:
        return ""
    r = size[0] / size[1]
    if abs(r - 16 / 9) < 0.04 or picture_box(video):
        return ""
    name, best = min(RATIOS.items(), key=lambda kv: abs(kv[1] - r))
    return name if abs(best - r) < 0.04 and name != "16:9" else f"{size[0]}×{size[1]}"


def grab(video: str, t: float) -> Image.Image | None:
    """One frame at W x H: the game picture only (a windowed recording's black border cut off)."""
    vf = f"scale={W}:{H}"
    if (b := picture_box(video)):
        vf = (f"crop=iw*{b[2] - b[0]:.4f}:ih*{b[3] - b[1]:.4f}:iw*{b[0]:.4f}:ih*{b[1]:.4f},"
              f"scale={W}:{H}")
    return _grab_raw(video, t, vf)


@dataclass
class Word:
    text: str
    x: float
    y: float
    w: float
    h: float


OCR_LANGUAGE = "en-US"     # the words matched below (HUD, results screen, boss names) are the game's English text
# what ocr_problem() says: English, marked for the translations (N_); the window shows them with _()
OCR_NO_ENGLISH = N_("Windows OCR has no English: recordings are read badly or not at all. Add English (United States) "
                    "in Windows Settings › Time & language › Language & region (the game's text language must be "
                    "English).")
OCR_NO_LIBRARIES = N_("The Windows OCR libraries are missing: start Honkai Studio with Honkai Studio.bat (it installs "
                      "them).")
_ocr_problem: str | None = None


def ocr_problem() -> str:
    """"" when the English Windows OCR is installed, else what to do about it (checked once, cheap; English: show it
    with _())."""
    global _ocr_problem
    if _ocr_problem is None:
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine
            _ocr_problem = "" if OcrEngine.is_language_supported(Language(OCR_LANGUAGE)) else OCR_NO_ENGLISH
        except Exception:
            _ocr_problem = OCR_NO_LIBRARIES
    return _ocr_problem


class Ocr:
    """Windows.Media.Ocr, English. One engine, one event loop for the whole run."""

    def __init__(self):
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine
        self.engine = OcrEngine.try_create_from_language(Language(OCR_LANGUAGE)) or \
            OcrEngine.try_create_from_user_profile_languages()
        if self.engine is None:
            raise RuntimeError(OCR_NO_ENGLISH)
        self.loop = asyncio.new_event_loop()

    def lines(self, img: Image.Image, box=None, scale=1.0) -> list[list[Word]]:
        """OCR lines as lists of words, with coordinates in the full 1280x720 frame."""
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter
        ox = oy = 0
        if box:
            ox, oy = int(box[0] * W), int(box[1] * H)
            img = img.crop((ox, oy, int(box[2] * W), int(box[3] * H)))
        if scale != 1:
            img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
        img = img.convert("RGBA")
        dw = DataWriter()
        dw.write_bytes(img.tobytes())
        bmp = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.RGBA8,
                                                     img.width, img.height, BitmapAlphaMode.PREMULTIPLIED)
        res = self.loop.run_until_complete(self.engine.recognize_async(bmp))
        out = []
        for ln in res.lines:
            ws = []
            for w in ln.words:
                b = w.bounding_rect
                ws.append(Word(w.text, ox + b.x / scale, oy + b.y / scale, b.width / scale, b.height / scale))
            if ws:
                out.append(ws)
        return out

    def text(self, img, box=None, scale=1.0) -> str:
        return "\n".join(" ".join(w.text for w in ln) for ln in self.lines(img, box, scale))


_ocr: Ocr | None = None


def ocr() -> Ocr:
    global _ocr
    if _ocr is None:
        _ocr = Ocr()
    return _ocr


# ---------------------------------------------------------------- text helpers

def norm(s: str) -> str:
    """Lower case, letters/digits only, and the usual OCR mix-ups folded (l/I/1, 0/O)."""
    s = re.sub(r"[^0-9a-z]+", " ", s.lower()).strip()
    return s.translate(str.maketrans("l1|", "iii"))


def clean_name(s: str) -> str:
    """A name as read, without the symbols OCR picks up around it: the boss's red phase dots ("Herrscher of
    Ice •"), bar edges. Quotes and brackets that belong to a name stay ('Asat Pramad: "Decay"')."""
    s = re.sub(r'^[^\w"(\[]+', "", s.strip())
    return re.sub(r'[^\w")\]!?]+$', "", s).strip()


def digits(s: str) -> int | None:
    s = s.replace("O", "0").replace("o", "0").replace("l", "1").replace("I", "1")
    m = re.sub(r"[^0-9]", "", s)
    return int(m) if m else None


def similar(a: str, b: str) -> float:
    """0..1. Whole-text fuzzy ratio, raised when one is inside the other ("Meteoroid: Epernay" / "Epernay")
    or when every word of the shorter one is found, roughly, among the other's words (OCR drops letters:
    "anacademic" / "Banacademic"). Names under 4 letters only count when equal."""
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if min(len(a), len(b)) < 4:
        return 0.0 if (a in b.split() or b in a.split()) is False else 0.7
    if b in a or a in b:
        return 0.95
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    words = long_.split()
    if all(any(difflib.SequenceMatcher(None, x, y).ratio() >= 0.8 for y in words) for x in short.split()):
        return 0.9
    return difflib.SequenceMatcher(None, a, b).ratio()


# ---------------------------------------------------------------- card

@dataclass
class Card:
    path: str
    teams: dict[int, list[str]]       # 1 -> ["Seele", "Elysia", "Bronya"]
    fights: list[tuple[str, int | None]]   # [("Alien Guard: Supplement", 47904), ...] in team order
    title: str = ""


FIGHT_RE = re.compile(r"►\s*(.+?)\s*►\s*([\d\s.,]+)\s*$")
TEAM_RE = re.compile(r"Team\s*(\d+)\s*:\s*(.+)$", re.I)


def read_card(path: str | Path) -> Card:
    teams, fights = {}, []
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    for ln in lines:
        if m := TEAM_RE.search(ln):
            teams[int(m[1])] = [c.strip() for c in m[2].split(",") if c.strip()]
        elif m := FIGHT_RE.search(ln):
            fights.append((m[1].strip(), digits(m[2])))
    return Card(str(path), teams, fights, lines[0].strip() if lines else "")


CARD_GAMES = {"HSR": ("star rail",), "HI3": ("honkai impact",)}       # words of a card's title line
CARD_MODES = {"SUPERSTRING": ("superstring", "abyss"), "MEMORIAL": ("memorial",), "STARWARD": ("starward",),
              "ANOMALY": ("anomaly",)}


def card_fits(c: Card, game: str = "", preset: str = "") -> bool:
    """False when the card's title names another game or another mode than the recording's (a 3-digit
    SUPERSTRING score must not land on a Star Rail card whose name holds the same number)."""
    t = c.title.lower()
    for table, want in ((CARD_GAMES, game), (CARD_MODES, preset)):
        named = [k for k, words in table.items() if any(w in t for w in words)]
        if want and named and want not in named:
            return False
    return True


def find_card(folder: str | Path, score: int | None, game: str = "", preset: str = "") -> Card | None:
    """The card .txt whose fight lines hold this score (newest first), of the recording's game and mode."""
    folder = Path(folder)
    if not folder.is_dir() or score is None:
        return None
    for p in sorted(folder.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True):
        c = read_card(p)
        if not card_fits(c, game, preset):
            continue
        # the score as a whole number in the name ("…_721"): 998 must not match "…_39986"; a misread
        # 1- or 2-digit score must not match a card's own number ("…_Starward_1")
        if any(s == score for _, s in c.fights) or \
                (score >= 100 and re.search(rf"(?<!\d){score}(?!\d)", p.stem)):
            return c
    return None


def boss_list(descriptions_json: str | Path | None, game: str = "") -> list[str]:
    """The Template Generator's boss keys (of one game when given), "_" read as a space."""
    try:
        d = json.loads(Path(descriptions_json).read_text(encoding="utf-8"))
        games = (game,) if game else ("HI3", "HSR")
        return [k.replace("_", " ") for g in games for k in d.get(g, {}).get("Bosses", {})]
    except Exception:
        return []


GAMES_DIR = Path(__file__).resolve().parent.parent / "Template_Generator" / "games"
_titles: dict[str, dict[str, dict]] = {}


def boss_titles(game: str) -> dict[str, dict]:
    """The bosses' on-screen titles of a game -> their Library entry: games/<GAME>/library.json, each boss's
    "titles" (as the game writes them above the life bar, e.g. "The Giver, Master of Legions, Lance of Fury"
    for Nikador), its other names ("aliases", Library > the entry > Other names) and its own name. Read once per run."""
    if game not in _titles:
        out: dict[str, dict] = {}
        try:
            lib = json.loads((GAMES_DIR / game / "library.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            lib = {}
        for it in lib.get("items", []):
            if it.get("kind") == "boss":
                for t in [*it.get("titles", []), *it.get("aliases", []), it.get("name", "")]:
                    if t:
                        out.setdefault(t, it)
        _titles[game] = out
    return _titles[game]


def match_title(read: str, game: str) -> str:
    """A boss title as read (OCR: dropped letters, '.' for ',', one of its two lines lost) -> the known title it
    is, else "". Word by word: nearly every word read (3+ letters) must be one of the title's, and the words
    found must be at least 2 or most of the title (one stray word that happens to look like a name is not)."""
    words = [w for w in norm(read).split() if len(w) >= 3]
    if not words:
        return ""
    best, key = "", (0.0, 0.0)
    for t in boss_titles(game):
        tw = [w for w in norm(t).split() if len(w) >= 3] or norm(t).split()
        if not tw:
            continue
        near = lambda a, b: difflib.SequenceMatcher(None, a, b).ratio() >= 0.75
        found = sum(any(near(w, x) for x in tw) for w in words)
        covered = sum(any(near(x, w) for w in words) for x in tw) / len(tw)
        precision = found / len(words)
        if precision >= 0.75 and (found >= 2 or covered >= 0.75):
            k = (covered + precision, similar(read, t))
            if k > key:
                best, key = t, k
    return best


def shown_boss(ident: "Identity") -> str:
    """The fight's name to show (Shorts, history): the boss's full title as the game writes it when the reading
    matched a known one, else the card's / boss list's name; "" when only raw OCR text is known."""
    if ident.boss_read and ident.game and ident.boss_read in boss_titles(ident.game):
        return ident.boss_read
    return ident.boss or ""


def best_match(read: str, names: list[str], floor=0.6) -> tuple[str, float]:
    best, score = "", 0.0
    for n in names:
        s = similar(read, n)
        if s > score:
            best, score = n, s
    return (best, score) if score >= floor else ("", score)


# ---------------------------------------------------------------- reading a recording

def read_results(o: Ocr, img: Image.Image) -> tuple[str, list[int]] | None:
    """Results screen: (mode title, score readings), or None if this frame isn't one.
    The Score row is the bottom one of the panel (Max Combo, Time, Score). Windows OCR misses a lone
    number now and then, so the cell is read several ways and every reading is returned."""
    lines = o.lines(img)
    flat = " ".join(" ".join(w.text for w in ln) for ln in lines).lower()
    if not any(k in flat for k in RESULT_WORDS):
        # on a busy backdrop (SUPERSTRING's flower field) Windows OCR can return nothing for the whole
        # frame: read the panel alone, zoomed (its words keep full-frame coordinates)
        lines = o.lines(img, RESULT_PANEL, 2.0)
        flat = " ".join(" ".join(w.text for w in ln) for ln in lines).lower()
        if not any(k in flat for k in RESULT_WORDS):
            return None
    mode = ""
    for ln in lines:
        t = " ".join(w.text for w in ln)
        if any(k in norm(t) for k in map(norm, MODES)) or similar(t, "Memorial Arena") > 0.8:
            mode = t.strip()
            break
    words = [w for ln in lines for w in ln]
    labels = [w.y + w.h / 2 for w in words if norm(w.text) == "score" and w.x > 0.5 * W]
    row = labels[0] if labels else SCORE_ROW_Y * H
    reads = [digits(w.text) for w in words
             if abs(w.y + w.h / 2 - row) < 0.03 * H and w.x > 0.8 * W and ":" not in w.text
             and len(re.sub(r"\D", "", w.text)) >= 3]
    reads += read_number(o, img, (0.86, (row - 22) / H, 0.985, (row + 22) / H))
    return mode, [r for r in reads if r is not None]


def read_number(o: Ocr, img: Image.Image, box, min_len=3) -> list[int]:
    """White digits on a busy background: bright pixels as black on white, with a margin, at a few
    thresholds and zooms. Returns every reading of 3+ digits."""
    c = img.crop((int(box[0] * W), int(box[1] * H), int(box[2] * W), int(box[3] * H))).convert("L")
    a = np.asarray(c, dtype=np.uint8)
    out = []
    for thr in (170, 200):
        bw = Image.fromarray(np.where(a > thr, 0, 255).astype(np.uint8))
        for sc in (1.5, 2, 3):
            big = bw.resize((int(c.width * sc), int(c.height * sc)), Image.LANCZOS)
            big = ImageOps.expand(big, border=int(40 * sc), fill=255).convert("RGB")
            t = re.sub(r"[^0-9OoIlS]", "", o.text(big))
            if len(t) >= min_len:
                out.append(digits(t.replace("S", "5")))
    return [v for v in out if v is not None]


# ---- Star Rail Anomaly: the number in the "Cycles Used" badge (a stylised digit OCR can't read). It is
# compared with templates of each digit seen so far (study/cycles/<digit>.npy, made with
# `main.py --cycle-template VIDEO SECONDS DIGIT` on a frame showing that digit).
CYCLE_T = (12, 16, 40, 54)          # template box, from the left / bottom of the "Cycles Used:" line
CYCLE_SEARCH = (6, 10, 46, 60)      # where to look for it (a few pixels of play)


def _cycles_anchor(o: Ocr, img: Image.Image):
    for ln in o.lines(img, (0.75, 0.15, 1.0, 0.5), 2):
        if "cycl" in " ".join(w.text for w in ln).lower():
            return min(w.x for w in ln), max(w.y + w.h for w in ln)
    return None


def _gray(img, x0, y1, box):
    return np.asarray(img.crop((int(x0 + box[0]), int(y1 + box[1]), int(x0 + box[2]), int(y1 + box[3])))
                      .convert("L"), dtype=np.float32)


def _ncc_best(A: np.ndarray, T: np.ndarray) -> float:
    best = -1.0
    for dy in range(A.shape[0] - T.shape[0] + 1):
        for dx in range(A.shape[1] - T.shape[1] + 1):
            P = A[dy:dy + T.shape[0], dx:dx + T.shape[1]]
            best = max(best, float((((P - P.mean()) / (P.std() + 1e-6)) * T).mean()))
    return best


_cycle_templates: dict[int, np.ndarray] | None = None


def cycle_templates() -> dict[int, np.ndarray]:
    global _cycle_templates
    if _cycle_templates is None:
        _cycle_templates = {int(f.stem): np.load(f) for f in CYCLE_DIR.glob("*.npy") if f.stem.isdigit()}
    return _cycle_templates


def read_cycles(o: Ocr, img: Image.Image) -> int | None:
    """The cycle count of the badge, or None when no known digit matches clearly."""
    a = _cycles_anchor(o, img)
    temps = cycle_templates()
    if not a or not temps:
        return None
    A = _gray(img, a[0], a[1], CYCLE_SEARCH)
    scores = sorted(((_ncc_best(A, T), d) for d, T in temps.items()), reverse=True)
    best, digit = scores[0]
    second = scores[1][0] if len(scores) > 1 else 0.0
    return digit if best >= 0.85 and best - second >= 0.08 else None


# The cycle-end marker of the action order (top left): "⧗6 | AV" in Anomaly, "⧗ | AV" in Memory of Chaos. Still in the
# queue when the fight ends = the fight took 0 cycle. Template file -> its left edge in the 1280-wide frame
# (it only moves up and down).
MARKERS = {"marker6.npy": 40, "marker_moc.npy": 56}
_markers: list[tuple[np.ndarray, int]] | None = None


def marker_seen(img: Image.Image) -> bool:
    global _markers
    if _markers is None:
        _markers = [(np.load(CYCLE_DIR / f), x) for f, x in MARKERS.items() if (CYCLE_DIR / f).exists()]
    if not _markers:
        return False
    from numpy.lib.stride_tricks import sliding_window_view
    A = np.asarray(img.crop((20, 60, 140, 660)).convert("L"), dtype=np.float32)
    for T, mx in _markers:
        win = sliding_window_view(A, T.shape)
        m = win.mean(axis=(2, 3), keepdims=True)
        sd = win.std(axis=(2, 3), keepdims=True) + 1e-6
        ncc = (((win - m) / sd) * T).mean(axis=(2, 3))
        y, x = np.unravel_index(ncc.argmax(), ncc.shape)
        if float(ncc.max()) >= 0.75 and abs(x + 20 - mx) <= 4:
            return True
    return False


def save_cycle_template(video: str, seconds: float, digit: int) -> str:
    img = grab(video, seconds)
    a = _cycles_anchor(ocr(), img) if img is not None else None
    if not a:
        raise ValueError("No \"Cycles Used\" badge at that moment of the video.")
    T = _gray(img, a[0], a[1], CYCLE_T)
    CYCLE_DIR.mkdir(parents=True, exist_ok=True)
    out = CYCLE_DIR / f"{int(digit)}.npy"
    np.save(out, (T - T.mean()) / (T.std() + 1e-6))
    global _cycle_templates
    _cycle_templates = None
    return str(out)


def _final_score(frames: list[list[int]]) -> tuple[int | None, int, int]:
    """The results screen's final score from its frames' readings: (score, frames that read it, readings of it).
    One vote per frame, not per reading: read_results reads a cell several ways, and a frame caught while the
    score still counts up (47895 on its way to 47904) can give more readings than the settled frames do. Each
    frame votes for its own most-read value; most frames win, and a tie goes to the higher value (the count-up
    only ever shows lower numbers than the final one)."""
    per_frame = []
    for f in frames:
        if f:
            c = Counter(f)
            per_frame.append(max(c.items(), key=lambda kv: (kv[1], kv[0]))[0])
    if not per_frame:
        return None, 0, 0
    votes = Counter(per_frame)
    best, n = max(votes.items(), key=lambda kv: (kv[1], kv[0]))
    return best, n, sum(f.count(best) for f in frames)


def first_number(s: str) -> int | None:
    m = re.search(r"\d[\d ]*", s)
    return int(m[0].replace(" ", "")) if m else None


def identify(video: str | Path, card: Card | str | Path | None = None, card_folder: str | Path | None = None,
             descriptions_json: str | Path | None = None, use_cache=True) -> Identity:
    video = str(video)
    key = _cache_key(video)
    if use_cache and card is None and (hit := _cache_get(key)):
        ident = Identity(**hit)
        if "aspect" not in hit:                 # read before the shape was noted: noted now (cheap, no OCR)
            ident.aspect = aspect_problem(video)
            _cache_note(key, "aspect", ident.aspect)   # and kept: ffmpeg isn't asked again on the next load
        return _link_card(ident, None, card_folder, descriptions_json)
    o = ocr()
    dur = probe(video).duration or 0.0
    ident = Identity(video, duration=round(dur, 2))

    # 1. the results screen in the last seconds -> a fight, its mode and final score
    #    (the score counts up for a second or two after the screen opens)
    seen, frames, res_start = 0, [], None
    for back in (0.4, 1, 2, 3, 4.5, 6, 9, 13):
        if dur - back < 0:
            continue
        img = grab(video, dur - back)
        r = read_results(o, img) if img is not None else None
        if not r:
            if seen:
                break       # went back past the start of the results screen
            continue
        seen += 1
        res_start = dur - back
        ident.kind, ident.finished = "fight", True
        ident.mode = ident.mode or r[0]
        frames.append(r[1])
    if frames and not any(k in ident.mode.lower() for k in ("superstring", "abyss")):
        five = [[v for v in f if len(str(v)) == 5] for f in frames]
        if any(five):
            frames = five   # 5 digits = Memorial Arena's score; anything else was misread
    ident.score, n_frames, n_reads = _final_score(frames)
    if ident.score is not None:
        ident.score_from = "results"
        if n_frames < 2 and n_reads < 3:
            ident.notes.append(f"score read only {n_reads}x (check it)")

    # 2. a few frames through the clip: team screen, or a fight's HUD (boss name, scores).
    #    SUPERSTRING's Bonus Pts is read again in the seconds just before the results screen (final value).
    #    A take that reached its results screen already has its score: a few frames are enough for the
    #    boss name (fewer OCR passes per take).
    n = 4 if ident.finished else 12 if dur > 300 else 10 if dur > 120 else 8 if dur > 40 else 6
    times = [dur * (0.08 + 0.84 * i / (n - 1)) for i in range(n)] if dur else []
    tail = [res_start - b for b in (2, 4, 6, 9, 12, 15, 19, 24)] if res_start else []
    boss_reads, hud_scores, bonus, team_hits, names = [], [], [], 0, []
    hsr_hits, ss_hits, anomaly, pure_fiction, sr_boss, points, cycles = 0, 0, False, False, [], [], []
    marks: list[tuple[float, bool]] = []     # Anomaly: (time, the "6" marker in the action order)
    for t in sorted(t for t in times + tail if t > 0):
        img = grab(video, t)
        if img is None:
            continue
        full = o.text(img).lower()
        if any(k in full for k in TEAM_WORDS):
            team_hits += 1
            name = o.lines(img, NAME_BOX, 1.5)
            if name:
                names.append(" ".join(w.text for w in max(name, key=lambda ln: max(w.h for w in ln))))
            continue
        if any(k in full for k in HSR_WORDS):           # ---- Honkai: Star Rail
            hsr_hits += 1
            anomaly |= "cycles used" in full or "game progress" in full
            pure_fiction |= "grit value" in full
            b = " ".join(o.text(img, HSR_BOSS_BOX, 2.0).split("\n")).strip()
            if len(norm(b)) >= 3 and not re.fullmatch(r"[\d\s%/]+", b):
                sr_boss.append(b)
            pt = o.text(img, POINTS_BOX, 2.0).lower()
            if "point" in pt and (v := first_number(pt.split("point", 1)[1])) is not None:
                points.append(v)
            if "cycles used" in full and (c := read_cycles(o, img)) is not None:
                cycles.append(c)
            marks.append((t, marker_seen(img)))
            continue
        ss_hits += any(k in full for k in SS_WORDS)     # ---- Honkai Impact 3rd
        b = clean_name(o.text(img, BOSS_BOX, 2.0).split("\n")[0])
        if len(norm(b)) >= 3 and t not in tail:
            boss_reads.append(b)
        sc = o.text(img, SCORE_BOX, 2.0).lower()     # "score\n2907\nbonus pts\n782" (value below or beside)
        if "score" in sc:
            v = first_number(re.split(r"bonu", sc.split("score", 1)[1])[0])
            if v is not None:
                hud_scores.append(v)
        if "bonu" in sc:
            v = first_number(sc.split("bonu", 1)[1])
            if v is not None:
                bonus.append((t, v))

    if ident.finished and not boss_reads and not hsr_hits and res_start:
        boss_reads = _boss_pass(o, video, res_start, set(times), boss_list(descriptions_json, "HI3"))

    if team_hits >= max(2, len(times) // 3) and ident.kind != "fight":
        ident.kind, ident.game = "team", "HI3"
        ident.chars = _dedupe(names)
    elif hsr_hits >= 2 and hsr_hits >= len(times) // 3:
        ident.kind, ident.game = "fight", "HSR"
        ident.preset = "ANOMALY" if anomaly else "STARWARD"
        # Starward's 3 modes: Pure Fiction (Grit Value + Points), Apocalyptic Shadow (Points), Memory of Chaos
        # (neither: it counts cycles). Points seen without Grit Value: Apocalyptic Shadow or Pure Fiction.
        ident.mode = "Anomaly Arbitration" if anomaly else "Pure Fiction" if pure_fiction else \
            "Starward" if points else "Memory of Chaos"
        # each reading matched with the known titles (library.json): the most read title wins; a reading that
        # matches none (another enemy's name, letters lost in the effects) only counts when no title was found
        known = [k for k in (match_title(b, "HSR") for b in sr_boss) if k]
        if known:
            ident.boss_read = max(sorted(set(known)), key=known.count)
        elif sr_boss:
            b = max(sorted(set(sr_boss)), key=sr_boss.count)
            # 'Lord of Samvartasthayi. Asat Pramad: "Decay"' -> 'Asat Pramad: "Decay"' (title before the name)
            ident.boss_read = b.rsplit(". ", 1)[-1] if ". " in b else b
        if points:
            ident.score, ident.score_from = max(points), "hud"
            ident.notes.append("points: highest HUD reading (check it)")
        if cycles:
            ident.cycles = max(cycles)      # it only goes up: the last count of the fight
        # 2nd way (Anomaly): the "6" marker still in the action order at the end of the fight = 0 cycle
        last = [m for _, m in sorted(marks)[-3:]]
        cycle_mode = anomaly or (not pure_fiction and not points)      # Anomaly, Memory of Chaos
        if cycle_mode and last and any(last):
            if ident.cycles is None:
                ident.cycles = 0
                ident.notes.append("0 cycle: the cycle marker is still in the action order at the end")
            elif ident.cycles != 0:
                ident.notes.append(f"cycles: badge says {ident.cycles}, the cycle marker says 0 (check)")
    elif boss_reads or hud_scores or bonus or ident.kind == "fight":
        ident.kind, ident.game = "fight", "HI3"
        if ss_hits or bonus:
            ident.mode = ident.mode if "superstring" in ident.mode.lower() else "Superstring"
        if boss_reads:
            ident.boss_read = max(sorted(set(boss_reads)), key=boss_reads.count)
        if ident.score is None and hud_scores:
            # the counter only goes up: the last reading that isn't a misread jump
            ok = [v for i, v in enumerate(hud_scores) if i == 0 or v <= 20 * max(hud_scores[i - 1], 1)]
            ident.score, ident.score_from = ok[-1], "hud"
            ident.notes.append("no results screen: score is the last HUD reading (check it)")
        if bonus or ss_hits:
            ident.preset = "SUPERSTRING"
            three = [(t, v) for t, v in bonus if len(str(v)) == CARD_DIGITS["SUPERSTRING"]]
            if bonus and not three:
                ident.notes.append(f"Bonus Pts misread ({', '.join(str(v) for _, v in bonus[-3:])}): check it")
            bonus = three
            results = ident.score if ident.score_from == "results" else None
            if results is not None and 3100 <= results <= 3999:
                # a cleared run scores 3000 + the Bonus Pts left at the end (3782 -> 782, 3721 -> 721):
                # exact, while the HUD's Bonus Pts keep counting down after the last frame read
                ident.total, ident.score = results, results - 3000
            elif bonus:
                # SUPERSTRING's card value is the Bonus Pts: the readings closest to the end, majority first
                last = [v for t, v in bonus if not res_start or t >= res_start - 25] or [v for _, v in bonus]
                ident.total = ident.score
                ident.score, ident.score_from = Counter(last).most_common(1)[0][0], "bonus"
    if ident.mode and not ident.preset:
        ident.preset = next((p for k, p in MODES.items() if similar(ident.mode, k) >= 0.8), "")
    if not ident.preset and ident.game == "HI3" and ident.score is not None:
        # no title read: the score's size says it (5 digits = Memorial Arena, 3 = SUPERSTRING's Bonus Pts)
        ident.preset = next((p for p, n in CARD_DIGITS.items() if len(str(ident.score)) == n), "")
    if ident.kind == "team":
        ident.preset = "MEMORIAL"     # only Memorial Arena has team clips
    ident.aspect = aspect_problem(video)   # said, not fixed: the reading above is the same for every shape
    _cache_put(key, ident)
    return _link_card(ident, card, card_folder, descriptions_json)


def _boss_pass(o: Ocr, video: str, res_start: float, done: set, bosses: list[str]) -> list[str]:
    """A finished fight whose few frames showed no boss name (a short fight, a pause menu, a boss bar hidden
    while it changes phase): read the boss box alone every ~1.5 s up to the results screen, until two
    names are read. With a boss list, only readings that match one of its names count (no stray letters)."""
    step = max(1.5, res_start / 40)
    reads, t = [], 1.0
    while t < res_start - 1 and len(reads) < 2:
        if all(abs(t - d) > 0.5 for d in done) and (img := grab(video, t)) is not None:
            b = clean_name(o.text(img, BOSS_BOX, 2.0).split("\n")[0])
            if len(norm(b)) >= 3 and (best_match(b, bosses)[0] if bosses else len(norm(b)) >= 5):
                reads.append(b)
        t += step
    return reads


def _link_card(ident: Identity, card, card_folder, descriptions_json) -> Identity:
    """Put the card's names on what was read: boss as written there, team number."""
    if isinstance(card, (str, Path)):
        card = read_card(card)
    if card is None and card_folder and ident.kind == "fight":
        card = find_card(card_folder, ident.score, ident.game, ident.preset)
    if card is None and card_folder and ident.kind == "team":
        txts = sorted(Path(card_folder).glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        card = next((c for c in map(read_card, txts) if c.teams and card_fits(c, ident.game, ident.preset)), None)
    if card:
        ident.card = card.path
    if ident.kind == "fight":
        if card and card.fights:
            # the score is exact: trust it first, then the name
            idx = next((i for i, (_, s) in enumerate(card.fights) if s is not None and s == ident.score), None)
            if idx is not None:   # the card has this exact score: confirmed
                ident.notes = [n for n in ident.notes if "check" not in n]
            if idx is None and ident.boss_read:
                name, sc = best_match(ident.boss_read, [b for b, _ in card.fights])
                idx = next((i for i, (b, _) in enumerate(card.fights) if b == name), None) if name else None
            if idx is not None:
                ident.boss = card.fights[idx][0]
                if card.teams:
                    ident.team = idx + 1
        if not ident.boss and ident.boss_read:
            bosses = boss_list(descriptions_json, ident.game)
            # a known on-screen title ("The Giver, Master of Legions, Lance of Fury") names its Library boss
            it = boss_titles(ident.game).get(ident.boss_read) if ident.game else None
            names = [n for n in ((it or {}).get(k) for k in ("short", "name")) if n] + [ident.boss_read]
            ident.boss = next((m for m in (best_match(n, bosses)[0] for n in names) if m), "")
            if not ident.boss and it:
                ident.boss = it.get("name", "")
    elif ident.kind == "team" and card and card.teams:
        scores = {}
        for t, members in card.teams.items():
            scores[t] = sum(any(similar(r, m) >= 0.8 for r in ident.chars) for m in members)
        best = max(scores.values(), default=0)
        tops = [t for t, s in scores.items() if s == best]
        if best and len(tops) == 1:
            ident.team = tops[0]
        elif best:
            ident.notes.append(f"names fit teams {', '.join(map(str, tops))} equally")
    return ident


def _dedupe(names: list[str]) -> list[str]:
    out = []
    for n in names:
        n = re.sub(r"[^\w\s'.-]", " ", n).strip()
        n = re.sub(r"\s+", " ", n)
        if len(norm(n)) >= 3 and not any(similar(n, o) > 0.85 for o in out):
            out.append(n)
    return out


# ---------------------------------------------------------------- cache

def _cache_key(video: str) -> str:
    p = Path(video)
    st = p.stat()
    return f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}|v{VERSION}"


def _cache_load() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _cache_get(key: str) -> dict | None:
    d = _cache_load().get(key)
    if d:
        d = {k: v for k, v in d.items() if k in Identity.__dataclass_fields__}
        d.update(boss="", team=None, card="")   # re-linked to the current card each time
    return d


def _cache_note(key: str, name: str, value):
    """Adds one field to a cached reading, every other field left as it is (no-op if the entry is gone)."""
    try:
        d = _cache_load()
        if not isinstance(d.get(key), dict):
            return
        d[key][name] = value
        CACHE.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _cache_put(key: str, ident: Identity):
    d = _cache_load()
    d[key] = {k: v for k, v in asdict(ident).items() if k not in ("boss", "team", "card")}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
