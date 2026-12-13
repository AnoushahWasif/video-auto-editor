"""vidcut: cut silences and filler words from talk recordings, with a review step before export."""

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

from vidcut import __version__, cutlist, detect, isolate, llm, models, render, review, suggest, work
from vidcut.audio import PROBE_TIMEOUT
from vidcut.cards import CardError
from vidcut.cutlist import CutListError
from vidcut.models import ModelError
from vidcut.probe import MediaError, MediaInfo, probe
from vidcut.render import RenderError
from vidcut.suggest import SuggestError
from vidcut.transcribe import TranscriptError


def _describe(info: MediaInfo) -> str:
    a = info.audio
    lines = [
        f"file      {info.path.name}",
        f"format    {info.format}",
        f"duration  {info.duration:.2f} s",
        f"size      {info.size / 1_000_000:.1f} MB",
        f"audio     {a.codec}, {a.rate} Hz, {a.channels} channel(s)",
    ]
    if info.video:
        v = info.video
        fps = f", {v.fps:g} fps" if v.fps else ""
        lines.append(f"video     {v.codec}, {v.width}x{v.height}{fps}")
    else:
        lines.append("video     none")
    return "\n".join(lines)


def cmd_probe(args: argparse.Namespace) -> int:
    info = isolate.run(probe, Path(args.file), timeout=PROBE_TIMEOUT)
    if args.json:
        print(json.dumps(asdict(info), default=str, indent=2))
    else:
        print(_describe(info))
    return 0


def cmd_models_get(args: argparse.Namespace) -> int:
    folder = models.ensure(args.name)
    print(f"{args.name}: ready in {folder}")
    return 0


def _clock(seconds: float) -> str:
    m, s = divmod(seconds, 60)
    return f"{int(m):02d}:{s:05.2f}"


def cmd_transcribe(args: argparse.Namespace) -> int:
    started = time.monotonic()
    t, cached = work.get_transcript(Path(args.file), args.model)
    took = time.monotonic() - started
    for s in t.segments:
        print(f"[{_clock(s.start)} - {_clock(s.end)}] {s.text.strip()}")
    where = work.transcript_path(Path(args.file), args.model)
    how = "from cache" if cached else f"in {took:.1f} s for {t.duration:.1f} s of audio"
    print(f"\n{len(t.words)} words, model {t.model}, {how}\nsaved {where}", file=sys.stderr)
    return 0


def cmd_detect(args: argparse.Namespace) -> int:
    src = Path(args.file)
    t, _ = work.get_transcript(src, args.model)
    ranges = detect.find(work.get_audio(src), t.words)
    if args.json:
        print(json.dumps([asdict(r) for r in ranges], indent=2))
        return 0
    for r in ranges:
        print(f"{r.kind:<14} {_clock(r.start)} - {_clock(r.end)}  {r.reason}")
    cut = sum(r.length for r in ranges if r.kind != "filler-review")
    review = sum(1 for r in ranges if r.kind == "filler-review")
    print(
        f"\n{cut:.1f} s of {t.duration:.1f} s would be cut; {review} filler(s) left in for review",
        file=sys.stderr,
    )
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    src = Path(args.file)
    out = Path(args.output) if args.output else src.with_name(src.stem + ".cutlist.json")
    if out.exists() and not args.force:
        raise CutListError(
            f"{out} already exists and may hold your edits; use --force to replace it"
        )
    cl = work.plan(src, args.model)
    cutlist.save(cl, out)
    s = cutlist.summary(cl)
    print(
        f"wrote {out}\n"
        f"keeps {s['kept']:.1f} s of {s['duration']:.1f} s "
        f"({s['cut']:.1f} s cut, {s['joins']} joins); "
        f"{s['left_for_review']} filler(s) left for review. Not reviewed yet."
    )
    return 0


FROM_CUT_LIST = "transcript model (default: the one the cut list was planned from)"


def _model(given: str | None, cl: cutlist.CutList) -> str:
    """The transcript to use: the one asked for, else the one the cut list was planned from."""
    return given or cutlist.transcript_model(cl) or "small"


