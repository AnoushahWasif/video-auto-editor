"""vidcut: cut silences and filler words from talk recordings, with a review step before export."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from vidcut import __version__, isolate
from vidcut.audio import PROBE_TIMEOUT
from vidcut.probe import MediaError, MediaInfo, probe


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vidcut", description=__doc__)
    parser.add_argument("--version", action="version", version=f"vidcut {__version__}")
    commands = parser.add_subparsers(dest="command")

    p = commands.add_parser("probe", help="show a file's streams and check it against the caps")
    p.add_argument("file")
    p.add_argument("--json", action="store_true", help="print JSON instead of text")
    p.set_defaults(run=cmd_probe)

    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    try:
        return args.run(args)
    except MediaError as e:
        print(f"vidcut: {e}", file=sys.stderr)
        return 2
