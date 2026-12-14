"""Render a reviewed cut list: trim the kept segments out of the source and join them.

ffmpeg comes from the imageio-ffmpeg wheel and runs as a child process with an argument list and
a time limit. Nothing from the cut list reaches ffmpeg as text: the filter graph is built from
numbers this module computes, formatted here.
"""

import functools
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import imageio_ffmpeg

from vidcut import __version__, cards, cutlist, encode, isolate, subtitles
from vidcut.audio import PROBE_TIMEOUT
from vidcut.cutlist import Chapter, CutList, CutListError, matches, segments
from vidcut.probe import FORMATS, MediaInfo, open_media, probe
from vidcut.transcribe import Word
from vidcut.work import file_hash

CHUNK = 20  # segments per ffmpeg run; see chunks()
FADE = 0.01  # seconds of fade at each join; long enough to stop a click, too short to hear
MAX_SEGMENTS = 2000
OUTPUTS = {".mp4", ".mov", ".mkv", ".m4a", ".wav"}
SYNC_SLACK = 0.05  # seconds allowed on top of one video frame (encoder padding at the ends)


class RenderError(RuntimeError):
    pass


@dataclass(frozen=True)
class Plan:
    segments: tuple[tuple[float, float], ...]
    video: bool
    fps: float | None = None
    offset: float = 0.0  # where a chunk starts in the source

    @property
    def duration(self) -> float:
        return sum(e - s for s, e in self.segments)


def ffmpeg() -> str:
    return imageio_ffmpeg.get_ffmpeg_exe()