def cmd_suggest(args: argparse.Namespace) -> int:
    src = Path(args.file)
    cl_path = Path(args.cutlist) if args.cutlist else src.with_name(src.stem + ".cutlist.json")
    cl = cutlist.load(cl_path)
    if not cutlist.matches(cl, work.file_hash(src)):
        raise CutListError(f"{cl_path} was made for a different file than {src.name}")
    suggest.check_replace(cl, args.force)  # before the slow part, not after
    t, _ = work.get_transcript(src, _model(args.model, cl))
    started = time.monotonic()
    s = suggest.suggest(t, lambda p: llm.ask(p, args.llm))
    new = suggest.apply(cl, s, force=args.force)
    cutlist.save(new, cl_path)
    print(
        f"wrote {cl_path}: {len(new.chapters)} chapter(s) and {len(new.clips)} clip(s) suggested "
        f"by {args.llm} in {time.monotonic() - started:.0f} s, none accepted yet. "
        f"Review them with: vidcut review {src.name}"
    )
    for d in s.dropped:
        print(f"vidcut: dropped {d}", file=sys.stderr)
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    src = Path(args.file)
    cl_path = Path(args.cutlist) if args.cutlist else src.with_name(src.stem + ".cutlist.json")
    out = Path(args.output) if args.output else None
    model = _model(args.model, cutlist.load(cl_path))
    page, cl = review.run(src, cl_path, out, model, force=args.force)
    s = cutlist.summary(cl)
    print(
        f"wrote {page}\n"
        f"{len(cl.cuts)} cuts, {s['left_for_review']} filler(s) left for review. Open it in a "
        f"browser, switch cuts on or off, tick 'reviewed' and save the cut list."
    )
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    src = Path(args.file)
    cl_path = Path(args.cutlist) if args.cutlist else src.with_name(src.stem + ".cutlist.json")
    out = Path(args.output) if args.output else None
    words = None
    if args.srt:
        words = work.get_transcript(src, _model(args.model, cutlist.load(cl_path)))[0].words
    log = render.run(
        src, cl_path, out, force=args.force, title=args.title, subtitle=args.subtitle, words=words
    )
    s = log["sync"]
    card = ", after a title card" if log["card"] else ""
    print(
        f"wrote {log['output']['name']}: {log['kept']:.1f} s kept of "
        f"{log['source']['duration']:.1f} s, {log['segments']} segments{card}, "
        f"in {log['seconds']:.0f} s\n"
        f"log {log['output']['name']}.render.json"
    )
    if log["subtitles"]:
        print(f"subtitles {log['subtitles']['name']} ({log['subtitles']['cues']} cues)")
    for w in s["warnings"]:
        print(f"vidcut: warning: {w}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vidcut", description=__doc__)
    parser.add_argument("--version", action="version", version=f"vidcut {__version__}")
    commands = parser.add_subparsers(dest="command")

    p = commands.add_parser("probe", help="show a file's streams and check it against the caps")
    p.add_argument("file")
    p.add_argument("--json", action="store_true", help="print JSON instead of text")
    p.set_defaults(run=cmd_probe)

    m = commands.add_parser("models", help="download and check speech models")
    m_commands = m.add_subparsers(dest="models_command", required=True)
    g = m_commands.add_parser("get", help="download a model at its pinned revision and verify it")
    g.add_argument("name", choices=list(models.MODELS))
    g.set_defaults(run=cmd_models_get)

    t = commands.add_parser("transcribe", help="transcript with word timestamps (cached)")
    t.add_argument("file")
    t.add_argument("--model", default="small", choices=list(models.MODELS))
    t.set_defaults(run=cmd_transcribe)

    d = commands.add_parser("detect", help="silences and filler words to cut, with reasons")
    d.add_argument("file")
    d.add_argument("--model", default="small", choices=list(models.MODELS))
    d.add_argument("--json", action="store_true", help="print JSON instead of text")
    d.set_defaults(run=cmd_detect)

    pl = commands.add_parser("plan", help="write the cut list for a recording, to review")
    pl.add_argument("file")
    pl.add_argument("--model", default="small", choices=list(models.MODELS))
    pl.add_argument("-o", "--output", help="cut list path (default: next to the video)")
    pl.add_argument("--force", action="store_true", help="replace an existing cut list")
    pl.set_defaults(run=cmd_plan)

    sg = commands.add_parser("suggest", help="chapters and clips from a local model (Ollama)")
    sg.add_argument("file")
    sg.add_argument("cutlist", nargs="?", help="cut list path (default: next to the video)")
    sg.add_argument("--model", choices=list(models.MODELS), help=FROM_CUT_LIST)
    sg.add_argument("--llm", default=llm.DEFAULT_MODEL, help="Ollama model (default: %(default)s)")
    sg.add_argument("--force", action="store_true", help="replace accepted chapters and clips")
    sg.set_defaults(run=cmd_suggest)

    rv = commands.add_parser("review", help="write an HTML page to review the cut list in")
    rv.add_argument("file")
    rv.add_argument("cutlist", nargs="?", help="cut list path (default: next to the video)")
    rv.add_argument("-o", "--output", help="page path (default: NAME.review.html next to it)")
    rv.add_argument("--model", choices=list(models.MODELS), help=FROM_CUT_LIST)
    rv.add_argument(
        "--force", action="store_true", help="replace an existing file at the page path"
    )
    rv.set_defaults(run=cmd_review)

    r = commands.add_parser("render", help="render a reviewed cut list to a new file")
    r.add_argument("file")
    r.add_argument("cutlist", nargs="?", help="cut list path (default: next to the video)")
    r.add_argument("-o", "--output", help="output path (default: NAME.edited.mp4 next to it)")
    r.add_argument("--force", action="store_true", help="replace an existing output")
    r.add_argument("--title", help="put a 3 s title card in front (HyperFrames, needs Node)")
    r.add_argument("--subtitle", default="", help="smaller line under the title")
    r.add_argument("--srt", action="store_true", help="also write subtitles timed to the edit")
    r.add_argument("--model", choices=list(models.MODELS), help=FROM_CUT_LIST)
    r.set_defaults(run=cmd_render)

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        return args.run(args)
    except (
        MediaError, ModelError, TranscriptError, CutListError, RenderError, CardError,
        SuggestError,
    ) as e:  # fmt: skip
        print(f"vidcut: {e}", file=sys.stderr)
        return 2
