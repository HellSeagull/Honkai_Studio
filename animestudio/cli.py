"""Thin wrapper around AnimeStudio.CLI.exe (picture export and AssetMap builds for BH3 / SR).

Only flags the CLI defines are used (see the fork's FORK.md, "Using the CLI"). The exe is installed
on first use by install.ensure_installed().
"""
from __future__ import annotations

import os
import re
import subprocess
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Sequence

from .install import ensure_installed

PACKAGE = Path(__file__).resolve().parent
FILTERS = PACKAGE / "filters"
PICTURE_TYPES = ("Texture2D", "Sprite")
MAP_TYPES = {".xml": "XML", ".map": "MessagePack", ".json": "JSON"}
# Folder of each game's extraction inside an extraction root, as tools/library/build_library.py expects it
LIBRARY_TARGETS = {"BH3": "bh3_target", "SR": "sr_target"}
# The CLI exits with code 0 even when it fails (bad game, bad option, unhandled exception), so its output
# is checked for these lines too. "[Error] ..." log lines are not fatal (e.g. "skipping") and don't count.
FAILURE = re.compile(r"^(Invalid game|Option '.*' is required|Required argument missing|Unrecognized command"
                     r"|Cannot parse argument|System\.[\w.]*(Exception|Error)\b|Unhandled exception)", re.I)


class _FailureScan:
    """Finds the first FAILURE line. An exception line right after an "[Error] ..." log line is the detail of
    that logged, non-fatal error (e.g. "Error while reading file X" then "System.IO.InvalidDataException: ...":
    the CLI skips that file and goes on), so it doesn't count."""

    def __init__(self):
        self.failure = ""
        self._after_error = False
        self._tail = deque(maxlen=20)       # last lines of the output
        self._before_help = deque(maxlen=20)  # last lines before a help block
        self._in_help = False

    def summary(self) -> str:
        """Last lines of the output, cut at the help text a parse error is followed by (the reason comes
        before it), led by the FAILURE line when that is not among them."""
        lines = list(self._before_help or self._tail)
        if self.failure and self.failure not in (l.strip() for l in lines):
            lines.insert(0, self.failure)
        return "\n".join(lines)

    def feed(self, line: str) -> None:
        if line.strip():
            self._tail.append(line)
            if line.strip() == "Description:" or line.startswith("Usage:"):
                self._in_help = True
            if not self._in_help:
                self._before_help.append(line)
        line = line.strip()
        if not line:
            return
        if not self.failure and FAILURE.match(line) and not self._after_error:
            self.failure = line
        self._after_error = line.startswith("[Error]")


class Cancelled(RuntimeError):
    """run() was stopped by its stop() callback (the CLI process was killed)."""


class CliError(RuntimeError):
    """AnimeStudio.CLI.exe failed (non-zero exit code, or a failure line in its output)."""

    def __init__(self, result: "CliResult"):
        tail = result.summary
        if not tail:
            scan = _FailureScan()
            for l in result.output.splitlines():
                scan.feed(l)
            tail = scan.summary()
        why = f"exit code {result.returncode}" + (f", {result.failure}" if result.failure else "")
        super().__init__(f"AnimeStudio CLI failed ({why}): {' '.join(result.args)}\n{tail}")
        self.result = result


@dataclass
class CliResult:
    args: list[str]
    returncode: int
    output: str          # stdout + stderr (empty when on_line streamed it)
    failure: str = ""    # first output line that means the run failed (the exit code alone is not reliable)
    summary: str = ""    # the lines that say why it failed (kept while streaming, when output is empty)

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.failure


def run(args: Sequence[str], *, check: bool = True, on_line: Callable[[str], None] | None = None,
        timeout: float | None = None, env: dict | None = None,
        stop: Callable[[], bool] | None = None) -> CliResult:
    """Run the CLI with a list of arguments (no shell).

    on_line(line) receives each output line as it comes instead of collecting it (full scans log a lot).
    Raises CliError when check is True and the run failed: a non-zero exit code or a FAILURE line in the
    output (the CLI itself returns 0 on most errors).
    stop() (only with on_line) is asked after each line: when it returns True the CLI is killed and
    Cancelled is raised.
    """
    exe = ensure_installed()
    cmd = [str(exe), *map(str, args)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    full_env = {**os.environ, **env} if env else None
    if on_line is None:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                           encoding="utf-8", errors="replace", timeout=timeout, env=full_env,
                           creationflags=flags)
        out = p.stdout or ""
        scan = _FailureScan()
        for l in out.splitlines():
            scan.feed(l)
        result = CliResult(cmd, p.returncode, out, scan.failure, scan.summary())
    else:
        scan = _FailureScan()
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              encoding="utf-8", errors="replace", env=full_env, creationflags=flags) as p:
            for line in p.stdout:
                if stop is not None and stop():
                    p.kill()
                    raise Cancelled("AnimeStudio CLI stopped")
                line = line.rstrip("\r\n")
                scan.feed(line)
                on_line(line)
            p.wait(timeout)
        result = CliResult(cmd, p.returncode, "", scan.failure, scan.summary())
    if check and not result.ok:
        raise CliError(result)
    return result