@functools.cache
def ffmpeg_version() -> str:
    done = subprocess.run([ffmpeg(), "-version"], capture_output=True, text=True, timeout=30)
    return (done.stdout.splitlines() or ["unknown"])[0]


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

    Video can only be cut on a frame and audio can be cut on any sample. Cut both at an
    unsnapped time and each segment's picture starts up to a frame away from its sound; ffmpeg's
    concat then holds a frame to cover the gap, which shows as a stutter at the join. Snapping
    both to frames cuts them at the same instant.
    """
    if abs(cl.source.duration - info.duration) > 0.5:
        raise CutListError(
            f"cut list says the source is {cl.source.duration:.2f} s, the file is "
            f"{info.duration:.2f} s"
        )
    if info.video and info.video.sar not in (None, 1.0):
        # every piece is marked square so a title card can join by stream copy
        raise RenderError(
            f"non-square pixels (aspect {info.video.sar:.3f}) aren't supported; "
            "convert the video to square pixels first"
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
    return Plan(tuple(keep), info.video is not None, fps)


def _n(x: float) -> str:
    return f"{float(x):.6f}"


def filter_graph(p: Plan) -> str:
    parts, labels = [], []
    for i, (s, e) in enumerate(p.segments):
        fade = min(FADE, (e - s) / 4)
        if p.video:
            parts.append(f"[0:v]trim=start={_n(s)}:end={_n(e)},setpts=PTS-STARTPTS,setsar=1[v{i}]")
            labels.append(f"[v{i}]")
        # apad: where the source has no sound (its audio stops before its video), fill with
        # silence so every segment's audio is exactly as long as its video
        parts.append(
            f"[0:a]atrim=start={_n(s)}:end={_n(e)},asetpts=PTS-STARTPTS,"
            f"apad=whole_dur={_n(e - s)},"
            f"afade=t=in:d={_n(fade)},afade=t=out:st={_n(e - s - fade)}:d={_n(fade)}[a{i}]"
        )
        labels.append(f"[a{i}]")
    # concat takes each segment's streams in turn ([v0][a0][v1][a1]...) and outputs video first
    outs = "[outv][outa]" if p.video else "[outa]"
    parts.append(f"{''.join(labels)}concat=n={len(p.segments)}:v={int(p.video)}:a=1{outs}")
    return ";\n".join(parts)


def check_output(out: Path, p: Plan) -> None:
    ext = out.suffix.lower()
    if ext not in OUTPUTS:
        raise RenderError(f"{out.name}: output must be one of {sorted(OUTPUTS)}")
    if p.video and ext in {".m4a", ".wav"}:
        raise RenderError(f"{out.name}: the source has video; write .mp4, .mov or .mkv")


def chunks(p: Plan, size: int | None = None) -> list[Plan]:
    """Groups of up to CHUNK segments, with times relative to the group's first segment.

    Every segment in a graph sees every decoded frame, so one graph for all segments costs
    segments x length: 423 segments of a 3.5 minute 720p video took 709 s, 58 took 37 s.
    In groups, each frame only reaches its own group's segments.
    """
    size = size or CHUNK
    groups = [p.segments[i : i + size] for i in range(0, len(p.segments), size)]
    return [
        Plan(tuple((s - g[0][0], e - g[0][0]) for s, e in g), p.video, p.fps, offset=g[0][0])
        for g in groups
    ]


def _head() -> list[str]:
    return [ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]


def piece_command(src: Path, c: Plan, graph_file: Path, out: Path) -> list[str]:
    """One chunk: seek to its start, trim and join its segments, lossless audio."""
    span = c.segments[-1][1]
    args = [
        *_head(),
        # the same allow-lists as probing: plain files, known containers, no playlists
        "-protocol_whitelist", "file", "-format_whitelist", FORMATS,
        "-ss", _n(c.offset), "-t", _n(span), "-i", str(src.resolve()),
        "-/filter_complex", str(graph_file),
    ]  # fmt: skip
    if c.video:
        args += ["-map", "[outv]", *encode.VIDEO]
    return [*args, "-map", "[outa]", "-c:a", "pcm_s16le", str(out.resolve())]


CHAPTER_CONTAINERS = {".mp4", ".mov", ".m4a", ".mkv"}
MIN_CHAPTER = 1.0  # seconds; chapters the cuts squeeze closer than this are dropped


def _meta(text: str) -> str:
    # ffmetadata gives these a meaning; a backslash makes them plain text
    return re.sub(r"([=;#\\\n])", r"\\\1", text)


def chapter_file(chapters: tuple[Chapter, ...], p: Plan, offset: float = 0.0) -> str | None:
    """ffmetadata for the accepted chapters on the edit's timeline, or None if there are none.

    The first chapter starts at 0, so a title card in front belongs to it.
    """
    t = subtitles.Timeline(p.segments, offset)
    marks: list[tuple[float, str]] = []
    for c in sorted((c for c in chapters if c.accepted), key=lambda c: c.start):
        at = 0.0 if not marks else t.edit_time(c.start)
        if at is None or (marks and at - marks[-1][0] < MIN_CHAPTER) or at > t.end - MIN_CHAPTER:
            continue
        marks.append((at, c.title))
    if not marks:
        return None
    ends = [m[0] for m in marks[1:]] + [t.end]
    body = "".join(
        f"[CHAPTER]\nTIMEBASE=1/1000\nSTART={round(s * 1000)}\nEND={round(e * 1000)}\n"
        f"title={_meta(title)}\n"
        for (s, title), e in zip(marks, ends, strict=True)
    )
    return ";FFMETADATA1\n" + body


def join_command(list_file: Path, out: Path, p: Plan, chapters: Path | None = None) -> list[str]:
    """All chunks into the output: video copied as is, audio encoded once."""
    ext = out.suffix.lower()
    args = [
        *_head(),
        # the list is written by render() and names only its own chunk files
        "-protocol_whitelist", "file", "-f", "concat", "-safe", "1", "-i", str(list_file),
    ]  # fmt: skip
    if chapters is not None:
        args += ["-protocol_whitelist", "file", "-f", "ffmetadata", "-i", str(chapters)]
        args += ["-map_chapters", "1"]
    if p.video:
        args += ["-map", "0:v", "-c:v", "copy"]
    args += ["-map", "0:a"]
    args += ["-c:a", "pcm_s16le"] if ext == ".wav" else ["-c:a", "aac", "-b:a", "192k"]
    if ext in {".mp4", ".mov", ".m4a"}:
        args += ["-movflags", "+faststart"]
    return [*args, str(out.resolve())]


def measure(path: Path) -> dict[str, float]:
    """Seconds of the first audio and video stream, and the video frame count.

    Read from packet times; nothing is decoded.
    """
    found: dict[str, float] = {}
    with open_media(path) as f:
        kinds = {s.index: s.type for s in (*f.streams.audio[:1], *f.streams.video[:1])}
        for packet in f.demux():
            kind = kinds.get(packet.stream.index)
            if kind is None or packet.pts is None:
                continue
            end = float((packet.pts + (packet.duration or 0)) * packet.time_base)
            found[kind] = max(found.get(kind, 0.0), end)
            if kind == "video":
                found["frames"] = found.get("frames", 0) + 1
    return found


def sync(path: Path, p: Plan, extra: float = 0.0) -> dict:
    """Compare the rendered streams with each other and with the plan.

    Lengths alone don't show a cut between frames: concat holds a frame to cover it and the
    lengths still match. A steady frame rate does show it, as fewer frames than the length needs.
    That is only a warning: a phone's variable frame rate gives the same count without any fault.
    extra is the length of anything joined in front of the edit, such as a title card.
    """
    planned = p.duration + extra
    found = measure(path)
    audio, video = found.get("audio"), found.get("video")
    allowed = (1 / p.fps if p.fps else 0) + SYNC_SLACK
    problems, warnings = [], []
    frames = int(found["frames"]) if "frames" in found else None
    if p.fps and frames is not None:
        needed = round(planned * p.fps)
        if abs(frames - needed) > 1:
            warnings.append(f"{frames} video frames where {needed} fit: some held or skipped")
    if audio is None:
        problems.append("no audio in the output")
    elif abs(audio - planned) > allowed:
        problems.append(f"audio is {audio:.3f} s, the plan is {planned:.3f} s")
    if p.video:
        if video is None:
            problems.append("no video in the output")
        elif audio is not None and abs(video - audio) > allowed:
            problems.append(f"video is {video:.3f} s, audio is {audio:.3f} s")
    return {
        "planned": round(planned, 3),
        "audio": None if audio is None else round(audio, 3),
        "video": None if video is None else round(video, 3),
        "frames": frames,
        "allowed": round(allowed, 3),
        "problems": problems,
        "warnings": warnings,
    }


def _ffmpeg(args: list[str], deadline: float, limit: float) -> None:
    left = deadline - time.monotonic()
    if left <= 0:
        raise RenderError(f"ffmpeg gave up after {limit:.0f} s")
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=left)
    except subprocess.TimeoutExpired as e:
        raise RenderError(f"ffmpeg gave up after {limit:.0f} s") from e
    if done.returncode != 0:
        last = (done.stderr.strip().splitlines() or ["no message"])[-1]
        raise RenderError(f"ffmpeg failed (exit {done.returncode}): {last[:300]}")


def render(
    src: Path,
    out: Path,
    p: Plan,
    timeout: float | None = None,
    intro: Path | None = None,
    chapters: tuple[Chapter, ...] = (),
) -> dict:
    """Write the joined segments to out and return the sync check.

    Chunks and the joined file go into a temporary folder next to out; out appears only once
    ffmpeg has finished and the audio and video lengths check out. intro is a card already in
    the edit's format (see cards.render_card), joined in front.
    """
    check_output(out, p)
    limit = timeout if timeout is not None else 120 + 4 * p.duration
    deadline = time.monotonic() + limit
    with tempfile.TemporaryDirectory(
        dir=out.parent, prefix=f".{out.stem}-", ignore_cleanup_errors=True
    ) as tmp:
        folder = Path(tmp)
        names, extra = [], 0.0
        if intro:
            shutil.copyfile(intro, folder / "intro.mkv")
            names.append("intro.mkv")
            extra = measure(intro).get("video", 0.0)
        for k, c in enumerate(chunks(p)):
            graph_file = folder / f"{k:05d}.txt"
            graph_file.write_text(filter_graph(c), encoding="utf-8")
            names.append(f"{k:05d}.mkv")
            _ffmpeg(piece_command(src, c, graph_file, folder / names[-1]), deadline, limit)
        list_file = folder / "join.txt"
        list_file.write_text("".join(f"file '{n}'\n" for n in names), encoding="utf-8")
        joined = folder / f"joined{out.suffix}"
        meta, text = None, None
        if out.suffix.lower() in CHAPTER_CONTAINERS:
            text = chapter_file(chapters, p, extra)
        if text:
            meta = folder / "chapters.txt"
            meta.write_text(text, encoding="utf-8", newline="\n")
        _ffmpeg(join_command(list_file, joined, p, meta), deadline, limit)

        checked = sync(joined, p, extra)
        if checked["problems"]:
            raise RenderError("out of sync: " + "; ".join(checked["problems"]))
        checked["chapters"] = text.count("[CHAPTER]") if text else 0
        os.replace(joined, out)
    return checked


def default_output(src: Path, p: Plan) -> Path:
    ext = src.suffix.lower()
    if p.video:
        ext = ext if ext in {".mp4", ".mov", ".mkv"} else ".mp4"
    else:
        ext = ext if ext in {".wav", ".m4a"} else ".m4a"
    return src.with_name(f"{src.stem}.edited{ext}")


def run(
    src: Path,
    cut_list: Path,
    out: Path | None = None,
    force: bool = False,
    timeout: float | None = None,
    title: str | None = None,
    subtitle: str = "",
    words: list[Word] | None = None,
) -> dict:
    """Check, plan, render and sync-check, then write a render log next to the output.

    With a title, a HyperFrames title card in the edit's format goes in front. With the
    transcript's words, an SRT file timed to the edit is written next to it.
    """
    started = time.monotonic()
    cl = cutlist.load(cut_list)
    sha = file_hash(src)
    check(cl, sha)
    info = isolate.run(probe, src, timeout=PROBE_TIMEOUT)
    p = plan(cl, info)
    out = out or default_output(src, p)
    if not out.parent.is_dir():
        raise RenderError(f"{out.parent}: no such folder")
    if out.resolve() in {src.resolve(), cut_list.resolve()}:
        raise RenderError(f"{out.name}: won't write over the source or the cut list")
    if out.exists() and not force:
        raise RenderError(f"{out} already exists; use --force to replace it")
    srt_path = out.with_suffix(".srt") if words is not None else None
    if srt_path and srt_path.exists() and not force:
        raise RenderError(f"{srt_path} already exists; use --force to replace it")
    if title is not None and not (p.video and p.fps and info.video):
        raise RenderError("title cards need a source with video at a known frame rate")

    card = None
    with tempfile.TemporaryDirectory(
        dir=out.parent, prefix=f".{out.stem}-card-", ignore_cleanup_errors=True
    ) as tmp:
        intro = None
        if title is not None:
            intro = Path(tmp) / "card.mkv"
            v, a = info.video, info.audio
            fmt = cards.Format(v.width, v.height, p.fps, a.rate, a.channels, v.color)
            made = cards.render_card(title, intro, fmt, subtitle)
            card = {"title": title.strip(), "subtitle": subtitle.strip(), **made}
        checked = render(src, out, p, timeout, intro, cl.chapters)
    chapters_written = checked.pop("chapters", 0)
    subs = None
    if srt_path is not None:
        # the card's measured length, which the sync check already used
        offset = max(checked["planned"] - p.duration, 0.0)
        cues = subtitles.write(srt_path, words, cl, p.segments, offset)
        subs = {"name": srt_path.name, "cues": cues, "offset": round(offset, 3)}
    log = {
        "vidcut": __version__,
        "ffmpeg": ffmpeg_version(),
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "seconds": round(time.monotonic() - started, 1),
        "source": {"name": src.name, "sha256": sha, "duration": info.duration},
        "cut_list": {
            "name": cut_list.name,
            "sha256": file_hash(cut_list),
            "cuts": sum(1 for c in cl.cuts if c.action == "cut"),
            "kept_for_review": sum(1 for c in cl.cuts if c.action == "keep"),
            "transcript": cl.transcript,
        },
        "segments": len(p.segments),
        "kept": round(p.duration, 3),
        "output": {"name": out.name, "sha256": file_hash(out)},
        "card": card,
        "chapters": chapters_written,
        "subtitles": subs,
        "sync": checked,
    }
    log_path = out.with_name(f"{out.name}.render.json")
    log_path.write_text(json.dumps(log, indent=2) + "\n", encoding="utf-8", newline="\n")
    return log
