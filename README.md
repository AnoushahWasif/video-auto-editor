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
