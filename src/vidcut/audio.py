"""Decode a file's first audio stream to 16 kHz mono float32, for the speech model and detection.

The samples are streamed to a raw file (little-endian float32) and read back memory-mapped, so
an hour of audio (about 230 MB) never has to sit in RAM at once.
"""

import itertools
import os
from pathlib import Path

import av
import numpy as np

from vidcut import isolate
from vidcut.probe import DEFAULT_CAPS, Caps, MediaError, open_media, probe

RATE = 16000
DTYPE = np.dtype("<f4")
PROBE_TIMEOUT = 30.0


def _decode(src: str, dst: str, max_seconds: float) -> int:
    """Runs in the child process. Returns the number of samples written."""
    limit = int(max_seconds * RATE)
    part = Path(dst + ".part")
    written = 0
    try:
        with open_media(Path(src)) as container, part.open("wb") as out:
            if not container.streams.audio:
                raise MediaError(f"{Path(src).name}: no audio stream")
            resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
            frames = container.decode(container.streams.audio[0])
            for frame in itertools.chain(frames, [None]):  # None flushes the resampler
                for chunk in resampler.resample(frame):
                    samples = chunk.to_ndarray()[0].astype(DTYPE, copy=False)
                    written += len(samples)
                    # The header's duration passed the cap in probe; the stream itself may lie.
                    if written > limit:
                        raise MediaError(
                            f"{Path(src).name}: decodes to more than the {max_seconds:.0f} s cap"
                        )
                    out.write(samples.tobytes())
        if written == 0:
            raise MediaError(f"{Path(src).name}: audio stream decoded to nothing")
        os.replace(part, dst)
    except av.FFmpegError as e:
        raise MediaError(f"{Path(src).name}: audio could not be decoded ({e})") from e
    finally:
        part.unlink(missing_ok=True)
    return written


def load(path: str | Path) -> np.ndarray:
    return np.memmap(path, dtype=DTYPE, mode="r")


def extract(
    src: str | Path, dst: str | Path, caps: Caps = DEFAULT_CAPS, timeout: float | None = None
) -> np.ndarray:
    """Probe src, decode its audio to dst, and return the samples (memory-mapped)."""
    info = isolate.run(probe, Path(src), caps, timeout=PROBE_TIMEOUT)
    if timeout is None:
        timeout = 30 + info.duration
    isolate.run(_decode, str(src), str(dst), caps.max_seconds, timeout=timeout)
    return load(dst)
