# video-auto-editor

Turns a long talking-head recording into an edited cut: a Whisper transcript, silences and filler words removed, chapters and short clips suggested by a model, and a review step before anything is rendered.

**Status:** day 3 of about 10. The [architecture](docs/ARCHITECTURE.md) is agreed; so far a file can be checked, its audio decoded, and transcribed with word timings. Nothing edits video yet.

## Quick start

```bash
uv sync
make lint test
uv run vidcut probe talk.mp4      # streams, duration, and whether it's within the caps
uv run vidcut models get small    # 484 MB, pinned revision, checked by SHA-256
uv run vidcut transcribe talk.mp4 # timed transcript, cached under work/
```

No system ffmpeg is needed: PyAV brings its own FFmpeg libraries.

## Filler words

4 minutes of the same synthetic speech with 28 "um" and "uh" put inside sentences; SSML bookmarks give each one's true start and end (`uv run python bench/fillers.py`). Cutting exactly where the transcript says the filler is:

| Model | Found | Cuts on a real filler | Cut edges late by (median) | Other speech clipped (median) |
|---|---|---|---|---|
| base | 9 of 28 | 9 of 9 | 150 to 165 ms | 160 ms, every cut |
| small | 27 of 28 | 27 of 27 | 165 to 220 ms | 160 ms, every cut |

`small` hears nearly every filler, but its word times run about 0.2 s late, so every cut would leave part of the "um" in and clip the next word. Transcript times alone aren't good enough to cut on; the next step uses the audio to find the edges. A synthetic voice says "um" cleanly, so real recordings will be harder.

## Transcription speed

4.7 minutes of speech, faster-whisper int8 on CPU (12 logical cores, 16 GB RAM, Windows 11), from `uv run python bench/speed.py`:

| Model | Time | Seconds per audio second | Peak memory | Word error rate |
|---|---|---|---|---|
| tiny | 30 s | 0.11 | 409 MB | 1.1% |
| base | 41 s | 0.15 | 453 MB | 1.3% |
| small | 110 s | 0.39 | 694 MB | 0.6% |

The speech is the Windows built-in voice reading a fixed script, which is far clearer than a person talking, so these error rates are a floor, not what to expect on a real recording. Real recordings come on day 9. Speed should carry over; accuracy won't.

## License

MIT
