"""Subtitles for the edited video: the transcript's words moved onto the edit's timeline.

A word in a kept stretch moves back by everything cut before it, and forward by anything joined
in front (a title card). A word is left out only when the cut list cuts it, using the same
word-to-cut matching the review page shows. Whisper's word times run about 0.2 s late, so a
kept word often edges into the cut after it; its time is pulled back to the nearest kept time
instead of the word being dropped, because its sound is still in the edit.
"""

import bisect
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from vidcut import review
from vidcut.cutlist import CutList
from vidcut.transcribe import Word

LINE = 42  # characters per line, a common broadcast limit
LINES = 2
MAX_CUE = 6.0  # seconds on screen
MIN_CUE = 0.8  # seconds; shorter is hard to read, so a cue is held until the next one if it can be
PAUSE = 1.0  # seconds of silence that start a new cue, so words don't show before they're said
# Whisper's word starts are 170 ms late at the median (reports/timing.json, small). Shifting by
# 150 ms left the median word 20 ms late, 8% more than 50 ms early and 19% more than 100 ms late.
LEAD = 0.15
SENTENCE_END = (".", "?", "!", "…")


@dataclass(frozen=True)
class Cue:
    start: float
    end: float
    text: str  # one or two lines joined by "\n"


class Timeline:
    """Maps source times onto the edit made of these kept segments."""

    def __init__(self, segments: tuple[tuple[float, float], ...], offset: float = 0.0):
        self.segments = segments
        self.starts = [s for s, _ in segments]
        self.at = []  # where each segment starts in the edit
        t = offset
        for s, e in segments:
            self.at.append(t)
            t += e - s
        self.end = t

    def edit_time(self, t: float) -> float | None:
        """Where source time t plays in the edit, or the nearest kept time before it if t was
        cut. None before the first kept stretch."""
        i = bisect.bisect_right(self.starts, t) - 1
        if i < 0:
            return None
        s, e = self.segments[i]
        return self.at[i] + (min(t, e) - s)


def clean(text: str) -> str:
    """Word text that a player shows as plain text: no control characters, and no '<' or '>'
    that SRT players would read as formatting tags (or '-->', which ends a timing line)."""
    text = "".join(c for c in text if unicodedata.category(c)[0] != "C")
    return " ".join(text.replace("<", "‹").replace(">", "›").split())


def place(
    words: list[Word], cl: CutList, timeline: Timeline, lead: float = LEAD
) -> list[tuple[float, float, str]]:
    """The words that are heard in the edit, with their times in it, moved lead seconds earlier
    to undo Whisper's lag. Which cut a word belongs to still uses Whisper's own times."""
    cut = {c.id for c in cl.cuts if c.action == "cut"}
    out = []
    for w, owner in zip(words, review.owners(words, cl.cuts), strict=True):
        text = clean(w.text)
        if not text or owner in cut:
            continue
        end = timeline.edit_time(w.end - lead)
        if end is None:  # before the first kept stretch
            continue
        start = timeline.edit_time(w.start - lead)
        if start is None:
            start = timeline.at[0]
        if end - start < 0.05:
            # inside a cut by its (late) times but not cut itself: shown at the cut's edge
            end = start + 0.05
        out.append((start, end, text))
    return out


def wrap(text: str) -> str:
    """One line, or two lines split as evenly as the words allow."""
    if len(text) <= LINE:
        return text
    words = text.split(" ")
    best = None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        score = max(len(a), len(b))
        if best is None or score < best[0]:
            best = (score, a, b)
    return f"{best[1]}\n{best[2]}"


def cues(placed: list[tuple[float, float, str]]) -> list[Cue]:
    out: list[Cue] = []
    group: list[tuple[float, float, str]] = []

    def flush():
        if group:
            out.append(Cue(group[0][0], group[-1][1], wrap(" ".join(w for _, _, w in group))))
            group.clear()

    for start, end, text in placed:
        if group:
            joined = " ".join(w for _, _, w in group) + " " + text
            too_long = len(joined) > LINE * LINES or len(wrap(joined).split("\n")[0]) > LINE
            if too_long or end - group[0][0] > MAX_CUE or start - group[-1][1] > PAUSE:
                flush()
        group.append((start, end, text))
        if text.endswith(SENTENCE_END) and end - group[0][0] >= MIN_CUE:
            flush()
    flush()

    # hold short cues on screen a little longer, but never into the next one
    for i, c in enumerate(out):
        nxt = out[i + 1].start if i + 1 < len(out) else c.start + MIN_CUE
        if c.end - c.start < MIN_CUE:
            out[i] = Cue(c.start, max(c.end, min(c.start + MIN_CUE, nxt)), c.text)
    return out


def stamp(seconds: float) -> str:
    ms = max(round(seconds * 1000), 0)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def srt(cs: list[Cue]) -> str:
    return "".join(
        f"{i}\n{stamp(c.start)} --> {stamp(c.end)}\n{c.text}\n\n" for i, c in enumerate(cs, 1)
    )


def write(
    path: Path,
    words: list[Word],
    cl: CutList,
    segments: tuple[tuple[float, float], ...],
    offset: float = 0.0,
) -> int:
    """Write an SRT file for the edit; returns the number of cues."""
    cs = cues(place(words, cl, Timeline(segments, offset)))
    part = path.with_name(path.name + ".part")
    part.write_text(srt(cs), encoding="utf-8", newline="\n")
    part.replace(path)
    return len(cs)