def help_text() -> str:
    """The CLI's --help output."""
    return run(["--help"]).output


def filter_file(game: str) -> Path:
    """The bundled --containers filter of a game (filters/bh3_pictures.txt, filters/sr_pictures.txt)."""
    path = FILTERS / f"{game.lower()}_pictures.txt"
    if not path.is_file():
        raise FileNotFoundError(f"No picture filter for game {game!r} in {FILTERS}")
    return path


def _filters(types: Iterable[str] | None, names, containers) -> list[str]:
    out: list[str] = []
    if types:
        out += ["--types", *types]
    for flag, values in (("--names", names), ("--containers", containers)):
        if values:
            out += [flag, *([values] if isinstance(values, (str, Path)) else values)]
    return [str(a) for a in out]


def _need(path: str | Path, what: str) -> None:
    if not Path(path).exists():
        raise FileNotFoundError(f"{what} not found: {path}")


def _map_type(map_path: str | Path, map_type: str | None) -> str:
    if map_type:
        return map_type
    try:
        return MAP_TYPES[Path(map_path).suffix.lower()]
    except KeyError:
        raise ValueError(f"Cannot tell the map type of {map_path}: pass map_type (XML, MessagePack)") from None


def build_asset_map(input_path: str | Path, output_dir: str | Path, game: str, *, map_name: str,
                    map_type: str = "XML", types: Iterable[str] | None = PICTURE_TYPES,
                    names=None, containers=None, **run_kw) -> Path:
    """Write an AssetMap of the bundles in input_path to output_dir and return its path.

    Use XML or MessagePack to load it back later (a JSON map cannot be loaded).
    """
    _need(input_path, "Bundle file or folder")
    args = [input_path, output_dir, "--game", game, "--map_op", "AssetMap", "--map_type", map_type,
            "--map_name", map_name, *_filters(types, names, containers)]
    run(args, **run_kw)
    ext = {"XML": ".xml", "JSON": ".json", "MessagePack": ".map"}.get(map_type, "")
    return Path(output_dir) / f"{map_name}{ext}"


def export_pictures(input_path: str | Path, output_dir: str | Path, game: str, *,
                    types: Iterable[str] = PICTURE_TYPES, containers=None, names=None,
                    group_assets: str = "ByContainer", map_path: str | Path | None = None,
                    map_type: str | None = None, silent: bool = False, **run_kw) -> CliResult:
    """Export Texture2D / Sprite as PNG from input_path (a bundle or a folder) into output_dir.

    containers / names: one regex, a list of regexes, or a filter file path (one regex per line).
    map_path: an XML or MessagePack AssetMap from build_asset_map; only the bundles it lists for the
    filters are opened (much faster; always use one for SR).
    """
    _need(input_path, "Bundle file or folder")
    args = [input_path, output_dir, "--game", game, "--group_assets", group_assets,
            *_filters(types, names, containers)]
    if map_path:
        _need(map_path, "AssetMap")
        args += ["--map_op", "Load,AssetMap", "--map_type", _map_type(map_path, map_type), "--map_name", map_path]
    if silent:
        args.append("--silent")
    return run(args, **run_kw)


def export_for_library(game: str, bundle_dir: str | Path, extraction_root: str | Path,
                       map_path: str | Path | None = None, **run_kw) -> Path:
    """Export a game's pictures with its bundled filter into <extraction_root>/<bh3|sr>_target,
    the layout tools/library/build_library.py reads. Returns that folder.
    Without map_path every bundle is opened (one pass; fine for BH3, slow for SR)."""
    target = Path(extraction_root) / LIBRARY_TARGETS[game]
    export_pictures(bundle_dir, target, game, containers=filter_file(game), map_path=map_path, **run_kw)
    return target
