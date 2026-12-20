"""Honkai Studio (Video Maker, BG Remover, Card Maker in one window) and Video Maker's command line.

  python main.py                         open Honkai Studio (the mode used last)
  python main.py --cutout [PICTURES…]    open it in BG Remover mode (with these pictures)
  python main.py --cards                 open it in Card Maker mode
  python main.py --musicvideo            open it in Music Video mode
  python main.py FOLDER [-o out.mp4]     render a recording folder without the window
  python main.py project.vmproj          render a saved project without the window
  python main.py --study [VIDEO]         open it in Phase Study mode (on this recording)
  python main.py --phases VIDEO [-p SUPERSTRING]   print the detected phases of a recording
  python main.py --reminders             new-round reminders without the window (started with Windows)
  python main.py --inbox [FOLDER]      Recordings window: sorts the recorder's clips, makes the project
  python main.py --identify FILE...      what each recording is: team clip / fight, boss, score, team
  python main.py --cycle-template VIDEO SECONDS DIGIT   teach the Anomaly "Cycles Used" badge a digit
"""
import argparse
import sys
from pathlib import Path

from studio import errorlog
errorlog.install()        # logs/honkai_studio.log + error boxes: under pythonw errors would vanish (a crash at start too)

from videomaker import description   # noqa: E402
from videomaker.engine import DEFAULT_SETTINGS, PresetBook, Project, Renderer, default_rules_path, output_for, plan, plan_music, scan_folder  # noqa: E402


def study_cli(argv):
    ap = argparse.ArgumentParser(description="Phase study.")
    ap.add_argument("--study", nargs="?", const="", metavar="VIDEO", help="open the study window")
    ap.add_argument("--phases", metavar="VIDEO", help="print the detected phases")
    ap.add_argument("-p", "--preset", default=None)
    ap.add_argument("-r", "--rules", default=str(default_rules_path()))
    a = ap.parse_args(argv)
    if a.phases:
        from videomaker import phases
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        book = PresetBook(a.rules)
        preset = a.preset or book.detect(Path(a.phases).parent) or next(
            (n for n in book.names if phases.phase_list(book.presets[n])), book.names[0])
        s = phases.scan(a.phases, lambda f, m: print(f"\r{m[:90]:90}", end="", flush=True))
        d = phases.detect(s, preset, [n for n, _ in phases.phase_list(book.presets[preset])])
        print(f"\n{preset}: {d.note}")
        for x in d.segments:
            print(f"  {phases.fmt_time(x.start, True):>7} - {phases.fmt_time(x.end, True):>7}  {x.label}")
        return
    from studio.shell import run   # the Phase Study page of Honkai Studio
    run("study", **{k: v for k, v in (("video", a.study), ("preset", a.preset)) if v})


def identify_cli(argv):
    """main.py --identify FILE... : what each recording is (team clip / fight, boss, score, team)."""
    import time
    from videomaker import identify
    from videomaker.musicpicker import UserConfig
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Identify recordings.")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--card", help="the card .txt (default: found by score in the card folder)")
    ap.add_argument("--no-cache", action="store_true")
    a = ap.parse_args(argv)
    card_folder = UserConfig().card_folder
    book = PresetBook(default_rules_path())
    dj = book.description(book.names[0])[0].get("descriptions_json")
    for f in a.files:
        t = time.time()
        i = identify.identify(f, a.card, card_folder, dj, use_cache=not a.no_cache)
        print(f"{Path(f).name:28} {i.kind:6} {i.summary()}   [{time.time() - t:.1f}s]")
        extra = [f"read boss '{i.boss_read}'" if i.boss_read else "", f"mode '{i.mode}'" if i.mode else "",
                 f"score from {i.score_from}" if i.score_from else "", f"card {Path(i.card).name}" if i.card else ""]
        print("    " + " · ".join(x for x in extra + i.notes if x))


