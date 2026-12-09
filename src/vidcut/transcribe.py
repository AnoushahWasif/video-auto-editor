"""Speech to text with word timestamps (faster-whisper, int8 on CPU).

The transcript is plain data saved as JSON. Loading checks every number, because later steps
cut video at these times and a transcript file on disk can be edited or swapped.
"""

import json
import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from vidcut import models

RATE = 16000
FORMAT = 1

# Whisper writes what was meant, not what was said. A prompt that itself contains fillers
# makes it more likely to keep them; day 4 measures how much that helps.
FILLER_PROMPT = "Umm, let me think, uh, like, hmm. Okay, so, um, here's what I'm, uh, thinking."


class TranscriptError(ValueError):
    pass


@dataclass(frozen=True)
class Word:
    start: float
    end: float
    text: str
    probability: float


@dataclass(frozen=True)
class Segment:
    start: float
    end: float
    text: str
    words: tuple[Word, ...]


@dataclass(frozen=True)
class Transcript:
    model: str
    language: str
    duration: float
    segments: tuple[Segment, ...]

    @property
    def words(self) -> list[Word]:
        return [w for s in self.segments for w in s.words]

    @property
    def text(self) -> str:
        return " ".join(s.text.strip() for s in self.segments)


def _r(x: float) -> float:
    return round(float(x), 3)


def transcribe(
    samples: np.ndarray, model: str = "small", root: Path = models.MODELS_DIR
) -> Transcript:
    from faster_whisper import WhisperModel  # heavy import, only when transcribing

    folder = models.verify(model, root)
    whisper = WhisperModel(
        str(folder), device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4
    )
    parts, info = whisper.transcribe(
        np.asarray(samples, dtype=np.float32),
        word_timestamps=True,
        initial_prompt=FILLER_PROMPT,
        # Skips long stretches of no speech; Whisper tends to invent text in them.
        vad_filter=True,
    )
    segments = tuple(
        Segment(
            start=_r(s.start),
            end=_r(s.end),
            text=s.text,
            words=tuple(
                Word(_r(w.start), _r(w.end), w.word, _r(w.probability)) for w in s.words or []
            ),
        )
        for s in parts
    )
    return Transcript(
        model=model,
        language=info.language,
        duration=_r(len(samples) / RATE),
        segments=segments,
    )


def dumps(t: Transcript) -> str:
    return json.dumps({"format": FORMAT, **asdict(t)}, ensure_ascii=False, indent=1) + "\n"


def save(t: Transcript, path: Path) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(dumps(t), encoding="utf-8")
    os.replace(part, path)


def _time(value: object, where: str, duration: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise TranscriptError(f"{where}: not a number")
    if not 0 <= value <= duration:
        raise TranscriptError(f"{where}: {value} is outside 0..{duration}")
    return float(value)


def _str(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise TranscriptError(f"{where}: not text")
    return value


def loads(text: str) -> Transcript:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise TranscriptError(f"not JSON: {e}") from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise TranscriptError(f"not a transcript in format {FORMAT}")
    duration = data.get("duration")
    if isinstance(duration, bool) or not isinstance(duration, int | float) or duration <= 0:
        raise TranscriptError("duration: must be a positive number")
    if not isinstance(data.get("segments"), list):
        raise TranscriptError("segments: must be a list")

    segments = []
    last = 0.0
    for i, s in enumerate(data["segments"]):
        where = f"segment {i}"
        if not isinstance(s, dict) or not isinstance(s.get("words"), list):
            raise TranscriptError(f"{where}: malformed")
        start = _time(s.get("start"), f"{where} start", duration)
        end = _time(s.get("end"), f"{where} end", duration)
        if end < start:
            raise TranscriptError(f"{where}: ends before it starts")
        words = []
        for j, w in enumerate(s["words"]):
            wh = f"{where} word {j}"
            if not isinstance(w, dict):
                raise TranscriptError(f"{wh}: malformed")
            ws = _time(w.get("start"), f"{wh} start", duration)
            we = _time(w.get("end"), f"{wh} end", duration)
            if we < ws:
                raise TranscriptError(f"{wh}: ends before it starts")
            if ws < last:
                raise TranscriptError(f"{wh}: starts before the previous word")
            last = ws
            p = _time(w.get("probability"), f"{wh} probability", 1.0)
            words.append(Word(ws, we, _str(w.get("text"), f"{wh} text"), p))
        segments.append(Segment(start, end, _str(s.get("text"), f"{where} text"), tuple(words)))

    return Transcript(
        model=_str(data.get("model"), "model"),
        language=_str(data.get("language"), "language"),
        duration=float(duration),
        segments=tuple(segments),
    )


def load(path: Path) -> Transcript:
    return loads(path.read_text(encoding="utf-8"))
