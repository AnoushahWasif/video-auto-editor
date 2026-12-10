"""How every piece of video is encoded.

Title cards and the edit's chunks are joined by stream copy, so the joined file keeps the first
piece's H.264 headers for all of them. Every piece has to come out of the encoder with the same
settings, or the stream's header won't match its middle.
"""

VIDEO = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p")


def color(tags: tuple[int, int, int, int]) -> str:
    """A filter that gives every frame the source's colour tags (range, matrix, primaries,
    transfer, as ffmpeg numbers; 0 and 2 mean "not said").

    The encoder copies these into the stream header, so a card and a chunk with the same tags
    get the same header.
    """
    rng, space, primaries, trc = (int(x) for x in tags)
    return f"setparams=range={rng}:color_primaries={primaries}:color_trc={trc}:colorspace={space}"
