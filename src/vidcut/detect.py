"""Find what to cut: silences from the audio's loudness, fillers from the transcript.

Everything here proposes ranges with a reason; nothing is cut until a person has reviewed it.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from vidcut.transcribe import Word

RATE = 16000
FRAME = 0.02  # seconds per loudness frame
SILENT_DB = -100.0  # floor for digital silence, which would otherwise be -inf
CHUNK_FRAMES = 30_000  # 10 minutes of frames per pass, so long files aren't copied whole


@dataclass(frozen=True)
class Range:
    start: float
    end: float
    kind: str
    reason: str

    @property
    def length(self) -> float:
        return self.end - self.start


def loudness(samples: np.ndarray, rate: int = RATE) -> np.ndarray:
    """dBFS of each 20 ms frame (a sine at full scale is about -3 dB)."""
    size = round(FRAME * rate)
    frames = len(samples) // size
    out = np.empty(frames, dtype=np.float32)
    for first in range(0, frames, CHUNK_FRAMES):
        last = min(first + CHUNK_FRAMES, frames)
        block = np.asarray(samples[first * size : last * size], dtype=np.float32)
        power = np.mean(block.reshape(-1, size) ** 2, axis=1)
        with np.errstate(divide="ignore"):
            out[first:last] = np.maximum(10 * np.log10(power), SILENT_DB)
    return out


def threshold(db: np.ndarray, above_floor: float = 15.0) -> float:
    """Silence is anything quieter than the room's noise floor plus a margin.

    The floor is the 10th percentile of frame loudness. The result is kept between -60 and
    -30 dBFS so a recording of digital silence, or one that is noisy all through, still gives
    a usable line.
    """
    if len(db) == 0:
        return -45.0
    floor = float(np.percentile(db, 10))
    return float(np.clip(floor + above_floor, -60.0, -30.0))


def silences(
    samples: np.ndarray,
    rate: int = RATE,
    min_length: float = 0.6,
    pad: float = 0.15,
    limit_db: float | None = None,
) -> list[Range]:
    """Quiet stretches of at least min_length, with pad seconds left in at each edge."""
    db = loudness(samples, rate)
    line = threshold(db) if limit_db is None else limit_db
    quiet = np.concatenate([[False], db < line, [False]])
    edges = np.flatnonzero(np.diff(quiet.astype(np.int8)))
    out = []
    for first, last in zip(edges[::2], edges[1::2], strict=True):
        start, end = float(first) * FRAME, float(last) * FRAME
        if end - start < min_length:
            continue
        start, end = start + pad, end - pad
        if end > start:
            out.append(
                Range(
                    round(start, 3),
                    round(end, 3),
                    "silence",
                    f"{end - start + 2 * pad:.1f} s below {line:.0f} dBFS",
                )
            )
    return out


def outside_words(
    ranges: Iterable[Range], words: Iterable[Word], shortest: float = 0.2
) -> list[Range]:
    """Trim each range so it doesn't overlap any word; drop pieces shorter than shortest.

    Loudness alone can call a soft word quiet. The transcript says a word is there, so the cut
    stays off it.
    """
    spans = sorted((w.start, w.end) for w in words)
    out = []
    for r in ranges:
        pieces = [(r.start, r.end)]
        for ws, we in spans:
            if we <= r.start or ws >= r.end:
                continue
            next_pieces = []
            for ps, pe in pieces:
                if we <= ps or ws >= pe:
                    next_pieces.append((ps, pe))
                    continue
                if ws > ps:
                    next_pieces.append((ps, ws))
                if we < pe:
                    next_pieces.append((we, pe))
            pieces = next_pieces
        out += [
            Range(round(s, 3), round(e, 3), r.kind, r.reason)
            for s, e in pieces
            if e - s >= shortest
        ]
    return out


FILLERS = {"um", "umm", "uh", "uhm", "uhh", "er", "erm", "ah", "hmm", "mm", "mhm"}


def is_filler(text: str) -> bool:
    return re.sub(r"[^a-z]", "", text.lower()) in FILLERS


def fillers(words: Iterable[Word]) -> list[Range]:
    """Filler words as cut ranges, at the times the transcript gives them."""
    return [
        Range(w.start, w.end, "filler", f'"{w.text.strip()}" (confidence {w.probability:.2f})')
        for w in words
        if is_filler(w.text) and w.end > w.start
    ]


def _dip(db: np.ndarray, lo: float, hi: float, quiet_below: float, near: float) -> float | None:
    """Middle of the quiet run in [lo, hi) closest to `near`, or None if nothing is quiet."""
    first, last = max(int(lo / FRAME), 0), min(int(np.ceil(hi / FRAME)), len(db))
    runs: list[list[int]] = []
    for i in range(first, last):
        if db[i] <= quiet_below:
            if runs and runs[-1][-1] == i - 1:
                runs[-1].append(i)
            else:
                runs.append([i])
    if not runs:
        return None
    best = min(runs, key=lambda r: abs((r[0] + r[-1] + 1) / 2 * FRAME - near))
    return (best[0] + best[-1] + 1) / 2 * FRAME


def filler_edges(
    ranges: Iterable[Range], db: np.ndarray, drop: float = 15.0, search: float = 0.25
) -> list[Range]:
    """Move each filler cut onto quiet dips in the audio, or mark it for review.

    Whisper's word times run late (about 0.2 s on the benchmark), so each edge looks for a dip
    at least `drop` dB below the loudest nearby frame, up to `search` seconds *before* the
    transcript's edge, and never after it. Without a dip on both sides the filler runs straight
    into a word; cutting there would clip it, so it stays in and is marked "filler-review".
    """
    out = []
    for r in ranges:
        lo, hi = max(int((r.start - 0.4) / FRAME), 0), int((r.end + 0.4) / FRAME)
        window = db[lo:hi]
        if r.kind != "filler":
            out.append(r)
            continue
        if len(window) == 0:
            out.append(Range(r.start, r.end, "filler-review", r.reason + ", no audio to check"))
            continue
        quiet_below = float(np.max(window)) - drop
        start = _dip(db, r.start - search, r.start, quiet_below, r.start)
        end = _dip(db, r.end - search, r.end, quiet_below, r.end)
        if start is not None and end is not None and end - start >= 0.08:
            out.append(
                Range(round(start, 3), round(end, 3), "filler", r.reason + ", cut at quiet edges")
            )
        else:
            out.append(
                Range(r.start, r.end, "filler-review", r.reason + ", no clean edge: check by ear")
            )
    return out


def find(samples: np.ndarray, words: list[Word], rate: int = RATE) -> list[Range]:
    """Everything to propose for one recording, in time order."""
    db = loudness(samples, rate)
    ranges = outside_words(silences(samples, rate), words) + filler_edges(fillers(words), db)
    return sorted(ranges, key=lambda r: (r.start, r.end))