def cli(argv):
    ap = argparse.ArgumentParser(description="Render a recording folder or a .vmproj project.")
    ap.add_argument("source", help="recording folder or .vmproj file")
    ap.add_argument("-p", "--preset", help="preset name (default: guessed from the folder name)")
    ap.add_argument("-o", "--output", help="output .mp4")
    ap.add_argument("-r", "--rules", default=str(default_rules_path()))
    ap.add_argument("--dry-run", action="store_true", help="only show how each clip will be cut")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # rule names use → etc.

    book = PresetBook(a.rules)
    src = Path(a.source)
    if src.is_dir():
        proj = scan_folder(src)
        proj.preset = a.preset or book.detect(src) or ""
        if not proj.card and proj.preset in book.presets and book.card_image(proj.preset):
            proj.card = [book.card_image(proj.preset)]
        proj.settings = {**DEFAULT_SETTINGS, **book.settings(proj.preset)} if proj.preset else dict(DEFAULT_SETTINGS)
        proj.settings["output"] = output_for(proj.preset, src.name)
    else:
        proj = Project.load(src)
        proj.preset = a.preset or proj.preset
    if proj.preset not in book.presets:
        sys.exit(f"Unknown preset {proj.preset!r}. Use --preset, one of: {', '.join(book.names)}")
    if a.output:
        proj.settings["output"] = a.output
    rules = book.ruleset(proj.preset)

    print(f"Preset: {proj.preset}")
    total = 0.0
    for c in plan(proj, rules):
        total += c.out_len
        print(f"  {c.section:8} {Path(c.path).name:40} {c.cut.rule_name:45} {c.cut.describe(c.info.duration)}")
    for c in plan_music(proj, rules):
        print(f"  {'music':8} {Path(c.path).name:40} {c.cut.rule_name:45} {c.cut.describe(c.info.duration)}")
    s = proj.settings
    if proj.music:
        print(f"  mix: music vol {s['music_volume']}, during {s['music_during']}, loop {s['music_loop']}, "
              f"duck {'on' if s['duck'] else 'off'}, loudness {s['loudness_lufs'] or 'off'} LUFS")
    print(f"Total: {total:.1f}s -> {proj.settings['output']}")
    cfg, values = book.description(proj.preset)
    desc = description.build(plan(proj, rules), proj.card[0] if proj.card else None, cfg, values, proj.music,
                             preset=proj.preset)
    print("\n" + desc)
    if a.dry_run:
        return

    def show(f, m):
        print(f"\r{f * 100:5.1f}%  {m[:70]:70}", end="", flush=True)

    Renderer(proj, rules, show).render(proj.settings["output"])
    print(f"\nDescription: {description.write(proj.settings['output'], desc)}")


if __name__ == "__main__":
    if len(sys.argv) == 1 or sys.argv[1] in ("--cutout", "--cards", "--video", "--musicvideo"):
        from studio.shell import run
        mode = {"--cutout": "cutout", "--cards": "cards", "--video": "video", "--musicvideo": "musicvideo"}.get(sys.argv[1] if len(sys.argv) > 1 else "", "")
        run(mode, **({"files": sys.argv[2:]} if mode == "cutout" and len(sys.argv) > 2 else {}))
    elif sys.argv[1] == "--reminders":
        from studio.watcher import run as watch
        watch()
    elif len(sys.argv) > 1 and sys.argv[1] == "--inbox":
        from videomaker.launcher import main as inbox_main
        inbox_main(sys.argv[2] if len(sys.argv) > 2 else None)
    elif len(sys.argv) > 1 and sys.argv[1] == "--cycle-template":
        from videomaker.identify import save_cycle_template
        print("saved", save_cycle_template(sys.argv[2], float(sys.argv[3]), int(sys.argv[4])))
    elif len(sys.argv) > 1 and sys.argv[1] == "--identify":
        identify_cli(sys.argv[2:])
    elif len(sys.argv) > 1 and sys.argv[1] in ("--study", "--phases"):
        study_cli(sys.argv[1:])
    else:
        cli(sys.argv[1:])
