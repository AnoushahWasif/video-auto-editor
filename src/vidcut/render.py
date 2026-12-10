"""Render a reviewed cut list: trim the kept segments out of the source and join them.

ffmpeg comes from the imageio-ffmpeg wheel and runs as a child process with an argument list and
a time limit. Nothing from the cut list reaches ffmpeg as text: the filter graph is built from
numbers this module computes, formatted here.
"""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import imageio_ffmpeg

from vidcut.cutlist import CutList, CutListError, matches, segments
from vidcut.probe import FORMATS, MediaInfo

FADE = 0.01  # seconds of fade at each join; long enough to stop a click, too short to hear
MAX_SEGMENTS = 2000
OUTPUTS = {".mp4", ".mov", ".mkv", ".m4a", ".wav"}


class RenderError(RuntimeError):
    pass


@dataclass(frozen=True)
class Plan:
    segments: tuple[tuple[float, float], ...]
    video: bool

    @property
    def duration(self) -> float:
        return sum(e - s for s, e in self.segments)


def ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


def check(cl: CutList, sha256: str) -> None:
    """Render only what a person has looked at, and only for the file it was made from."""
    if not cl.reviewed:
        raise CutListError('cut list not reviewed yet: check it, then set "reviewed": true')
    if not matches(cl, sha256):
        raise CutListError("cut list was made for a different file (SHA-256 doesn't match)")


def snap(t: float, fps: float) -> float:
    return round(t * fps) / fps


def plan(cl: CutList, info: MediaInfo) -> Plan:
    """Kept segments, snapped to whole video frames.

    Video can only be cut on a frame and audio can be cut on any sample. Cutting both at the
    same unsnapped time makes each segment's audio a few ms longer or shorter than its video,
    and over dozens of joins that adds up to visible drift. Snapping both to frames keeps them
    equal.
    """
    if abs(cl.source.duration - info.duration) > 0.5:
        raise CutListError(
            f"cut list says the source is {cl.source.duration:.2f} s, the file is "
            f"{info.duration:.2f} s"
        )
    keep = segments(cl)
    fps = info.video.fps if info.video else None
    if fps:
        keep = [(snap(s, fps), snap(e, fps)) for s, e in keep]
        keep = [(s, e) for s, e in keep if e > s]
    if not keep:
        raise CutListError("the cut list cuts everything; nothing left to render")
    if len(keep) > MAX_SEGMENTS:
        raise CutListError(f"{len(keep)} segments; more than {MAX_SEGMENTS} is too many joins")
    return Plan(tuple(keep), info.video is not None)


def _n(x: float) -> str:
    return f"{float(x):.6f}"


def filter_graph(p: Plan) -> str:
    parts, labels = [], []
    for i, (s, e) in enumerate(p.segments):
        fade = min(FADE, (e - s) / 4)
        if p.video:
            parts.append(f"[0:v]trim=start={_n(s)}:end={_n(e)},setpts=PTS-STARTPTS[v{i}]")
            labels.append(f"[v{i}]")
        parts.append(
            f"[0:a]atrim=start={_n(s)}:end={_n(e)},asetpts=PTS-STARTPTS,"
            f"afade=t=in:d={_n(fade)},afade=t=out:st={_n(e - s - fade)}:d={_n(fade)}[a{i}]"
        )
        labels.append(f"[a{i}]")
    # concat takes each segment's streams in turn ([v0][a0][v1][a1]...) and outputs video first
    outs = "[outv][outa]" if p.video else "[outa]"
    parts.append(f"{''.join(labels)}concat=n={len(p.segments)}:v={int(p.video)}:a=1{outs}")
    return ";\n".join(parts)


def command(src: Path, out: Path, p: Plan, graph_file: Path) -> list[str]:
    ext = out.suffix.lower()
    if ext not in OUTPUTS:
        raise RenderError(f"{out.name}: output must be one of {sorted(OUTPUTS)}")
    if p.video and ext in {".m4a", ".wav"}:
        raise RenderError(f"{out.name}: the source has video; write .mp4, .mov or .mkv")
    args = [
        ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
        # the same allow-lists as probing: plain files, known containers, no playlists
        "-protocol_whitelist", "file", "-format_whitelist", FORMATS,
        "-i", str(src.resolve()),
        "-/filter_complex", str(graph_file),
    ]  # fmt: skip
    if p.video:
        args += ["-map", "[outv]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
        args += ["-pix_fmt", "yuv420p"]
    args += ["-map", "[outa]"]
    args += ["-c:a", "pcm_s16le"] if ext == ".wav" else ["-c:a", "aac", "-b:a", "192k"]
    if ext in {".mp4", ".mov", ".m4a"}:
        args += ["-movflags", "+faststart"]
    return [*args, str(out.resolve())]


def render(src: Path, out: Path, p: Plan, timeout: float | None = None) -> None:
    """Write the joined segments to out. Writes a .part file first and renames it when done."""
    part = out.with_name(f"{out.stem}.part{out.suffix}")
    graph_file = out.with_name(f"{out.stem}.filter.txt")
    graph_file.write_text(filter_graph(p), encoding="utf-8")
    limit = timeout if timeout is not None else 120 + 4 * p.duration
    try:
        done = subprocess.run(
            command(src, part, p, graph_file), capture_output=True, text=True, timeout=limit
        )
    except subprocess.TimeoutExpired as e:
        part.unlink(missing_ok=True)
        raise RenderError(f"ffmpeg gave up after {limit:.0f} s") from e
    finally:
        graph_file.unlink(missing_ok=True)
    if done.returncode != 0:
        part.unlink(missing_ok=True)
        last = (done.stderr.strip().splitlines() or ["no message"])[-1]
        raise RenderError(f"ffmpeg failed (exit {done.returncode}): {last[:300]}")
    os.replace(part, out)
