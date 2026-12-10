"""Read a media file's container metadata and refuse it if it's over the caps.

Nothing is decoded here. This runs before any other step touches the file.
"""

from dataclasses import dataclass
from pathlib import Path

import av

# Demuxers we accept. Without this list ffmpeg also picks playlist formats (concat, HLS)
# from the file's contents, and those open *other* files or URLs named inside it.
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,wav,mp3,ogg,flac"
OPEN_OPTIONS = {"format_whitelist": FORMATS, "protocol_whitelist": "file"}


class MediaError(ValueError):
    """The file can't be used: missing, unreadable, or over a cap."""


@dataclass(frozen=True)
class Caps:
    max_seconds: float = 3 * 60 * 60
    max_bytes: int = 8 * 1024**3
    max_streams: int = 8
    max_width: int = 3840
    max_height: int = 2160


DEFAULT_CAPS = Caps()


@dataclass(frozen=True)
class AudioInfo:
    codec: str
    rate: int
    channels: int


@dataclass(frozen=True)
class VideoInfo:
    codec: str
    width: int
    height: int
    fps: float | None
    sar: float | None = None  # sample (pixel) aspect ratio; None when the file doesn't say
    # ffmpeg's numbers for colour range, matrix, primaries and transfer; 0 or 2 is "not said"
    color: tuple[int, int, int, int] = (0, 2, 2, 2)


@dataclass(frozen=True)
class MediaInfo:
    path: Path
    format: str
    size: int
    duration: float
    streams: int
    audio: AudioInfo
    video: VideoInfo | None


def open_media(path: Path) -> av.container.InputContainer:
    try:
        return av.open(str(path), options=OPEN_OPTIONS)
    except av.FFmpegError as e:
        raise MediaError(f"{path.name}: not a media file vidcut accepts") from e


def _duration(container: av.container.InputContainer) -> float | None:
    if container.duration is not None:
        return container.duration / av.time_base
    ends = [
        float(s.duration * s.time_base)
        for s in container.streams
        if s.duration is not None and s.time_base is not None
    ]
    return max(ends) if ends else None


def probe(path: str | Path, caps: Caps = DEFAULT_CAPS) -> MediaInfo:
    path = Path(path)
    if not path.is_file():
        raise MediaError(f"{path}: no such file")
    size = path.stat().st_size
    if size == 0:
        raise MediaError(f"{path.name}: empty file")
    if size > caps.max_bytes:
        raise MediaError(f"{path.name}: {size} bytes is over the {caps.max_bytes} byte cap")

    with open_media(path) as container:
        streams = len(container.streams)
        if streams > caps.max_streams:
            raise MediaError(
                f"{path.name}: {streams} streams is over the cap of {caps.max_streams}"
            )

        duration = _duration(container)
        if duration is None or duration <= 0:
            raise MediaError(f"{path.name}: duration unknown")
        if duration > caps.max_seconds:
            raise MediaError(
                f"{path.name}: {duration:.0f} s is over the {caps.max_seconds:.0f} s cap"
            )

        if not container.streams.audio:
            raise MediaError(f"{path.name}: no audio stream")
        a = container.streams.audio[0].codec_context
        if not a.sample_rate or not a.channels:
            raise MediaError(f"{path.name}: audio stream has no sample rate or channels")
        audio = AudioInfo(codec=a.name, rate=a.sample_rate, channels=a.channels)

        video = None
        if container.streams.video:
            vs = container.streams.video[0]
            v = vs.codec_context
            if v.width > caps.max_width or v.height > caps.max_height:
                raise MediaError(
                    f"{path.name}: {v.width}x{v.height} is over the "
                    f"{caps.max_width}x{caps.max_height} cap"
                )
            rate, sar = vs.average_rate, vs.sample_aspect_ratio
            video = VideoInfo(
                codec=v.name,
                width=v.width,
                height=v.height,
                fps=float(rate) if rate else None,
                sar=float(sar) if sar else None,
                color=(v.color_range, v.colorspace, v.color_primaries, v.color_trc),
            )

        return MediaInfo(
            path=path,
            format=container.format.name,
            size=size,
            duration=duration,
            streams=streams,
            audio=audio,
            video=video,
        )
