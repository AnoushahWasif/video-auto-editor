"""Per-file work folder: decoded audio and transcripts, reused until the file's contents change.

    work/<first 16 hex of the source's SHA-256>/
        audio.f32
        transcript-<model>-<revision>.json

The folder is named by content, not by file name: renaming a video reuses the work, and a file
name can't steer where anything is written.
"""

import hashlib
from pathlib import Path

import numpy as np

from vidcut import audio, detect, models
from vidcut.cutlist import CutList, Source, build
from vidcut.probe import DEFAULT_CAPS, Caps, MediaError
from vidcut.transcribe import Transcript, load, save, transcribe

WORK_DIR = Path(__file__).resolve().parents[2] / "work"


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with path.open("rb") as f:
            while chunk := f.read(1 << 20):
                h.update(chunk)
    except OSError as e:
        raise MediaError(f"{path}: cannot read ({e.strerror})") from e
    return h.hexdigest()


def folder(src: Path, root: Path = WORK_DIR) -> Path:
    if not src.is_file():
        raise MediaError(f"{src}: no such file")
    out = root / file_hash(src)[:16]
    out.mkdir(parents=True, exist_ok=True)
    return out


def get_audio(src: Path, root: Path = WORK_DIR, caps: Caps = DEFAULT_CAPS) -> np.ndarray:
    path = folder(src, root) / "audio.f32"
    if path.is_file():
        return audio.load(path)
    return audio.extract(src, path, caps)


def transcript_path(src: Path, model: str, root: Path = WORK_DIR) -> Path:
    revision = models.get(model).revision[:8]
    return folder(src, root) / f"transcript-{model}-{revision}.json"


def get_transcript(
    src: Path,
    model: str = "small",
    root: Path = WORK_DIR,
    models_root: Path = models.MODELS_DIR,
    caps: Caps = DEFAULT_CAPS,
) -> tuple[Transcript, bool]:
    """Returns the transcript and whether it came from the cache."""
    path = transcript_path(src, model, root)
    if path.is_file():
        return load(path), True
    t = transcribe(get_audio(src, root, caps), model, models_root)
    save(t, path)
    return t, False


def plan(src: Path, model: str = "small", root: Path = WORK_DIR) -> CutList:
    """A fresh cut list for src from the cached transcript and audio."""
    t, _ = get_transcript(src, model, root)
    samples = get_audio(src, root)
    source = Source(src.name, file_hash(src), t.duration)
    planned_from = f"{model}@{models.get(model).revision[:8]}"
    return build(source, detect.find(samples, t.words), planned_from)
