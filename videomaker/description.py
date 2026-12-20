"""YouTube title + timecodes, written to a .txt next to the output video.

The title comes from the card image's name, split by "_":
    595D_Deliverance Kevin_BLEED_755.png  ->  {1}=595D  {2}=Deliverance Kevin  {3}=BLEED  {4}=755
Templates (the preset's "description" block in rules.json) use:
    {1} {2} ...      parts of the card name (1 = first)
    {3:cap}          filter: cap (Bleed), upper (BLEED), lower (bleed), title (Deliverance Kevin)
    {version} {week} ... the game's values (descriptions.json "Values", typed or accepted from the app's
                     suggestions: videomaker/gamedata.py; an empty one is the suggestion), else "description_vars"
                     at the top of rules.json
    {pair}           in the content label: the n-th "word word" pair of the card name
                     (content 1 -> {1} {2}, content 2 -> {3} {4}...), or the clip's name if the card has none left
    {clip}           in the content label: the clip's file name without extension
    {n}              in the content label: the clip number (1, 2, 3...)
Layout of the .txt:
    title                       ("title")
    second line                 ("subtitle", optional)
    the card's .txt             (same name as the card image, next to it: Template Generator output -
                                 header line, team lines...), with, before its chapters block or else
                                 before its hashtags (its last block):
    Intro: <"intro_url">        (only when the preset sets it)
    Music: one link per music track (except intro*/outro* files): first YouTube search result for its name
    Outro: <"outro_url">
    timecodes                   only when the card has no chapters block. When it has one
                                (Memorial Arena, Starward, Anomaly: "0:00 - Intro" / "?:?? - ..."),
                                its times are filled with the start of each video segment instead.
    the card's hashtags
    YouTube tags                after a "TAGS" line, for YouTube's Tags box (see video_tags)
"""
from __future__ import annotations

import json
import re
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

FILTERS = {
    "cap": lambda s: s[:1].upper() + s[1:].lower(),
    "upper": str.upper,
    "lower": str.lower,
    "title": str.title,
}
TOKEN = re.compile(r"\{([A-Za-z0-9_]+)(?::([A-Za-z]+))?\}")


def card_parts(card_path: str | None) -> list[str]:
    return [p.strip() for p in Path(card_path).stem.split("_")] if card_path else []


def fill(template: str, parts: list[str], values: dict) -> str:
    """Replace {1}, {2:cap}, {version}... Unknown tokens stay as they are, so they show up in the text."""
    def sub(m: re.Match) -> str:
        key, flt = m[1], (m[2] or "").lower()
        if key.isdigit():
            i = int(key) - 1
            if not 0 <= i < len(parts):
                return m[0]
            val = parts[i]
        elif key in values:
            val = str(values[key])
        else:
            return m[0]
        return FILTERS.get(flt, lambda s: s)(val)
    return TOKEN.sub(sub, template)


