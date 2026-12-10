"""Synthetic media for tests: tones and silences at known times, made at test time.

    signal([("tone", 1.0), ("silence", 0.5)])   -> float32 samples in [-1, 1]
    write_clip(path, samples, video=(64, 48, 10))

No recorded media is ever committed; every clip a test needs is built here.
"""

from fractions import Fraction
from pathlib import Path

import av
import numpy as np

RATE = 16000


def signal(parts: list[tuple], rate: int = RATE) -> np.ndarray:
    """parts: ("tone", seconds[, hz]) or ("silence", seconds)."""
    chunks = []
    for kind, seconds, *rest in parts:
        n = round(seconds * rate)
        if kind == "tone":
            hz = rest[0] if rest else 220.0
            t = np.arange(n) / rate
            chunks.append(0.5 * np.sin(2 * np.pi * hz * t))
        elif kind == "silence":
            chunks.append(np.zeros(n))
        else:
            raise ValueError(kind)
    return np.concatenate(chunks).astype(np.float32)


def write_clip(
    path: Path,
    samples: np.ndarray,
    rate: int = RATE,
    channels: int = 1,
    video: tuple[int, int, int] | None = None,
    audio: bool = True,
    audio_until: float | None = None,
) -> Path:
    """Write samples as .wav (pcm) or .mp4/.mkv (aac, plus h264 video if given).

    audio=False writes the video stream only; samples then just set the length.
    audio_until stops the audio early (seconds) while the video runs the full length.
    """
    layout = "mono" if channels == 1 else "stereo"
    wav = path.suffix == ".wav"
    with av.open(str(path), "w") as out:
        if video:
            width, height, fps = video
            vs = out.add_stream("libx264", rate=fps)
            vs.width, vs.height, vs.pix_fmt = width, height, "yuv420p"
        if audio:
            aus = out.add_stream("pcm_s16le" if wav else "aac", rate=rate, layout=layout)

        if video:
            frames = round(len(samples) / rate * fps)
            for i in range(frames):
                shade = np.full((height, width, 3), (i * 8) % 256, dtype=np.uint8)
                frame = av.VideoFrame.from_ndarray(shade, format="rgb24")
                frame.pts = i
                frame.time_base = Fraction(1, fps)
                for packet in vs.encode(frame):
                    out.mux(packet)
            for packet in vs.encode():
                out.mux(packet)

        if not audio:
            return path
        if audio_until is not None:
            samples = samples[: round(audio_until * rate)]
        data = np.tile(samples, (channels, 1))
        if wav:
            data = (data * 32767).astype(np.int16).reshape(1, -1, order="F")
            fmt = "s16"
        else:
            fmt = "fltp"
        frame = av.AudioFrame.from_ndarray(data, format=fmt, layout=layout)
        frame.sample_rate = rate
        frame.pts = 0
        for packet in aus.encode(frame):
            out.mux(packet)
        for packet in aus.encode():
            out.mux(packet)
    return path
