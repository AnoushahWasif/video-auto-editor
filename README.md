# video-auto-editor

Turns a long talking-head recording into an edited cut: a Whisper transcript, silences and filler words removed, chapters and short clips suggested by a model, and a review step before anything is rendered.

**Status:** day 2 of about 10. The [architecture](docs/ARCHITECTURE.md) is agreed; so far a file can be checked and its audio decoded. Nothing edits video yet.

## Quick start

```bash
uv sync
make lint test
uv run vidcut probe talk.mp4      # streams, duration, and whether it's within the caps
```

No system ffmpeg is needed: PyAV brings its own FFmpeg libraries.

## License

MIT
