"""The cut list: every proposed cut with its reason, and whether a person has reviewed it.

    {
      "format": 1,
      "source": {"name": "talk.mp4", "sha256": "…", "duration": 3612.4},
      "reviewed": false,
      "cuts": [
        {"id": "silence-1", "start": 12.3, "end": 13.9, "kind": "silence",
         "reason": "1.9 s below -48 dBFS", "action": "cut"},
        …
      ]
    }

Detection writes it, a person edits it (by hand or on the review page), render reads it. A cut
list is untrusted input when it's loaded: every field is checked, unknown keys are refused, and
nothing in it is a path or reaches ffmpeg as text.
"""

import json
import math
import os
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from vidcut.detect import Range

FORMAT = 1
KINDS = {"silence", "filler", "filler-review"}
ACTIONS = {"cut", "keep"}
MAX_CUTS = 50_000
MAX_REASON = 300
MAX_BYTES = 20 * 1024 * 1024
ID = re.compile(r"^[a-z-]{1,20}-[0-9]{1,6}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


class CutListError(ValueError):
    pass


@dataclass(frozen=True)
class Source:
    name: str
    sha256: str
    duration: float


@dataclass(frozen=True)
class Cut:
    id: str
    start: float
    end: float
    kind: str
    reason: str
    action: str


@dataclass(frozen=True)
class CutList:
    source: Source
    reviewed: bool
    cuts: tuple[Cut, ...]


def build(source: Source, ranges: list[Range]) -> CutList:
    """A fresh, unreviewed cut list. Fillers marked for review start as kept."""
    counts: Counter[str] = Counter()
    cuts = []
    for r in sorted(ranges, key=lambda r: (r.start, r.end)):
        counts[r.kind] += 1
        action = "keep" if r.kind == "filler-review" else "cut"
        cuts.append(Cut(f"{r.kind}-{counts[r.kind]}", r.start, r.end, r.kind, r.reason, action))
    return CutList(source, False, tuple(cuts))


def matches(cl: CutList, sha256: str) -> bool:
    return cl.source.sha256 == sha256


def dumps(cl: CutList) -> str:
    return json.dumps({"format": FORMAT, **asdict(cl)}, ensure_ascii=False, indent=1) + "\n"


def save(cl: CutList, path: Path) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(dumps(cl), encoding="utf-8", newline="\n")
    os.replace(part, path)


def _keys(obj: object, expected: set[str], where: str) -> dict:
    if not isinstance(obj, dict):
        raise CutListError(f"{where}: must be an object")
    if set(obj) != expected:
        extra, missing = set(obj) - expected, expected - set(obj)
        detail = f"unknown {sorted(extra)}" if extra else f"missing {sorted(missing)}"
        raise CutListError(f"{where}: {detail}")
    return obj


def _number(value: object, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise CutListError(f"{where}: not a number")
    return float(value)


def _text(value: object, where: str, limit: int) -> str:
    if not isinstance(value, str):
        raise CutListError(f"{where}: not text")
    if len(value) > limit or any(ord(c) < 32 for c in value):
        raise CutListError(f"{where}: too long or contains control characters")
    return value


def loads(text: str) -> CutList:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as e:
        raise CutListError(f"not JSON: {e}") from e
    data = _keys(data, {"format", "source", "reviewed", "cuts"}, "cut list")
    if type(data["format"]) is not int or data["format"] != FORMAT:  # True == 1 in Python
        raise CutListError(f"format: expected {FORMAT}")

    s = _keys(data["source"], {"name", "sha256", "duration"}, "source")
    name = _text(s["name"], "source name", 255)
    sha = _text(s["sha256"], "source sha256", 64)
    if not SHA256.match(sha):
        raise CutListError("source sha256: not a SHA-256 hex digest")
    duration = _number(s["duration"], "source duration")
    if duration <= 0:
        raise CutListError("source duration: must be positive")
    if not isinstance(data["reviewed"], bool):
        raise CutListError("reviewed: must be true or false")

    if not isinstance(data["cuts"], list):
        raise CutListError("cuts: must be a list")
    if len(data["cuts"]) > MAX_CUTS:
        raise CutListError(f"cuts: more than {MAX_CUTS}")
    cuts, seen = [], set()
    for i, c in enumerate(data["cuts"]):
        where = f"cut {i}"
        c = _keys(c, {"id", "start", "end", "kind", "reason", "action"}, where)
        cid = _text(c["id"], f"{where} id", 30)
        if not ID.match(cid) or cid in seen:
            raise CutListError(f"{where} id: malformed or repeated")
        seen.add(cid)
        start, end = _number(c["start"], f"{where} start"), _number(c["end"], f"{where} end")
        if not 0 <= start < end <= duration:
            raise CutListError(f"{where}: {start}..{end} is not inside 0..{duration}")
        if not isinstance(c["kind"], str) or c["kind"] not in KINDS:
            raise CutListError(f"{where} kind: one of {sorted(KINDS)}")
        if not isinstance(c["action"], str) or c["action"] not in ACTIONS:
            raise CutListError(f"{where} action: one of {sorted(ACTIONS)}")
        reason = _text(c["reason"], f"{where} reason", MAX_REASON)
        cuts.append(Cut(cid, start, end, c["kind"], reason, c["action"]))

    return CutList(Source(name, sha, duration), data["reviewed"], tuple(cuts))


def load(path: Path) -> CutList:
    try:
        if path.stat().st_size > MAX_BYTES:
            raise CutListError(f"{path}: larger than {MAX_BYTES} bytes")
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise CutListError(f"{path}: cannot read ({e})") from e
    return loads(text)


MIN_PIECE = 0.1  # seconds; shorter kept slivers or cuts aren't worth a join


def segments(cl: CutList, min_piece: float = MIN_PIECE) -> list[tuple[float, float]]:
    """The (start, end) stretches of the source to keep, in order."""
    cuts = sorted((c.start, c.end) for c in cl.cuts if c.action == "cut")
    merged: list[list[float]] = []
    for start, end in cuts:
        if end - start < min_piece:
            continue
        # touching, overlapping, or leaving only a sliver between them: one cut
        if merged and start - merged[-1][1] < min_piece:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])

    keep, at = [], 0.0
    for start, end in merged:
        if start - at >= min_piece:
            keep.append((at, start))
        at = end
    if cl.source.duration - at >= min_piece:
        keep.append((at, cl.source.duration))
    return keep


def summary(cl: CutList) -> dict:
    keep = segments(cl)
    kept = sum(e - s for s, e in keep)
    return {
        "duration": cl.source.duration,
        "kept": round(kept, 3),
        "cut": round(cl.source.duration - kept, 3),
        "joins": max(len(keep) - 1, 0),
        "left_for_review": sum(
            1 for c in cl.cuts if c.kind == "filler-review" and c.action == "keep"
        ),
    }