def timecode(sec: float) -> str:
    s = int(sec + 0.5)   # half up (round() would make 70.5 -> 70)
    h, rest = divmod(s, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def song_names(music: list[str]) -> list[str]:
    """Music tracks to credit: every file except the Intro_Outro / outro theme, once each, in play order.
    NFKC turns the full-width ＂ ｜ ： of downloaded file names back into " | :."""
    out = []
    for p in music or []:
        stem = Path(p).stem
        if stem.lower().startswith(("intro", "outro")):
            continue
        name = unicodedata.normalize("NFKC", stem).strip()
        if name not in out:
            out.append(name)
    return out


VIDEO_ID = re.compile(r'"videoRenderer":\{"videoId":"([\w-]{11})"')


def youtube_url(query: str, timeout: float = 8) -> str | None:
    """First video of a YouTube search, as https://www.youtube.com/watch?v=ID (no &list). None if it fails."""
    req = urllib.request.Request(
        "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query),
        headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en", "Cookie": "SOCS=CAI; CONSENT=YES+1"})
    try:
        html = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")
    except OSError:
        return None
    m = VIDEO_ID.search(html)
    return f"https://www.youtube.com/watch?v={m[1]}" if m else None


def music_urls(music: list[str]) -> list[str]:
    return [u for u in (youtube_url(name) for name in song_names(music)) if u]


def card_blocks(card_path: str | None) -> list[str]:
    """The card's .txt (same name, same folder as the card image), split at its blank lines.
    Empty list if there is no such file."""
    txt = Path(card_path).with_suffix(".txt") if card_path else None
    if not txt or not txt.is_file():
        return []
    text = txt.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
    return [b.strip() for b in re.split(r"\n[ \t]*\n", text) if b.strip()]


CHAPTER = re.compile(r"^(\?:\?\?|\d+(?::\d\d){1,2})\s+-\s+(.*)$")


def is_chapters(block: str) -> bool:
    """A Template Generator chapters block: every line is '0:00 - Intro' / '?:?? - Team 1: ...'."""
    lines = block.split("\n")
    return len(lines) >= 2 and all(CHAPTER.match(l.strip()) for l in lines)


def segment_starts(clips, n_lines: int) -> list[float]:
    """Start (final-video time) of each video segment: each content clip on its own, the other
    sections one segment each (intro, card, character cards, outro). When the chapters have one
    line less than that, the intro and the card share the first line (Memorial Arena: Intro+card)."""
    segs, t = [], 0.0
    for c in clips:
        if c.section == "content" or not segs or segs[-1][1] != c.section:
            segs.append((t, c.section))
        t += c.out_len
    if len(segs) == n_lines + 1 and [s for _, s in segs[:2]] == ["intro", "card"]:
        del segs[1]
    return [at for at, _ in segs]


def fold(key: str) -> str:
    """Same as the Template Generator: 'SW 999' = 'SW999', 'Himeko Nova' = 'Himeko_Nova'."""
    return re.sub(r"[^0-9a-z]", "", key.lower())


def tag_of(name: str) -> str:
    t = fold(name)
    return f"#{t}" if t else ""


USER_SETTINGS = Path(__file__).resolve().parent.parent / "user_settings.json"


def own_link(cfg: dict, key: str) -> str:
    """"intro_url" / "outro_url": the preset's own, else the one in user_settings.json (your videos'
    links are kept there, out of the shared rules.json)."""
    if cfg.get(key):
        return cfg[key]
    try:
        return str(json.loads(USER_SETTINGS.read_text(encoding="utf-8-sig")).get(key) or "").strip()
    except (OSError, ValueError):
        return ""


def tg_data(cfg: dict) -> dict:
    """The Template Generator's descriptions.json ({} if missing)."""
    path = cfg.get("descriptions_json")
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig")) if path else {}
    except (OSError, ValueError):
        return {}


def tg_characters(cfg: dict) -> dict:
    """The Template Generator's character entries {key: {label, tags, name}} for the preset's game
    ("game" in the description block, HSR by default)."""
    return tg_data(cfg).get(cfg.get("game", "HSR"), {}).get("Characters", {})


POINTS = re.compile(r"-\s*(\d[\d ,.]*)\s*pts\s*$", re.I)
CYCLES = re.compile(r"-\s*(\d+)\s*cycles?\s*$", re.I)


def title_template(cfg: dict, parts: list[str]) -> str:
    """The preset's "title": a text, or one per mode {"Memory of Chaos": "...", "*": "..."} chosen
    by the card name's first part (Memory of Chaos_Starward_1 -> Memory of Chaos)."""
    t = cfg.get("title", "{1} {2}")
    if isinstance(t, dict):
        first = parts[0].lower() if parts else ""
        t = next((v for k, v in t.items() if k.lower() == first), t.get("*", "{1} {2}"))
    return t


def card_data(card_path: str | None) -> dict:
    """The card's <name>.card.json (written with its .txt by the Template Generator / Card page): the values
    its description used ({version} {round}…) and its fights [{rank, boss, name, score}]. {} if none."""
    if not card_path:
        return {}
    p = Path(card_path)
    try:
        return json.loads(p.with_name(p.stem + ".card.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def short_boss(name: str, bosses: dict) -> str:
    """A boss name from the card's file name -> the boss list's own (descriptions.json "Bosses"): the name
    itself when it is an entry, else the longest entry inside it ("Flame-Chasers Kalpas" -> Kalpas)."""
    by_fold = {fold(k): (b.get("label") or "").strip() or k.replace("_", " ") for k, b in bosses.items()}
    if fold(name) in by_fold:
        return by_fold[fold(name)]
    words = name.split()
    for n in range(len(words) - 1, 0, -1):
        for i in range(len(words) - n + 1):
            got = by_fold.get(fold(" ".join(words[i:i + n])))
            if got:
                return got
    return name


def fight_values(cfg: dict, card_path: str | None, parts: list[str]) -> dict:
    """{rank1} {boss1} {score1}, {rank2}… for a title: the card's fights (card.json: rank, the boss's short name,
    score), else the card name's pairs (Boss_Score_Boss_Score…: the boss list's short name, no rank)."""
    fights = card_data(card_path).get("fights")
    if not fights:
        game = cfg.get("game") or cfg.get("tags_game") or ""
        bosses = tg_data(cfg).get(game, {}).get("Bosses", {}) if game else {}
        fights = [{"rank": "", "boss": short_boss(parts[i], bosses), "score": parts[i + 1]}
                  for i in range(0, len(parts) - 1, 2) if re.fullmatch(r"\d[\d+]*", parts[i + 1])]
    out = {}
    for n, f in enumerate(fights, 1):
        for k in ("rank", "boss", "name", "score"):
            out[f"{k}{n}"] = str(f.get(k) or "")
    return out


def stored_values(cfg: dict, game: str | None) -> dict:
    """A game's {version} {round} {week} {king}…: descriptions.json "Values" (what the user typed or accepted); one
    never set (or empty) is the game's suggestion (gamedata.json patch dates), so a new user doesn't type them."""
    if not game:
        return {}
    out = {k: v for k, v in tg_data(cfg).get("Values", {}).get(game, {}).items() if v}
    try:
        from . import gamedata
        for k, v in gamedata.suggest(game).items():
            out.setdefault(k, v)
    except Exception:
        pass
    return out


def game_values(cfg: dict, card_path: str | None = None) -> dict:
    """{version} {round} {week}… as the Card page sets them (its Version / Round boxes): the card's own
    (card.json, the values its .txt used), else the game's current ones in descriptions.json "Values", else its
    suggestions (game = the preset's "game", else its "tags_game"). They win over rules.json's "description_vars"."""
    game = cfg.get("game") or cfg.get("tags_game")
    out = stored_values(cfg, game)
    out.update({k: v for k, v in (card_data(card_path).get("values") or {}).items() if v})
    return out


def tidy_title(title: str) -> str:
    """No unknown {placeholder} left (it becomes empty), no double space where one was empty (a fight without
    a rank), no empty " | " part."""
    title = TOKEN.sub("", title)
    title = re.sub(r"\s{2,}", " ", title).strip()
    if "|" in title:
        title = " | ".join(s.strip() for s in title.split("|") if s.strip())
    return title


def clean_text(text: str) -> str:
    """A whole description: no {placeholder} reaches the screen or YouTube as a literal. Only the lines that
    held one are tidied (the others, with their own spacing and " | ", stay as they are)."""
    return "\n".join(tidy_title(l) if TOKEN.search(l) else l for l in text.split("\n"))


def all_values(cfg: dict, values: dict, card_path: str | None, parts: list[str],
               team_line: str = "", chapters: str = "") -> dict:
    """Every value a title / description template can use: rules.json's description_vars, the game's values,
    the card's own ({version} {round} {week}) and its fights ({rankN} {bossN} {scoreN}). One place for all."""
    tv = title_values(cfg, team_line, chapters)
    if values.get("difficulty"):                  # counted from the character cards (compose): it wins
        tv.pop("difficulty", None)
    return {**values, **tv, **game_values(cfg, card_path), **fight_values(cfg, card_path, parts)}


def title_line(cfg: dict, values: dict, card_path: str | None, team_line: str = "", chapters: str = "") -> str:
    """The video's title (first line of its description), filled the same way everywhere."""
    parts = card_parts(card_path)
    return tidy_title(fill(title_template(cfg, parts), parts,
                           all_values(cfg, values, card_path, parts, team_line, chapters)))


def title_values(cfg: dict, team_line: str, chapters: str) -> dict:
    """Extra title placeholders for presets with a "game" (Starward, Anomaly):
    {version} {week} ...  the game's values in the Template Generator (edited at the top of its YouTube page)
    {mains}               the characters on the thumbnail: its team line "Acheron | Cyrene | Aha" -> Acheron, Cyrene, Aha
    {total}               the sum of the chapters' scores ("- 40000 pts" x 3 -> 120000)
    {cycles}              the sum of the chapters' cycles ("- 0 Cycle" x 3 -> 0)
    {difficulty}          (presets with "teams_by_difficulty", Odyssey) the difficulty whose team count is the team
                          line's number of lines (one per team)"""
    if not cfg.get("game"):
        return {}
    out = stored_values(cfg, cfg["game"])
    out["mains"] = ", ".join(p.strip() for l in team_line.split("\n") for p in l.split("|") if p.strip())
    pts = [int(re.sub(r"\D", "", m[1])) for l in chapters.split("\n") if (m := POINTS.search(l))]
    out["total"] = str(sum(pts)) if pts else ""
    cyc = [int(m[1]) for l in chapters.split("\n") if (m := CYCLES.search(l))]
    out["cycles"] = str(sum(cyc)) if cyc else ""
    if cfg.get("teams_by_difficulty") and team_line.strip():
        out["difficulty"] = difficulty_of(cfg, len([l for l in team_line.split("\n") if l.strip()]))
    return out


def difficulty_of(cfg: dict, teams: int) -> str:
    """The difficulty of a preset with "teams_by_difficulty" ({"1": 2, "2": 3, …}: teams each difficulty asks for)
    that `teams` teams make: the one asking exactly that many, else the lowest asking more; "" if none."""
    by = {str(k): int(v) for k, v in (cfg.get("teams_by_difficulty") or {}).items()}
    if teams <= 0 or not by:
        return ""
    exact = [k for k, n in by.items() if n == teams]
    more = sorted((n, k) for k, n in by.items() if n > teams)
    return exact[0] if exact else more[0][1] if more else ""


def card_character(path: str, entries: dict | None = None) -> tuple[str, str]:
    """(name, hashtags) of a character card. Its name split by _ and spaces: the longest start
    that is a Template Generator entry (SW 999 -> SW999, Himeko_Nova_Weaker -> Himeko_Nova), giving
    its "name" (else label) and "tags"; otherwise the first part split by _ (or the first word),
    skipping a part that is only a number: Acheron_E2S1 / 01_Acheron / Acheron 2 -> Acheron."""
    stem = re.sub(r"(?i)-card$", "", Path(path).stem)   # Card Maker export: acheron-card.png
    entries = entries or {}
    by_fold = {fold(k): k for k in entries}
    words = [w for w in re.split(r"[_\s]+", stem) if w]
    for j in range(len(words), 0, -1):
        key = by_fold.get(fold(" ".join(words[:j])))
        if key:
            e = entries[key]
            label = (e.get("label") or "").strip() or key.replace("_", " ")
            return ((e.get("name") or "").strip() or label,
                    " ".join((e.get("tags") or "").split()) or tag_of(label))
    parts = [p.strip() for p in (stem.split("_") if "_" in stem else stem.split())]
    parts = [p for p in parts if p and not p.isdigit()]
    name = parts[0] if parts else stem
    return name, tag_of(name)


def card_characters(clips, cfg: dict) -> list[tuple[str, str]]:
    entries = tg_characters(cfg)
    return [card_character(c.path, entries) for c in clips if c.section == "characters"]


def team_names(clips, cfg: dict) -> list[str]:
    """The character cards' names for the chapters, each with its Eidolon and Superimposition
    read from the card ("22 Acheron" = E2 S2, S 0 with a light cone under 5 stars)."""
    from .charsheet import prefix   # numpy + Pillow: only loaded when a preset uses teams
    cards = [c.path for c in clips if c.section == "characters"]
    return [prefix(p) + n for p, (n, _) in zip(cards, card_characters(clips, cfg))]


FIGHT = re.compile(r"^(.*?►\s*)(.*?)(\s+-\s+[^►]*)?$")


def fill_teams(labels: list[str], names: list[str], size: int) -> list[str]:
    """The fight lines (those with ►), in order, get one team each: the next `size` character
    cards. Only full teams: with fewer cards the last fights (the Anomaly King) stay as they are."""
    teams = [names[i:i + size] for i in range(0, len(names) - size + 1, size)]
    out = []
    for label in labels:
        if "►" in label and teams:
            f = FIGHT.match(label)
            label = f[1] + ", ".join(teams.pop(0)) + (f[3] or "")
        out.append(label)
    return out


def add_tags(block: str, tags: list[str]) -> str:
    """The characters' hashtags not in the block yet, each once."""
    have = {t.lower() for t in block.split()}
    new = []
    for t in (x for tt in tags for x in tt.split()):
        if t.lower() not in have:
            have.add(t.lower())
            new.append(t)
    return " ".join([block] + new)


def fill_chapters(block: str, clips, cfg: dict) -> str:
    """Each line's time = the start of its video segment, in order. If the counts differ, the last
    line (Outro) still gets the last segment and the lines left over stay ?:?? to fill in by hand.
    With "team_size", the fight lines get their teams from the character cards (fill_teams)."""
    lines = [CHAPTER.match(l.strip())[2] for l in block.split("\n")]
    if cfg.get("team_size"):
        lines = fill_teams(lines, [n for n, _ in card_characters(clips, cfg)], int(cfg["team_size"]))
    starts = segment_starts(clips, len(lines))
    times = ["?:??"] * len(lines)
    if len(starts) == len(lines):
        times = [timecode(s) for s in starts]
    elif starts:
        for i in range(min(len(starts), len(lines)) - 1):
            times[i] = timecode(starts[i])
        times[-1] = timecode(starts[-1])
    return "\n".join(f"{at} - {label}" for at, label in zip(times, lines))


def phase_lines(c, t: float, segments) -> list[tuple[float, str]]:
    """Phase segments of a content clip (times in the recording) -> (time in the final video, label),
    keeping only what survives the clip's cut; parts under 1 s after the cut are dropped."""
    a, b = c.start, c.start + (c.src_len or 0)
    out: list[tuple[float, str]] = []
    for s in segments:
        lo, hi = max(a, s.start), min(b, s.end)
        if hi - lo < 1.0 or s.label == "?":
            continue
        at = t + (lo - a) / (c.cut.speed or 1)
        if out and out[-1][1] == s.label:
            continue
        out.append((t if not out else at, s.label))   # the first phase starts with the clip
    return out


# ------------------------------------------------------------------ YouTube tags
TAGS_LIMIT = 500   # YouTube's Tags box: 500 characters, commas included, +2 (quotes) per tag with a space
TAGS_LINE = "===== TAGS (YouTube's Tags box, not the description) ====="
CHAP_TIME = re.compile(r"^(?:(?:\d+:)?\d+:\d\d|\?:\?\?)\s+-\s+")
RANK = re.compile(r"\s+(?:SSS|SS|S|A|B)\d*$")   # "HLE S2", "FoV SSS" (Template Generator team line)


def yt_len(tags: list[str]) -> int:
    """Length of the tags as YouTube counts it."""
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(len(tags) - 1, 0)


def split_tags(text) -> list[str]:
    """'a, b,c' (or a list of such texts) -> ['a', 'b', 'c']."""
    if isinstance(text, (list, tuple)):
        return [t for x in text for t in split_tags(x)]
    return [t.strip() for t in re.split(r"[,\n]", str(text or "")) if t.strip()]


class TagNames:
    """Characters and bosses of a game: the Template Generator's entries (key, label, name), their "tag_names"
    (other names to tag them with, e.g. "Acheron": "Acheron, Raiden Mei": gamedata.json + yours) and aliases
    (other spellings that find an entry: {"Raiden Mei": ["Acheron"]})."""

    def __init__(self, data: dict, game: str, other: dict, aliases: dict | None = None):
        other = {fold(k): split_tags(v) for k, v in (other or {}).items()}
        self.exact: dict[str, list[str]] = {}
        by_name: dict[str, list[list[str]]] = {}
        for grp in ("Characters", "Bosses"):
            for key, e in data.get(game, {}).get(grp, {}).items():
                label, name = (e.get("label") or "").strip(), (e.get("name") or "").strip()
                shown = key.replace("_", " ")
                tags = other.get(fold(key)) or other.get(fold(label)) \
                    or list(dict.fromkeys(x for x in (name or label or shown, label, shown) if x))
                for k in (key, label):
                    if k:
                        self.exact.setdefault(fold(k), tags)
                if name:
                    by_name.setdefault(fold(name), []).append(tags)
        # a character's own name ("Elysia") only when it is one entry's: "Mei" is four battlesuits
        for f, lst in by_name.items():
            if f not in self.exact and len({tuple(t) for t in lst}) == 1:
                self.exact[f] = lst[0]
        for f, tags in other.items():   # names known only to tag_names
            self.exact.setdefault(f, tags)
        for alias, keys in (aliases or {}).items():   # another spelling: the tags of the first name it stands for
            got = next((self.exact[fold(k)] for k in keys if fold(k) in self.exact), None)
            if got:
                self.exact.setdefault(fold(alias), got)

    def find(self, phrase: str) -> tuple[list[str] | None, bool]:
        """(tags, whole phrase matched). A typed name can hold an entry: Meteoroid Epernay -> Epernay."""
        t = self.exact.get(fold(phrase))
        if t:
            return t, True
        words = phrase.split()
        for n in range(len(words) - 1, 0, -1):
            for i in range(len(words) - n + 1):
                t = self.exact.get(fold(" ".join(words[i:i + n])))
                if t:
                    return t, False
        return None, False


def card_phrases(card: list[str]) -> list[str]:
    """Character / boss names written in the card's text: team lines ("HLE S2 | FDD S2",
    "Team 1: Bronya, Vita"), fight lines ("HoR ► Herrscher of the Rimestar ► 47952",
    "Gepard ► Acheron, Cyrene - 40000 pts", "King : Asat Pramad ► ... - 0 Cycle")."""
    out = []
    for block in card:
        if block.startswith("#") or "http" in block:
            continue
        for line in block.split("\n"):
            line = CHAP_TIME.sub("", line.strip())
            team = re.match(r"(?i)team\s*\d+\s*:\s*", line)
            if team:
                line = line[team.end():]
            elif "►" not in line and "|" not in line:
                continue
            for piece in re.split(r"[►|,]", line):
                p = re.sub(r"\s+-\s+.*$", "", piece).strip()   # "- 40000 pts", "- 0 Cycle"
                p = re.sub(r"(?i)^king\s*:\s*", "", p)
                p = re.sub(r"^\d+\s+", "", p)                   # "22 Acheron" (Eidolon + Superimposition)
                p = RANK.sub("", p).strip()
                if not p or p.strip(".") == "" or re.fullmatch(r"[\d\s.,]+", p) \
                        or re.fullmatch(r"(?i)knight\s*\d*", p):
                    continue
                out.append(p)
    return out


def video_tags(card: list[str], clips, cfg: dict, parts: list[str], values: dict) -> list[str]:
    """The video's YouTube tags, most important first kept when over YouTube's 500 characters:
      1. the preset's "tags" ({1} {version} {king}... filled in; one whose placeholder has no value is
         dropped) and its "mode_tags" for the card name's first part (Pure Fiction_Starward -> "Pure Fiction, PF")
      2. each character / boss of the video (card's team and fight lines, character cards): its first name
      3. their other names (Template Generator label / key, "tag_names" of the game's gamedata.json + yours)."""
    game = cfg.get("tags_game") or cfg.get("game", "HSR")
    try:
        from . import gamedata
        aliases = gamedata.aliases(game)
    except Exception:
        aliases = {}
    names = TagNames(tg_data(cfg), game, (cfg.get("tag_names") or {}).get(game, {}), aliases)
    items: list[tuple[str, int]] = []

    def entity(phrase: str, prio: int):
        tags, whole = names.find(phrase)
        if not tags:
            items.append((phrase, prio))
            return
        if not whole:
            items.append((phrase, prio))
        items.append((tags[0], prio if whole else prio + 1))
        items.extend((t, prio + 1) for t in tags[1:])

    for t in split_tags(cfg.get("tags")):
        filled = fill(t, parts, values).strip()
        if not filled or TOKEN.search(filled):
            continue
        if TOKEN.fullmatch(t.strip()) and "," in filled:     # a list value ({knights}): each one a tag of its own
            items += [(x, 0) for x in split_tags(filled)]
            continue
        if TOKEN.search(t):      # a value (boss of the card name, the King...): may be a known name
            entity(filled, 0)
        else:
            items.append((filled, 0))
    modes = cfg.get("mode_tags") or {}
    first = parts[0].lower() if parts else ""
    items += [(t, 0) for t in split_tags(next((v for k, v in modes.items() if k.lower() == first),
                                              modes.get("*", "")))]
    phrases = card_phrases(card)
    if cfg.get("team_size"):
        phrases += [n for n, _ in card_characters(clips, cfg)]
    for p in phrases:
        entity(p, 1)

    seen, uniq = set(), []
    for t, prio in items:
        t = re.sub(r"[<>]", "", t).strip()[:100]
        if t and t.lower() not in seen:
            seen.add(t.lower())
            uniq.append((t, prio))
    keep: set[int] = set()
    for prio in (0, 1, 2):
        for i, (t, p) in enumerate(uniq):
            if p == prio and yt_len([uniq[j][0] for j in keep] + [t]) <= TAGS_LIMIT:
                keep.add(i)
    return [t for i, (t, _) in enumerate(uniq) if i in keep]


def build(clips, card_path: str | None, cfg: dict, values: dict, music: list[str] | None = None,
          preset: str | None = None) -> str:
    """clips: the planned clips (engine.plan) in video order; cfg: the preset's "description" block;
    music: the project's music files (each song gets its YouTube link, looked up online).
    With "phases": true in cfg, content clips get one line per phase (from the preset's study library).
    The video's YouTube tags come last, after the TAGS line."""
    title, card, parts, tvals = compose(clips, card_path, cfg, values, music_urls(music), preset)
    text = clean_text("\n\n".join([title] + card) + "\n")
    tags = video_tags(card, clips, cfg, parts, tvals)
    if tags:
        text += f"\n{TAGS_LINE}\n{','.join(tags)}\n"
    return text


def tags_text(clips, card_path: str | None, cfg: dict, values: dict, preset: str | None = None) -> str:
    """The video's YouTube tags only, comma-separated (no online look-up)."""
    _, card, parts, tvals = compose(clips, card_path, cfg, values, [], preset)
    return ",".join(video_tags(card, clips, cfg, parts, tvals))


def compose(clips, card_path: str | None, cfg: dict, values: dict, urls: list[str],
            preset: str | None = None) -> tuple[str, list[str], list[str], dict]:
    """(title lines, the card's blocks with our links / timecodes / teams, card name parts,
    the values for the templates)."""
    parts = card_parts(card_path)

    lines, t, n = [], 0.0, 0
    first = {}   # section -> start of its first clip
    phased = False
    for c in clips:
        first.setdefault(c.section, t)
        if c.section == "content" and cfg.get("phases") and preset and not c.info.is_image:
            from .phases import phases_for_video   # numpy: only loaded when a preset uses phases
            pl = phase_lines(c, t, phases_for_video(c.path, preset) or [])
            if pl and cfg.get("lone_phase"):
                # one phase only ("Phase 1", maybe with Mobs / Transition): the boss's name says more
                from .phases import phase_number
                if len({lab for _, lab in pl if phase_number(lab)}) == 1:
                    lone = fill(cfg["lone_phase"], parts, values)
                    pl = [(at, lone if phase_number(lab) else lab) for at, lab in pl]
            if pl:
                lines.extend(pl)
                phased = True
                t += c.out_len
                continue
        if c.section == "content" and cfg.get("each_content", False):
            n += 1
            pair = " ".join(parts[2 * n - 2:2 * n]) if len(parts) >= 2 * n else Path(c.path).stem
            label = fill(cfg.get("content", "{pair}"), parts,
                         {**values, "pair": pair, "clip": Path(c.path).stem, "n": n})
            lines.append((t, label))
        t += c.out_len

    if "intro" in first or "card" in first:
        lines.append((min(first.get("intro", t), first.get("card", t)), cfg.get("intro", "Intro+card")))
    if "content" in first and not cfg.get("each_content", False) and not phased:
        lines.append((first["content"], fill(cfg.get("content", "Content"), parts, values)))
    if "characters" in first:
        lines.append((first["characters"], fill(cfg.get("characters", "Characters"), parts, values)))
    if "outro" in first:
        lines.append((first["outro"], cfg.get("outro", "Outro")))
    lines.sort(key=lambda x: x[0])

    body = "\n".join(f"{timecode(at)} - {label}" for at, label in lines)
    card = card_blocks(card_path)

    links = []
    intro, outro = own_link(cfg, "intro_url"), own_link(cfg, "outro_url")
    if intro:
        links += ["Intro:", intro]
    if urls or links or outro:
        links += ["Music:"] + urls
    if outro:
        links += ["Outro:", outro]
    links = ["\n".join(links)] if links else []

    chap = next((i for i, b in enumerate(card) if is_chapters(b)), None)
    team_line = cfg.get("team_size") and len(card) >= 2 and not is_chapters(card[1]) \
        and "http" not in card[1] and not card[1].startswith("#")
    tline, tchap = (card[1] if team_line else ""), (card[chap] if chap is not None else "")
    if cfg.get("teams_by_difficulty") and cfg.get("team_size") and not values.get("difficulty"):
        # the difficulty played = the teams the character cards make (24 cards, 4 a team: 6 teams -> difficulty 4)
        cards = [c for c in clips if c.section == "characters"]
        got = difficulty_of(cfg, len(cards) // int(cfg["team_size"]))
        if got:
            values = {**values, "difficulty": got}
    tvals = all_values(cfg, values, card_path, parts, tline, tchap)
    title = title_line(cfg, values, card_path, tline, tchap)
    if chap is not None:
        # the card's own chapters (Memorial Arena, Starward, Anomaly): times filled in, no timecodes of ours
        card[chap] = fill_chapters(card[chap], clips, cfg)
        card[chap:chap] = links
    else:
        # ours go before the hashtags (the card's last block when it starts with #)
        at = len(card) - 1 if card and card[-1].startswith("#") else len(card)
        card[at:at] = links + [body]
    if cfg.get("team_size") and card and card[-1].startswith("#"):
        card[-1] = add_tags(card[-1], [t for _, t in card_characters(clips, cfg)])
    if team_line:
        # the Template Generator's team line under the header ("Khaslana | SW999 | Castorice")
        # becomes one line per team from the character cards: "32 Acheron | 01 Ashveil | ..."
        size = int(cfg["team_size"])
        names = team_names(clips, cfg)
        teams = [names[i:i + size] for i in range(0, len(names) - size + 1, size)]
        if teams:
            card[1] = "\n".join(" | ".join(t) for t in teams)

    head = "\n".join([title] + ([fill(cfg["subtitle"], parts, values)] if cfg.get("subtitle") else []))
    return head, card, parts, tvals


def write(output_video: str | Path, text: str) -> Path:
    """<video>.txt next to the video (SUPERSTRING.mp4 -> SUPERSTRING.txt)."""
    out = Path(output_video).with_suffix(".txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out
